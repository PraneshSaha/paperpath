"""Schema guards: snapshot in sync, SQLModel mirror in sync, DB rules from the stress test."""

from __future__ import annotations

from paperpath.db import gen_models
from paperpath.db.migrate import sql_root
from paperpath.db.schema_dump import build_reference_db, render

FTS_VEC_PREFIXES = ("chunks_fts", "library_fts", "vec_")


def _tables(conn):
    return [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%' "
            "AND name NOT LIKE 'sqlite_%'"
        )
        if not r[0].startswith(FTS_VEC_PREFIXES)
    ]


def test_schema_snapshot_matches_migrations():
    expected = render(build_reference_db())
    out = sql_root() / "schema"
    stale = [f for f, text in expected.items() if not (out / f).exists() or (out / f).read_text() != text]
    assert not stale, f"sql/schema is stale for {stale}: run `paperpath db dump-schema`"


def test_sqlmodel_mirror_matches_migrations():
    from pathlib import Path

    import paperpath.db.models as models

    current = Path(models.__file__).read_text()
    assert current == gen_models.generate(), "db/models.py is stale: run `paperpath db gen-models`"


def test_every_fk_column_is_indexed_and_has_on_delete():
    conn = build_reference_db()
    unindexed, no_action = [], []
    for t in _tables(conn):
        leads = {
            info[2]
            for il in conn.execute(f"PRAGMA index_list('{t}')")
            for info in list(conn.execute(f"PRAGMA index_info('{il[1]}')"))[:1]
        }
        pk = [r[1] for r in sorted(conn.execute(f"PRAGMA table_info('{t}')"), key=lambda r: r[5]) if r[5] > 0]
        if pk:
            leads.add(pk[0])
        for fk in conn.execute(f"PRAGMA foreign_key_list('{t}')"):
            if fk[3] not in leads:
                unindexed.append(f"{t}.{fk[3]}")
            if fk[6] == "NO ACTION":
                no_action.append(f"{t}.{fk[3]}")
    assert unindexed == [], f"FK columns without a leading index: {unindexed}"
    assert no_action == [], f"FKs without an explicit ON DELETE: {no_action}"


def test_every_table_has_a_primary_key():
    conn = build_reference_db()
    missing = [t for t in _tables(conn) if not any(r[5] for r in conn.execute(f"PRAGMA table_info('{t}')"))]
    assert missing == []


def test_index_naming_convention():
    conn = build_reference_db()
    bad = [
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")
        if not r[0].startswith(("ix_", "uq_"))
    ]
    assert bad == []
