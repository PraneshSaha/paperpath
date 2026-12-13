from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from paperpath.db.connect import open_connection, split_statements
from paperpath.db.migrate import MigrationError, discover, migrate, sql_root, status

NOW = "2026-11-24T00:00:00Z"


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
    conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES ('theme', '\"dark\"', ?)", (NOW,))
    nxt = f"{len(discover(root)) + 1:04d}"
    (root / "migrations" / f"{nxt}_extra.sql").write_text("CREATE TABLE extra_t (id INTEGER PRIMARY KEY);\n")
    migrate(conn, db_path=db, root=root)
    assert list(tmp_path.glob("c.db.bak-pre0001-*")) == []  # fresh DB: no backup
    backups = list(tmp_path.glob(f"c.db.bak-pre{nxt}-*"))
    assert len(backups) == 1
    # the backup is a working copy of the DB as it was: your rows, and none of the new step
    with sqlite3.connect(backups[0]) as b:
        assert b.execute("SELECT key, value_json FROM settings").fetchall() == [("theme", '"dark"')]
        assert b.execute("SELECT count(*) FROM sqlite_master WHERE name='extra_t'").fetchone()[0] == 0
        assert b.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == int(nxt) - 1
        assert b.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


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


def _schema(conn) -> list[tuple[str, str, str]]:
    return sorted(
        (r[0], r[1], r[2] or "")
        for r in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")
    )


def _copy_upto(src: Path, dst: Path, last: int) -> None:
    for f in sorted(src.rglob("*.sql")):
        if int(f.name[:4]) <= last:
            out = dst / f.relative_to(src)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, out)


@pytest.mark.parametrize("start", range(1, len(discover())))
def test_upgrading_a_db_with_data_keeps_it_and_matches_a_fresh_schema(tmp_path, start):
    full = sql_root() / "migrations"
    root = tmp_path / "sql"
    _copy_upto(full, root / "migrations", start)
    db = tmp_path / "old.db"
    conn = open_connection(db)
    conn.row_factory = None
    migrate(conn, db_path=db, root=root)
    # a library written by the older app (tables from 0001 only)
    conn.execute(
        "INSERT INTO papers(id,title,abstract,created_at,updated_at,title_norm,is_in_library,arxiv_id) "
        "VALUES (1,'Fast R-CNN','roi pooling',?,?,'fast r cnn',1,'1504.08083'), (2,'R-CNN',NULL,?,?,'r cnn',0,NULL)",
        (NOW, NOW, NOW, NOW),
    )
    conn.execute(
        "INSERT INTO paper_files(id,paper_id,path,source,sha256,parse_status,created_at,chunk_lo,chunk_hi) "
        "VALUES (1,1,'/a.pdf','managed','x','parsed',?,1,1)",
        (NOW,),
    )
    conn.execute("INSERT INTO chunks(id,paper_file_id,page,text) VALUES (1,1,0,'region of interest pooling')")
    conn.execute("INSERT INTO citations(citing_id, cited_id) VALUES (1, 2)")

    _copy_upto(full, root / "migrations", len(discover()))
    applied = migrate(conn, db_path=db, root=root)
    assert [m.version for m in applied] == list(range(start + 1, len(discover()) + 1))
    assert conn.execute("SELECT id, title, arxiv_id FROM papers ORDER BY id").fetchall() == [
        (1, "Fast R-CNN", "1504.08083"),
        (2, "R-CNN", None),
    ]
    assert conn.execute("SELECT citing_id, cited_id FROM citations").fetchall() == [(1, 2)]
    assert conn.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'pooling'").fetchall() == [(1,)]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert len(list(tmp_path.glob(f"old.db.bak-pre{start + 1:04d}-*"))) == 1
    # the upgraded schema is exactly what a new install gets
    fresh = open_connection(tmp_path / "fresh.db")
    migrate(fresh)
    assert _schema(conn) == _schema(fresh)
    conn.close()
    fresh.close()
