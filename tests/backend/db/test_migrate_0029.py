"""0029 (docs/phases/M18.md §18.3): adds `paths.seed_paper_id`. No existing row changes: every path's seed is
NULL, and every other table's content is byte-identical. The column follows a paper delete (SET NULL)."""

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


def test_existing_rows_are_untouched_and_seeds_start_null(tmp_path: Path) -> None:
    conn = open_connection(tmp_path / "m.db")
    migrate(conn, root=_upto(tmp_path, 28))
    conn.execute(
        "INSERT INTO papers(id, title, created_at, updated_at) VALUES (1, 'Faster R-CNN', ?, ?)", (NOW, NOW)
    )
    conn.execute(
        "INSERT INTO paths(id, title, status, input_kind, created_at, updated_at) "
        "VALUES ('path-a', 'Detection', 'active', 'topic', ?, ?)",
        (NOW, NOW),
    )
    conn.commit()
    before = _dump(conn)

    migrate(conn, root=_upto(tmp_path, 29))

    after = _dump(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(paths)")]
    assert cols[-1] == "seed_paper_id"
    assert [r[-1] for r in after["paths"]] == [None], "no backfill"
    after["paths"] = [r[:-1] for r in after["paths"]]
    assert after == before, "no other row changed"
    idx = {r[1] for r in conn.execute("PRAGMA index_list(paths)")}
    assert "ix_paths_seed_paper_id" in idx

    conn.execute(
        "INSERT INTO paths(id, title, status, input_kind, parent_path_id, seed_paper_id, created_at, updated_at) "
        "VALUES ('path-b', 'From one paper', 'queued', 'expand', 'path-a', 1, ?, ?)",
        (NOW, NOW),
    )
    conn.execute("DELETE FROM papers WHERE id = 1")
    assert conn.execute("SELECT seed_paper_id FROM paths WHERE id = 'path-b'").fetchone()[0] is None
