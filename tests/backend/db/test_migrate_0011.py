"""0011 (docs/phases/M9a.md §9.1): impl_runs rebuilt with a nullable workspace keeps every row, its order
and its indexes; spend moves to one row per (month, provider)."""

from __future__ import annotations

import shutil
from pathlib import Path

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate, sql_root

NOW = "2026-12-01T00:00:00Z"


def _upto(tmp_path: Path, last: int) -> Path:
    root = tmp_path / f"sql{last}"
    (root / "migrations").mkdir(parents=True)
    src = sql_root() / "migrations"
    for f in sorted(src.rglob("*.sql")):
        if int(f.name[:4]) <= last:
            dst = root / "migrations" / f.relative_to(src)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, dst)
    return root


def test_runs_rebuild_keeps_rows_order_and_indexes(tmp_path):
    root = _upto(tmp_path, 10)
    conn = open_connection(tmp_path / "m.db")
    migrate(conn, root=root)
    # parents only need to exist for the copy's own foreign keys
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute(
        "INSERT INTO impl_workspaces(id, exercise_id, dir_path, updated_at) VALUES ('W1','E1','w',?)", (NOW,)
    )
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(
        "INSERT INTO runners(id, kind, name, created_at) VALUES ('runpod','runpod','RunPod',?)", (NOW,)
    )
    # same created_at: ties are broken by rowid, so insertion order must survive
    ids = ["run-c", "run-a", "run-b"]
    for i, rid in enumerate(ids):
        conn.execute(
            "INSERT INTO impl_runs(id, workspace_id, runner_id, level, status, created_at, kind, price_per_hr, cost_actual) "
            "VALUES (?, 'W1', ?, 1, 'succeeded', ?, 'tests', ?, ?)",
            (rid, "runpod" if i == 1 else "local", NOW, 0.5 if i == 1 else None, 0.25 if i == 1 else None),
        )
    conn.execute(
        "INSERT INTO spend_ledger(month, runpod_usd, cap_usd) VALUES ('2026-11', 3.5, 20), ('2026-12', 0, 20)"
    )
    before = [tuple(r) for r in conn.execute("SELECT * FROM impl_runs ORDER BY rowid")]

    migrate(conn, root=_upto(tmp_path, 11))

    assert [tuple(r) for r in conn.execute("SELECT * FROM impl_runs ORDER BY rowid")] == before
    assert [
        r[0] for r in conn.execute("SELECT id FROM impl_runs ORDER BY created_at DESC, rowid DESC")
    ] == ids[::-1]
    idx = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='impl_runs'")
    }
    assert {
        "ix_impl_runs_level_id",
        "ix_impl_runs_live",
        "ix_impl_runs_runner_id",
        "ix_impl_runs_workspace_id_created_at",
    } <= idx
    # a run that belongs to no workspace is now allowed (an experiment's, from M9a-2)
    conn.execute(
        "INSERT INTO impl_runs(id, runner_id, status, created_at, kind) VALUES ('run-x', 'local', 'queued', ?, 'command')",
        (NOW,),
    )
    # spend: RunPod's months carried over, empty months dropped, the old table gone
    assert [tuple(r) for r in conn.execute("SELECT month, provider, usd FROM spend")] == [
        ("2026-11", "runpod", 3.5)
    ]
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name='spend_ledger'").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check(impl_runs)").fetchall() == []
