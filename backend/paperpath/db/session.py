"""Database access: one serialised writer + a small pool of readers (WAL).

Rule (PLAN §3.4): never hold the writer across an await on an agent or network call. Writers
should be short. A watchdog logs a warning when the write lock is held longer than
`WRITE_HOLD_WARN_S`, which is how violations show up in dev and tests (`strict=True` raises).
"""

from __future__ import annotations

import asyncio
import logging
import queue
import sqlite3
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate

log = logging.getLogger(__name__)
WRITE_HOLD_WARN_S = 0.25


class WriteLockHeldTooLong(RuntimeError):
    pass


class Database:
    def __init__(self, path: Path, *, readers: int = 4, strict: bool = False) -> None:
        self.path = path
        self.strict = strict
        self._writer = open_connection(path)
        self._wlock = asyncio.Lock()
        self._readers: queue.SimpleQueue[sqlite3.Connection] = queue.SimpleQueue()
        self._n_readers = readers
        self._reader_conns: list[sqlite3.Connection] = []

    # -- lifecycle -----------------------------------------------------------------------------
    @classmethod
    def open(
        cls, path: Path, *, readers: int = 4, strict: bool = False, run_migrations: bool = True
    ) -> Database:
        db = cls(path, readers=readers, strict=strict)
        if run_migrations:
            migrate(db._writer, db_path=path)
        for _ in range(readers):
            c = open_connection(path)
            c.execute("PRAGMA query_only=ON")
            db._reader_conns.append(c)
            db._readers.put(c)
        return db

    def close(self) -> None:
        for c in self._reader_conns:
            c.close()
        self._writer.close()

    # -- writes --------------------------------------------------------------------------------
    @asynccontextmanager
    async def write(self) -> AsyncIterator[sqlite3.Connection]:
        """`async with db.write() as conn:` — one transaction, serialised across the app."""
        async with self._wlock:
            t0 = time.perf_counter()
            self._writer.execute("BEGIN IMMEDIATE")
            try:
                yield self._writer
            except BaseException:
                self._writer.execute("ROLLBACK")
                raise
            else:
                self._writer.execute("COMMIT")
            finally:
                held = time.perf_counter() - t0
                if held > WRITE_HOLD_WARN_S:
                    msg = f"DB write lock held {held * 1000:.0f} ms (limit {WRITE_HOLD_WARN_S * 1000:.0f} ms)"
                    if self.strict:
                        raise WriteLockHeldTooLong(msg)
                    log.warning(msg)

    @contextmanager
    def write_sync(self) -> Iterator[sqlite3.Connection]:
        """For CLI commands and worker threads that are not on the event loop."""
        self._writer.execute("BEGIN IMMEDIATE")
        try:
            yield self._writer
        except BaseException:
            self._writer.execute("ROLLBACK")
            raise
        else:
            self._writer.execute("COMMIT")

    # -- reads ---------------------------------------------------------------------------------
    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._readers.get()
        try:
            yield conn
        finally:
            self._readers.put(conn)
