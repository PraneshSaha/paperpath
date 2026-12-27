"""M10a + M16 (docs/phases/M10a.md, M16.md §16.1.1): a primary paper follows passes → quiz → finish, with no
implementation step; Reproduce is carried beside the steps and never gates. The rule lives in
services/steps.py; these check it on a schema-only database with the fewest rows each case needs."""

from __future__ import annotations

from pathlib import Path

import pytest

from paperpath.db.schema_dump import build_reference_db
from paperpath.services import impl, passes, quiz, reproduce, steps

NOW = "2026-12-19T10:00:00+00:00"


_code = {}


@pytest.fixture()
def c(pass4_code):
    conn = build_reference_db()
    conn.execute("PRAGMA foreign_keys = OFF")  # only the rows the rule reads
    _code["add"] = pass4_code
    yield conn
    conn.close()


def paper(c, pid=1):
    c.execute(
        "INSERT INTO papers(id, title, created_at, updated_at) VALUES (?,?,?,?)",
        (pid, f"Paper {pid}", NOW, NOW),
    )
    return pid


def path(c, path_id="pa1", status="active", archived=None):
    c.execute(
        "INSERT INTO paths(id, title, input_kind, status, archived_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (path_id, f"Path {path_id}", "topic", status, archived, NOW, NOW),
    )
    return path_id


def node(c, path_id, pid, nid=None, status="reading", impl_kind="full"):
    nid = nid or f"n-{path_id}-{pid}"
    c.execute(
        "INSERT INTO path_nodes(id, path_id, paper_id, order_idx, is_on_spine, status, implementability) VALUES (?,?,?,?,?,?,?)",
        (nid, path_id, pid, 0, 1, status, impl_kind),
    )
    return nid


def primary(c, path_id, pid, value=1):
    c.execute(
        "INSERT INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,?,?)",
        (path_id, pid, value, NOW),
    )


HOME = Path("/nonexistent-home")  # code evidence here comes from notebook cells, which need no folder


def all_passes(c, pid):
    """Every pass done; pass 4 with code run in a pass 4 experiment (the shared fixture)."""
    _code["add"](c, pid)
    for n in passes.PASSES:
        passes.set_done(c, HOME, pid, n, True)


def finished(c, pid):
    c.execute(
        "INSERT INTO reading_progress(paper_id, last_page, max_page, finished_at) VALUES (?,?,?,?)",
        (pid, 0, 0, NOW),
    )


def pass_level(c, nid, pid, level):
    ex = c.execute("SELECT id FROM impl_exercises WHERE path_node_id = ?", (nid,)).fetchone()
    if ex is None:
        c.execute(
            "INSERT INTO impl_exercises(id, path_node_id, paper_id, created_at) VALUES (?,?,?,?)",
            (f"ex-{nid}", nid, pid, NOW),
        )
        ex = (f"ex-{nid}",)
    c.execute(
        "INSERT INTO impl_levels(id, exercise_id, level, status, passed_at, created_at) VALUES (?,?,?,?,?,?)",
        (f"lv-{nid}-{level}", ex[0], level, "ready", NOW, NOW),
    )


def test_not_primary_is_unaffected(c):
    pid = paper(c)
    nid = node(c, path(c), pid)
    s = steps.steps(c, pid)
    assert not s["primary"] and s["can_finish"] and s["next"] == "finish"
    passes.set_done(c, HOME, pid, 3, True)  # passes in any order
    passes.set_done(c, HOME, pid, 4, True)  # no code needed off the steps
    steps.require_finish(c, pid)
    steps.require_quiz_open(c, nid)


def test_suggested_or_dismissed_isnt_primary(c):
    pid = paper(c)
    p = path(c)
    node(c, p, pid)
    primary(c, p, pid, value=0)
    assert not steps.steps(c, pid)["primary"]


