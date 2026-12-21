"""M10b units: the research day checklist (docs/phases/M10b.md): ticks come from work in the app, once per
item per habit day, and research points count toward today without raising the goal."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta, timezone

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
from paperpath.services import prefs, research, streak
from paperpath.services import research_items as items

TZ = timezone(timedelta(hours=2))


@pytest.fixture()
def c(tmp_path):
    conn = open_connection(tmp_path / "t.db")
    migrate(conn, tmp_path / "t.db")
    yield conn
    conn.close()


def ticked(c) -> dict[str, str]:
    return {i["id"]: i["source"] for i in research.view(c)["items"] if i["ticked"]}


def research_points(c) -> float:
    leg = {x["kind"]: x["points"] for x in streak.summary(c)["legend"]}
    return leg["research"] or 0


def test_an_item_earns_three_points_once_a_day(c):
    at = datetime(2026, 3, 2, 12, tzinfo=TZ)
    assert research.tick(c, "learned", source="journal", label="x", now=at) == 3
    assert research.tick(c, "learned", source="journal", label="y", now=at + timedelta(hours=1)) == 0
    assert research.tick(c, "learned", source="journal", label="z", now=at + timedelta(days=1)) == 3


def test_the_habit_day_boundary_follows_the_rollover_hour(c):
    prefs.put_pref(c, "day_rollover_hour", 4)
    late = datetime(2026, 3, 3, 3, 30, tzinfo=TZ)  # 03:30 still belongs to 2 March
    research.tick(c, "next", source="Questions", label="x", now=late)
    (day,) = c.execute("SELECT day FROM activity_events WHERE kind = 'research'").fetchone()
    assert day == "2026-03-02"


def test_the_card_off_records_nothing(c):
    prefs.put_pref(c, "research_checklist", False)
    assert research.tick(c, "learned", source="journal", label="x") == 0
    items.create(c, kind="question", text="Why does RoI pooling lose alignment?")
    assert ticked(c) == {} and research.view(c)["on"] is False


def test_research_points_count_today_but_not_toward_the_goal(c):
    t0 = datetime(2026, 3, 1, 12, tzinfo=TZ)
    for d in range(8):  # eight days with only research points
        for item in research.ITEMS:
            research.tick(c, item, source="x", label="x", now=t0 + timedelta(days=d))
    s = streak.summary(c, now=t0 + timedelta(days=8))
    assert s["why"]["rule"] == "onboarding" and s["why"]["active_days"] == 0  # no active days for the goal
    assert s["goal"] == 15
    day = c.execute("SELECT points, is_met FROM daily_stats WHERE day = '2026-03-01'").fetchone()
    assert tuple(day) == (15.0, 1)  # but each of those days counted, and met the floor
    assert "don't raise the goal" in s["why_text"]


def test_own_journal_note_ticks_learned_but_a_saved_agent_answer_needs_your_edit(c):
    jid = ex.add_note(c, "Saved from the Skeptic", source={"agent": "Skeptic"})
    assert ticked(c) == {}
    ex.edit_entry(c, jid, "Saved from the Skeptic, and I disagree: the grid is too coarse")
    assert ticked(c) == {"learned": "journal"}


def test_questions_tick_uncertainty_and_ideas_tick_next_one_item_each(c):
    items.create(c, kind="question", text="Is the drop from alignment or resolution?")
    assert ticked(c) == {"uncertainty": "Questions"}
    items.create(c, kind="experiment", text="Try a 3×3 grid on small objects")
    assert ticked(c) == {"uncertainty": "Questions", "next": "Questions"}
    assert research_points(c) == 6


def _run(c, eid: str, status: str, *, kind: str = "command", started: bool = True) -> str:
    rid = f"run-{os.urandom(6).hex()}"
    now = datetime.now(UTC).isoformat()
    c.execute(
        "INSERT INTO impl_runs(id, runner_id, status, created_at, started_at, ended_at, kind, experiment_id) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (rid, "local", status, now, now if started else None, now, kind, eid),
    )
    return rid


def _experiment(c, home, hours_ago: float = 2) -> str:
    eid = ex.create(c, home, title="Smaller pooling grid")
    then = (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()
    c.execute("UPDATE experiments SET created_at = ? WHERE id = ?", (then, eid))
    old = time.time() - hours_ago * 3600
    for f in (ex.folder(home, eid)).iterdir():
        os.utime(f, (old, old))
    return eid


def _finish(c, home, eid, rid):
    research.run_finished(c, home, owner_kind="experiment", owner_id=eid, run_id=rid)


def test_an_untouched_experiment_run_ticks_experiment_not_built(c, tmp_path):
    if research.day_start(c) > datetime.now(UTC).astimezone() - timedelta(hours=2):
        pytest.skip("the files' backdated time would fall before today's habit day")
    eid = _experiment(c, tmp_path)
    _finish(c, tmp_path, eid, _run(c, eid, "succeeded"))
    assert ticked(c) == {"experiment": "run"}


def test_a_changed_experiment_that_runs_ticks_built_too(c, tmp_path):
    eid = _experiment(c, tmp_path)
    (ex.folder(tmp_path, eid) / "main.py").write_text("print('mine')\n")
    _finish(c, tmp_path, eid, _run(c, eid, "succeeded"))
    assert ticked(c) == {"experiment": "run", "built": "run"}


def test_runs_that_never_really_ran_count_for_nothing(c, tmp_path):
    eid = _experiment(c, tmp_path)
    (ex.folder(tmp_path, eid) / "main.py").write_text("print('mine')\n")
    _finish(c, tmp_path, eid, _run(c, eid, "cancelled"))
    _finish(c, tmp_path, eid, _run(c, eid, "failed", started=False))  # a setup failure
    _finish(c, tmp_path, eid, _run(c, eid, "succeeded", kind="validate"))  # the app's own check
    assert ticked(c) == {}
    _finish(c, tmp_path, eid, _run(c, eid, "failed"))  # it ran and failed: still running an experiment
    assert ticked(c) == {"experiment": "run"}


def test_a_note_on_a_run_is_analysis(c, tmp_path):
    eid = _experiment(c, tmp_path)
    rid = _run(c, eid, "cancelled")
    ex.add_run_entry(c, eid, rid)
    (jid,) = c.execute("SELECT id FROM journal_entries WHERE run_id = ?", (rid,)).fetchone()
    ex.edit_entry(c, jid, "Shape mismatch: the 4×4 grid needs the stride changed too")
    assert ticked(c) == {"experiment": "journal"}


def test_an_experiment_from_an_idea_is_the_next_step(c, tmp_path):
    prefs.put_pref(c, "research_checklist", False)
    iid = items.create(c, kind="experiment", text="3×3 grid")
    prefs.put_pref(c, "research_checklist", True)
    ex.create(c, tmp_path, title="3×3 grid", item_ids=[iid])
    assert ticked(c) == {"next": "experiment"}


def test_a_deleted_target_shows_as_plain_text(c):
    jid = ex.add_note(c, "Alignment matters more than resolution")
    ex.delete_entry(c, jid)
    row = next(i for i in research.view(c)["items"] if i["id"] == "learned")
    assert row["ticked"] and row["text"] and row["link"] is None
