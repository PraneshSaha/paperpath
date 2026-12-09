"""Forward-only plain-SQL migrations (PLAN §10.1).

* `sql/migrations/NNNN_<name>.sql` (portable) + optional `sql/migrations/sqlite/NNNN_<name>.sql`.
* Each step runs in ONE transaction together with its schema_migrations row.
* A changed checksum on an applied step is a hard error: never edit applied migrations.
* The DB file is backed up (SQLite online backup) before any pending step is applied.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from paperpath.db.connect import split_statements

log = logging.getLogger(__name__)
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
KEEP_BACKUPS = 3

SCHEMA_MIGRATIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"
)


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    portable: Path
    dialect: Path | None

    def sql_parts(self) -> list[str]:
        parts = [self.portable.read_text(encoding="utf-8")]
        if self.dialect is not None:
            parts.append(self.dialect.read_text(encoding="utf-8"))
        return parts

    @property
    def checksum(self) -> str:
        h = hashlib.sha256()
        for part in self.sql_parts():
            h.update(part.encode())
            h.update(b"\x00")
        return h.hexdigest()


def sql_root() -> Path:
    """`sql/` in a source checkout, `paperpath/_sql` inside an installed wheel."""
    pkg = Path(__file__).resolve().parent.parent
    for cand in (pkg / "_sql", pkg.parent.parent / "sql"):
        if (cand / "migrations").is_dir():
            return cand
    raise MigrationError("could not locate the sql/ directory")


def discover(root: Path | None = None, dialect: str = "sqlite") -> list[Migration]:
    mdir = (root or sql_root()) / "migrations"
    found: list[Migration] = []
    for f in sorted(mdir.glob("*.sql")):
        m = _NAME.match(f.name)
        if not m:
            raise MigrationError(f"bad migration file name: {f.name} (want NNNN_name.sql)")
        d = mdir / dialect / f.name
        found.append(Migration(int(m.group(1)), m.group(2), f, d if d.exists() else None))
    versions = [m.version for m in found]
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"migration versions must be contiguous from 0001, got {versions}")
    for orphan in (mdir / dialect).glob("*.sql") if (mdir / dialect).is_dir() else []:
        if not (mdir / orphan.name).exists():
            raise MigrationError(f"dialect file without portable twin: {orphan.name}")
    return found


def applied(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    conn.execute(SCHEMA_MIGRATIONS_DDL)
    return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT version, name, checksum FROM schema_migrations")}


def status(conn: sqlite3.Connection, root: Path | None = None) -> tuple[list[Migration], list[Migration]]:
    """(applied, pending). Raises on checksum drift or unknown applied versions."""
    known = discover(root)
    done = applied(conn)
    by_v = {m.version: m for m in known}
    for v, (name, checksum) in done.items():
        if v not in by_v:
            raise MigrationError(
                f"DB has migration {v:04d}_{name} which is not in sql/migrations (newer app?)"
            )
        if by_v[v].checksum != checksum:
            raise MigrationError(
                f"migration {v:04d}_{name} was edited after being applied (checksum mismatch). "
                "Applied migrations are immutable: revert the edit and add a new migration instead."
            )
    return [m for m in known if m.version in done], [m for m in known if m.version not in done]


def backup(conn: sqlite3.Connection, db_path: Path, label: str) -> Path | None:
    if not db_path.exists() or db_path.stat().st_size == 0:
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = db_path.with_name(f"{db_path.name}.bak-{label}-{stamp}")
    with sqlite3.connect(dest) as out:
        conn.backup(out)
    # keep the newest KEEP_BACKUPS; delete older ones one named file at a time
    olds = sorted(db_path.parent.glob(f"{db_path.name}.bak-*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in olds[KEEP_BACKUPS:]:
        if old.is_file() and old.parent == db_path.parent and old.name.startswith(f"{db_path.name}.bak-"):
            old.unlink()
    return dest


def migrate(
    conn: sqlite3.Connection, db_path: Path | None = None, root: Path | None = None
) -> list[Migration]:
    """Apply all pending migrations. Returns the ones applied."""
    done, pending = status(conn, root)
    if not pending:
        return []
    if db_path is not None and done:  # a fresh DB has nothing worth backing up
        b = backup(conn, db_path, f"pre{pending[0].version:04d}")
        if b:
            log.info("backed up DB to %s", b)
    for m in pending:
        statements = [s for part in m.sql_parts() for s in split_statements(part)]
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in statements:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations(version, name, checksum, applied_at) VALUES (?,?,?,?)",
                (m.version, m.name, m.checksum, datetime.now(UTC).isoformat(timespec="seconds")),
            )
            conn.execute("COMMIT")
        except Exception as e:
            conn.execute("ROLLBACK")
            raise MigrationError(f"migration {m.version:04d}_{m.name} failed: {e}") from e
        log.info("applied migration %04d_%s", m.version, m.name)
    return pending