def test_the_steps_in_order(c):
    pid = paper(c)
    p = path(c)
    nid = node(c, p, pid, impl_kind="partial")
    primary(c, p, pid)
    s = steps.steps(c, pid)
    assert s["primary"] and s["next"] == "passes" and not s["can_finish"]
    assert s["paths"][0]["quiz"]["status"] == "locked"
    assert "pass 1" in s["missing"] and "the quiz" in s["missing"]
    assert not any("implementation" in m for m in s["missing"])

    # passes go in order
    with pytest.raises(passes.PassError, match="pass 1 first"):
        passes.set_done(c, HOME, pid, 2, True)
    with pytest.raises(steps.StepsError):
        steps.require_quiz_open(c, nid)
    with pytest.raises(steps.StepsError):
        steps.require_finish(c, pid)
    all_passes(c, pid)
    s = steps.steps(c, pid)
    assert s["next"] == "quiz" and s["paths"][0]["quiz"]["status"] == "ready"
    steps.require_quiz_open(c, nid)

    # below 70% isn't passed
    c.execute(
        "INSERT INTO quizzes(id, path_node_id, paper_id, status, score, created_at) VALUES ('q1',?,?,?,?,?)",
        (nid, pid, "submitted", 0.6, NOW),
    )
    c.execute("UPDATE path_nodes SET status = 'needs_review' WHERE id = ?", (nid,))
    s = steps.steps(c, pid)
    assert s["paths"][0]["quiz"]["status"] == "below" and not s["can_finish"]

    # the quiz passed: finish, with no implementation level passed
    c.execute("UPDATE path_nodes SET status = 'done' WHERE id = ?", (nid,))
    s = steps.steps(c, pid)
    assert s["can_finish"] and s["next"] == "finish" and s["missing"] == []
    assert "impl" not in s["paths"][0]
    assert steps.require_finish(c, pid) is True


def test_a_quiz_passed_on_another_path_counts(c):
    pid = paper(c)
    p = path(c)
    node(c, p, pid, impl_kind=None)
    primary(c, p, pid)
    all_passes(c, pid)
    c.execute(
        "INSERT INTO paper_quiz_best(paper_id, best_score, at) VALUES (?,?,?)", (pid, quiz.PASS + 0.05, NOW)
    )
    s = steps.steps(c, pid)
    assert s["paths"][0]["quiz"]["status"] == "passed"
    assert s["can_finish"], "the passes and the quiz are enough"


def test_every_active_primary_path_counts_but_not_archived_or_rebuilt_ones(c):
    pid = paper(c)
    a, b = path(c, "pa"), path(c, "pb")
    arch = path(c, "pc", archived=NOW)
    gone = path(c, "pd")  # primary, but the path was rebuilt without this paper: no node
    for p in (a, b, arch):
        node(c, p, pid, impl_kind="none")
    for p in (a, b, arch, gone):
        primary(c, p, pid)
    all_passes(c, pid)
    c.execute("UPDATE path_nodes SET status = 'done' WHERE path_id = ?", (a,))
    s = steps.steps(c, pid, b)
    assert [x["path_id"] for x in s["paths"]] == [b, a], (
        "the reader's path first; archived and node-less don't gate"
    )
    assert not s["can_finish"] and any("Path pb" in m for m in s["missing"])
    c.execute("UPDATE path_nodes SET status = 'done' WHERE path_id = ?", (b,))
    assert steps.steps(c, pid)["can_finish"]


def test_a_locked_node_waits_for_the_path(c):
    pid = paper(c)
    p = path(c)
    node(c, p, pid, status="locked")
    primary(c, p, pid)
    all_passes(c, pid)
    s = steps.steps(c, pid)
    assert s["paths"][0]["quiz"]["status"] == "waiting" and not s["can_finish"]


