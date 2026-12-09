"""Watched folders (PLAN §4.2, docs/phases/M1.md W2).

* One `watchfiles.awatch` task per enabled folder, plus a catch-up scan at start for files added
  while the app was closed.
* Files are referenced IN PLACE and only opened read-only. Nothing in a watched folder is ever
  written, moved or deleted.
* A new file is imported only once its size has stopped changing (iCloud / Dropbox / browser
  downloads write in pieces). Non-PDFs and hidden files are ignored.
* A changed file (new bytes at the same path) is re-parsed; its annotations re-anchor. A deleted file
  marks its row `missing` (the reader says so) instead of erasing anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any

from paperpath.jobs import queue
from paperpath.services import library as lib

log = logging.getLogger(__name__)
STABLE_CHECKS = 3
STABLE_INTERVAL_S = 0.7


def _wanted(p: Path, root: Path, recursive: bool) -> bool:
    try:
        rel = p.relative_to(root)
    except ValueError:
        return False
    if any(part.startswith(".") for part in rel.parts):
        return False
    if not recursive and len(rel.parts) > 1:
        return False
    return p.suffix.lower() == ".pdf"


async def wait_stable(p: Path, checks: int = STABLE_CHECKS, interval: float = STABLE_INTERVAL_S) -> bool:
    last = -1
    same = 0
    for _ in range(checks * 20):
        try:
            size = p.stat().st_size
        except OSError:
            return False
        same = same + 1 if size == last and size > 0 else 0
        if same >= checks - 1:
            return True
        last = size
        await asyncio.sleep(interval)
    return False


class Watcher:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stop = asyncio.Event()

    async def start(self) -> None:
        await self.refresh()

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks.values():
            t.cancel()
        for t in self._tasks.values():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks.clear()

    def _folders(self) -> list[tuple[str, Path, bool]]:
        with self.rt.db.read() as c:
            return [
                (wid, Path(path), bool(rec))
                for wid, path, rec in c.execute(
                    "SELECT id, path, is_recursive FROM watched_folders WHERE is_enabled = 1"
                )
            ]

    async def refresh(self) -> None:
        """Start tasks for new folders, stop tasks for removed ones."""
        want = {wid: (p, rec) for wid, p, rec in self._folders()}
        for wid in list(self._tasks):
            if wid not in want:
                self._tasks.pop(wid).cancel()
        for wid, (p, rec) in want.items():
            if wid not in self._tasks:
                self._tasks[wid] = asyncio.create_task(self._run(wid, p, rec), name=f"watch-{wid}")

    async def scan(self, wid: str) -> int:
        for fwid, p, rec in self._folders():
            if fwid == wid:
                return await self._scan(wid, p, rec)
        return 0

    async def _scan(self, wid: str, root: Path, recursive: bool) -> int:
        if not root.is_dir():
            return 0
        files = await asyncio.to_thread(
            lambda: sorted(
                p
                for p in (root.rglob("*.pdf") if recursive else root.glob("*.pdf"))
                if _wanted(p, root, recursive)
            )
        )
        added = 0
        for p in files:
            added += await self._add(p)
        async with self.rt.db.write() as c:
            c.execute("UPDATE watched_folders SET last_scan_at = ? WHERE id = ?", (queue.now(), wid))
            # files that disappeared while we weren't looking
            for fid, path in c.execute(
                "SELECT id, path FROM paper_files WHERE source = 'watched' AND path LIKE ? AND parse_status <> 'missing'",
                (str(root).rstrip("/") + "/%",),
            ).fetchall():
                if not Path(path).exists():
                    c.execute("UPDATE paper_files SET parse_status = 'missing' WHERE id = ?", (fid,))
        return added

    async def _add(self, p: Path) -> int:
        if not await wait_stable(p, checks=2, interval=0.2):
            return 0
        if not lib.looks_like_pdf(p):
            return 0
        try:
            async with self.rt.db.write() as c:
                res = lib.add_in_place(c, p)
                if res is None:
                    return 0
                jid = None
                if not res.duplicate:
                    jid = queue.enqueue(c, "paper_parse", {"file_id": res.file_id, "paper_id": res.paper_id})
        except OSError as e:
            log.info("watched file %s unreadable: %s", p, e)
            return 0
        if jid:
            self.rt.bus.publish("job.status", job_id=jid, status="queued", kind="paper_parse")
            self.rt.worker.notify()
        self.rt.bus.publish("library.changed", paper_id=res.paper_id, file_id=res.file_id)
        log.info("watched folder: imported %s", p.name)
        return 1

    async def _changed(self, p: Path) -> None:
        """Same path, different bytes: update the row and re-parse (annotations re-anchor)."""
        if not await wait_stable(p):
            return
        sha = await asyncio.to_thread(lib.sha256_file, p)
        async with self.rt.db.write() as c:
            row = c.execute(
                "SELECT id, sha256, paper_id FROM paper_files WHERE path = ?", (str(p),)
            ).fetchone()
            if row is None or row[1] == sha:
                return
            c.execute(
                "UPDATE paper_files SET sha256 = ?, size = ?, parse_status = 'queued', parse_error = NULL WHERE id = ?",
                (sha, p.stat().st_size, row[0]),
            )
            jid = queue.enqueue(c, "paper_parse", {"file_id": row[0], "paper_id": row[2]})
        self.rt.bus.publish("job.status", job_id=jid, status="queued", kind="paper_parse")
        self.rt.worker.notify()
        self.rt.bus.publish("library.changed", paper_id=row[2], file_id=row[0])

    async def _gone(self, p: Path) -> None:
        async with self.rt.db.write() as c:
            row = c.execute(
                "SELECT id, paper_id FROM paper_files WHERE path = ? AND source = 'watched'", (str(p),)
            ).fetchone()
            if row is None:
                return
            c.execute("UPDATE paper_files SET parse_status = 'missing' WHERE id = ?", (row[0],))
        self.rt.bus.publish("library.changed", paper_id=row[1], file_id=row[0])

    async def _run(self, wid: str, root: Path, recursive: bool) -> None:
        from watchfiles import Change, awatch

        try:
            await self._scan(wid, root, recursive)
        except Exception:
            log.exception("initial scan of %s failed", root)
        if not root.is_dir():
            return
        try:
            async for changes in awatch(
                root, recursive=recursive, stop_event=self._stop, debounce=800, step=200
            ):
                for kind, raw in changes:
                    p = Path(raw)
                    if not _wanted(p, root, recursive):
                        continue
                    try:
                        if kind == Change.deleted:
                            await self._gone(p)
                        else:
                            with self.rt.db.read() as c:
                                known = c.execute(
                                    "SELECT 1 FROM paper_files WHERE path = ?", (str(p),)
                                ).fetchone()
                            if known:
                                await self._changed(p)
                            else:
                                await self._add(p)
                    except Exception:
                        log.exception("watched folder: couldn't handle %s", p)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("watching %s stopped", root)
