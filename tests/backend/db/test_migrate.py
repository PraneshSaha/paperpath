from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from paperpath.db.connect import open_connection, split_statements
from paperpath.db.migrate import MigrationError, discover, migrate, sql_root, status


def _copy_sql(tmp_path: Path) -> Path:
    root = tmp_path / "sql"
    shutil.copytree(sql_root() / "migrations", root / "migrations")
    return root


def test_fresh_apply_then_idempotent(tmp_path):
    db = tmp_path / "a.db"
    conn = open_connection(db)
    applied = migrate(conn, db_path=db)
    assert [m.version for m in applied] == [m.version for m in discover()]
    assert migrate(conn, db_path=db) == []
    done, pending = status(conn)
    assert pending == [] and len(done) == len(discover())


def test_checksum_tamper_refuses(tmp_path):
    root = _copy_sql(tmp_path)
    conn = open_connection(tmp_path / "b.db")
    migrate(conn, root=root)
    f = root / "migrations" / "0001_init.sql"
    f.write_text(f.read_text() + "\n-- sneaky edit\n")
    with pytest.raises(MigrationError, match="edited after being applied"):
        status(conn, root)


def test_backup_taken_before_pending_migration(tmp_path):
    root = _copy_sql(tmp_path)
    db = tmp_path / "c.db"
    conn = open_connection(db)
    migrate(conn, db_path=db, root=root)
    nxt = f"{len(discover(root)) + 1:04d}"
    (root / "migrations" / f"{nxt}_extra.sql").write_text("CREATE TABLE extra_t (id INTEGER PRIMARY KEY);\n")
    migrate(conn, db_path=db, root=root)
    assert list(tmp_path.glob("c.db.bak-pre0001-*")) == []  # fresh DB: no backup
    backups = list(tmp_path.glob(f"c.db.bak-pre{nxt}-*"))
    assert len(backups) == 1


def test_failed_migration_rolls_back_whole_step(tmp_path):
    root = _copy_sql(tmp_path)
    conn = open_connection(tmp_path / "d.db")
    migrate(conn, root=root)
    last = len(discover(root))
    (root / "migrations" / f"{last + 1:04d}_bad.sql").write_text(
        "CREATE TABLE ok_t (id INTEGER PRIMARY KEY);\nNOT SQL;\n"
    )
    with pytest.raises(MigrationError):
        migrate(conn, root=root)
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name='ok_t'").fetchone()[0] == 0
    assert conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == last


def test_gap_in_versions_rejected(tmp_path):
    root = _copy_sql(tmp_path)
    (root / "migrations" / f"{len(discover(root)) + 2:04d}_skip.sql").write_text("SELECT 1;\n")
    with pytest.raises(MigrationError, match="contiguous"):
        discover(root)


def test_split_keeps_trigger_bodies_and_skips_comments():
    sql = "-- a; comment\nCREATE TABLE t(x);\nCREATE TRIGGER g AFTER INSERT ON t BEGIN SELECT 1; SELECT 2; END;\n-- tail\n"
    stmts = split_statements(sql)
    assert len(stmts) == 2 and stmts[1].startswith("CREATE TRIGGER") and stmts[1].endswith("END;")