def test_reopen_unmet_is_idempotent_and_targeted(c):
    unmet, met, plain, locked = paper(c, 1), paper(c, 2), paper(c, 3), paper(c, 4)
    p = path(c)
    for pid in (unmet, met, plain):
        node(c, p, pid, impl_kind="none")
    node(c, p, locked, status="locked")
    for pid in (unmet, met, locked):
        primary(c, p, pid)
    all_passes(c, met)
    c.execute("UPDATE path_nodes SET status = 'done' WHERE paper_id = ?", (met,))
    for pid in (unmet, met, plain, locked):
        finished(c, pid)

    assert steps.reopen_unmet(c) == [unmet]
    rows = dict(c.execute("SELECT paper_id, finished_at IS NOT NULL FROM reading_progress").fetchall())
    assert rows == {unmet: 0, met: 1, plain: 1, locked: 1}
    assert steps.steps(c, unmet)["reopened"] is True
    assert c.execute(
        "SELECT steps_met_at IS NOT NULL FROM reading_progress WHERE paper_id = ?", (met,)
    ).fetchone()[0]
    assert steps.reopen_unmet(c) == [], "nothing changes the second time"

    # a pass undone later doesn't reopen a paper finished through its steps
    passes.set_done(c, HOME, met, 5, False)
    assert steps.reopen_unmet(c) == []

    # a finished paper made primary later is checked then
    passes.set_primary(c, p, plain, True)
    assert (
        c.execute("SELECT finished_at FROM reading_progress WHERE paper_id = ?", (plain,)).fetchone()[0]
        is None
    )

    steps.seen_notice(c, unmet)
    assert steps.steps(c, unmet)["reopened"] is False


@pytest.mark.parametrize("kind", ["full", "partial", "none"])
def test_a_primary_paper_finishes_after_the_passes_and_quiz_with_no_levels(c, kind):
    pid = paper(c)
    p = path(c)
    nid = node(c, p, pid, impl_kind=kind)
    primary(c, p, pid)
    all_passes(c, pid)
    s = steps.steps(c, pid)
    assert s["next"] == "quiz"
    c.execute("UPDATE path_nodes SET status = 'done' WHERE id = ?", (nid,))
    s = steps.steps(c, pid)
    assert s["can_finish"] and s["next"] == "finish" and s["missing"] == []
    assert s["reproduce"]["status"] == "none"
    assert len(s["reproduce"]["guided"]) == (0 if kind == "none" else 1)


def test_next_never_returns_impl_and_reproduce_never_gates(c):
    pid = paper(c)
    p = path(c)
    nid = node(c, p, pid, impl_kind="full")
    primary(c, p, pid)
    seen = {steps.steps(c, pid)["next"]}
    reproduce.activate(c, pid)
    all_passes(c, pid)
    seen.add(steps.steps(c, pid)["next"])
    c.execute("UPDATE path_nodes SET status = 'done' WHERE id = ?", (nid,))
    s = steps.steps(c, pid)
    seen.add(s["next"])
    assert "impl" not in seen and seen == {"passes", "quiz", "finish"}
    assert s["reproduce"]["status"] == "active" and s["can_finish"], "an active goal doesn't gate"
    assert not any("reproduc" in m.lower() for m in s["missing"])


def test_guided_levels_open_without_the_quiz_and_set_the_goal(c, tmp_path):
    pid = paper(c)
    p = path(c)
    nid = node(c, p, pid)
    primary(c, p, pid)
    lid, _job = impl.open_level(c, tmp_path, nid, 1)  # no passes, no quiz: the gate is gone
    assert lid and reproduce.status(c, pid) == "active"
    pass_level(c, nid, pid, 2)
    s = steps.steps(c, pid)
    cur = s["reproduce"]["current"]
    assert cur["node_id"] == nid and cur["levels"] == 3 and cur["levels_passed"] == 1
    assert not s["can_finish"], "passed levels never stand in for the passes"


def test_every_pass_is_required_and_only_mark_done_completes_one(c):
    pid = paper(c)
    p = path(c)
    nid = node(c, p, pid, impl_kind="none")
    primary(c, p, pid)
    _code["add"](c, pid)
    for n in (1, 2, 3, 4):
        passes.set_done(c, HOME, pid, n, True)
    passes.save_answer(c, pid, "p5.learned", "a lot")  # an answer alone doesn't complete pass 5
    c.execute("UPDATE path_nodes SET status = 'done' WHERE id = ?", (nid,))
    s = steps.steps(c, pid)
    assert s["passes"]["strip"][4] == "started" and not s["can_finish"] and "pass 5" in s["missing"]
