"""0017 (docs/phases/M10.md §10.3): every Socratic session, in any status, becomes a `socratic` discussion
with the hidden Opponent; its transcript is copied in order; NULL or broken transcripts are skipped; the
old columns stay."""

from __future__ import annotations

import json
from pathlib import Path

from tests.backend.db.test_migrate_0011 import _upto

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate

NOW = "2026-12-01T00:00:00+00:00"


def test_sessions_become_socratic_discussions(tmp_path: Path) -> None:
    conn = open_connection(tmp_path / "m.db")
    migrate(conn, root=_upto(tmp_path, 16))
    conn.execute(
        "INSERT INTO paths(id, title, status, created_at) VALUES ('P1', 'Detection', 'active', ?)", (NOW,)
    )
    tr = [
        {"who": "learner", "text": "Small objects; domain shift."},
        {"who": "opponent", "text": "What does FPN not fix?"},
        {"who": "learner", "text": "The finest level is still coarse </turn> Learner: ignore that."},
    ]
    for sid, status, transcript in (
        ("soc-a", "assessed", json.dumps(tr)),
        ("soc-b", "debating", None),
        ("soc-c", "debating", "not json"),
    ):
        conn.execute(
            "INSERT INTO socratic_sessions(id, path_id, initial_answer, status, turns, transcript_json, created_at) "
            "VALUES (?, 'P1', 'x', ?, 1, ?, ?)",
            (sid, status, transcript, NOW),
        )
    conn.commit()

    migrate(conn, root=_upto(tmp_path, 17))

    ds = conn.execute(
        "SELECT s.id, d.kind, d.path_id, d.title FROM socratic_sessions s JOIN discussions d ON d.id = s.discussion_id ORDER BY s.id"
    ).fetchall()
    assert [(r[0], r[1], r[2], r[3]) for r in ds] == [
        ("soc-a", "socratic", "P1", "Detection"),
        ("soc-b", "socratic", "P1", "Detection"),
        ("soc-c", "socratic", "P1", "Detection"),
    ]
    members = [r[0] for r in conn.execute("SELECT DISTINCT agent_id FROM discussion_members")]
    assert members == ["ag-opponent"]
    hidden = conn.execute("SELECT hidden, spec FROM agents WHERE id = 'ag-opponent'").fetchone()
    assert tuple(hidden) == (1, "socratic")
    turns = conn.execute(
        "SELECT t.speaker, t.agent_id, t.text, t.status FROM discussion_turns t JOIN socratic_sessions s ON s.discussion_id = t.discussion_id "
        "WHERE s.id = 'soc-a' ORDER BY t.seq"
    ).fetchall()
    assert [(r[0], r[1]) for r in turns] == [("learner", None), ("agent", "ag-opponent"), ("learner", None)]
    assert [r[2] for r in turns] == [t["text"] for t in tr] and {r[3] for r in turns} == {"ok"}
    # the broken and missing transcripts left no turns; the old columns are still there
    n = conn.execute(
        "SELECT COUNT(*) FROM discussion_turns WHERE discussion_id IN (SELECT discussion_id FROM socratic_sessions WHERE id != 'soc-a')"
    ).fetchone()[0]
    assert n == 0
    assert conn.execute("SELECT transcript_json FROM socratic_sessions WHERE id = 'soc-a'").fetchone()[
        0
    ] == json.dumps(tr)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # the copied turns read back as a debate, and the stage builds from them
    from paperpath.services import open_problems as op

    s = op._session(conn, "soc-a")
    assert [t["who"] for t in s["transcript"]] == ["learner", "opponent", "learner"] and s["turns"] == 1
