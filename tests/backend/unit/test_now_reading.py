"""The sidebar's Now reading list (/today `reading`): papers read lately, newest activity first; finished
papers and papers done or awaiting review on a path are left out."""

from __future__ import annotations

import pytest

from paperpath.api.habit import READING_LIMIT, _reading
from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate


@pytest.fixture()
def c(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    c.execute("INSERT INTO paths(id, title, status) VALUES ('p1', 'Path', 'active')")
    yield c
    c.close()


def paper(c, pid, read_at=None, *, page=None, finished=False, node_status=None):
    c.execute(
        "INSERT INTO papers(id, title, title_norm, year, is_in_library, created_at, updated_at) "
        "VALUES (?, ?, ?, 2020, 1, '2026-12-01', '2026-12-01')",
        (pid, f"Paper {pid}", f"paper {pid}"),
    )
    if read_at:
        c.execute("INSERT INTO activity_events(id, ts, kind, points, paper_id) VALUES (?, ?, 'read', 1, ?)",
                  (f"e{pid}", read_at, pid))  # fmt: skip
    if page is not None or finished:
        c.execute("INSERT INTO reading_progress(paper_id, last_page, finished_at) VALUES (?, ?, ?)",
                  (pid, page, "2026-12-01T00:00:00+00:00" if finished else None))  # fmt: skip
    if node_status:
        c.execute("INSERT INTO path_nodes(id, path_id, paper_id, status, order_idx) VALUES (?, 'p1', ?, ?, ?)",
                  (f"n{pid}", pid, node_status, pid))  # fmt: skip


def test_newest_activity_first_without_finished_or_done_papers(c):
    paper(c, 1, "2026-12-13T10:00:00+00:00", page=0, node_status="reading")
    paper(c, 2, "2026-12-20T10:00:00+00:00", page=2)  # from the library: no path node
    paper(c, 3, "2026-12-19T10:00:00+00:00", page=9, node_status="reading")
    paper(c, 4, "2026-12-20T11:00:00+00:00", page=5, finished=True)
    paper(c, 5, "2026-12-20T12:00:00+00:00", page=5, node_status="done")
    paper(c, 6, "2026-12-20T12:00:00+00:00", page=5, node_status="needs_review")
    paper(c, 7)  # never opened
    got = _reading(c)
    assert [r["paper_id"] for r in got] == [2, 3, 1]
    assert got[0]["node_id"] is None and got[0]["page"] == 3 and got[1]["node_id"] == "n3"


def test_at_most_the_limit(c):
    for i in range(1, READING_LIMIT + 3):
        paper(c, i, f"2026-12-{i:02d}T10:00:00+00:00")
    assert len(_reading(c)) == READING_LIMIT


def test_a_quiz_waiting_on_its_passes_is_not_ready(c, monkeypatch):
    from paperpath.api import habit

    paper(c, 1, "2026-12-20T10:00:00+00:00", page=0, node_status="reading")
    monkeypatch.setattr(habit.qsvc, "current_quiz", lambda c, nid: {"status": "ready"})
    monkeypatch.setattr(habit.steps, "quiz_lock", lambda c, nid: "Do the passes first.")
    assert _reading(c)[0]["quiz"] is None
    monkeypatch.setattr(habit.steps, "quiz_lock", lambda c, nid: None)
    assert _reading(c)[0]["quiz"] == "ready"
