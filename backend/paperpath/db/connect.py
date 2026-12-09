"""Opening SQLite connections with the project-wide pragmas and extensions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import sqlite_vec

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    "PRAGMA cache_size=-65536",  # 64 MB
    "PRAGMA mmap_size=268435456",  # 256 MB
    "PRAGMA temp_store=MEMORY",
)


def open_connection(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(
            f"file:{path}?mode=ro", uri=True, check_same_thread=False, isolation_level=None
        )
    else:
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    for p in PRAGMAS:
        if readonly and p.startswith(("PRAGMA journal_mode",)):
            continue
        conn.execute(p)
    return conn


def split_statements(sql: str) -> list[str]:
    """Split a script into complete statements (trigger bodies with inner ';' stay whole)."""
    out: list[str] = []
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            if stmt and not all(ln.strip().startswith("--") or not ln.strip() for ln in stmt.splitlines()):
                out.append(stmt)
            buf = ""
    if buf.strip() and not all(ln.strip().startswith("--") or not ln.strip() for ln in buf.splitlines()):
        raise ValueError(f"incomplete SQL statement at end of script: {buf.strip()[:120]}")
    return out
