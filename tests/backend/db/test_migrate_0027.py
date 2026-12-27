"""0027 (docs/phases/M16.md §16.3): adds pass 4's suggestions, link purposes and Reproduce goals. No existing
row changes: every link's purpose starts NULL (nothing is pass 4's until the learner says so), and every other
table's content is byte-identical."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from tests.backend.db.test_migrate_0011 import _upto

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate

NOW = "2026-12-01T00:00:00+00:00"


def _dump(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'schema_migrations'"
        )
    ]
    return {t: sorted(tuple(r) for r in conn.execute(f'SELECT * FROM "{t}"')) for t in tables}


def test_existing_rows_are_untouched_and_purposes_start_null(tmp_path: Path) -> None:
    conn = open_connection(tmp_path / "m.db")
    migrate(conn, root=_upto(tmp_path, 26))
    conn.execute(
        "INSERT INTO papers(id, title, created_at, updated_at) VALUES (1, 'GridPool', ?, ?)", (NOW, NOW)
    )
    conn.execute(
        "INSERT INTO experiments(id, title, status, created_at, updated_at) VALUES ('exp-a', 'Probe', 'running', ?, ?)",
        (NOW, NOW),
    )
    conn.execute("INSERT INTO experiment_papers(experiment_id, paper_id) VALUES ('exp-a', 1)")
    conn.execute("INSERT INTO pass_progress(paper_id, pass_no, done_at) VALUES (1, 4, ?)", (NOW,))
    conn.commit()
    before = _dump(conn)

    migrate(conn, root=_upto(tmp_path, 27))

    after = _dump(conn)
    links = after.pop("experiment_papers")
    assert links == [("exp-a", 1, None)], "the link stays; its purpose is NULL"
    for t in ("mechanism_suggestions", "reproduce_goals"):
        assert after.pop(t) == []
    before.pop("experiment_papers")
    assert after == before, "no other row changed"
    assert (
        conn.execute("SELECT done_at FROM pass_progress WHERE paper_id = 1 AND pass_no = 4").fetchone()[0]
        == NOW
    )
