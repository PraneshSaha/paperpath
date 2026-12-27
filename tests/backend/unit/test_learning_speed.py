"""M15 (docs/phases/M15.md): focus slots, which pass gets the time, the backfill, the summaries and trends,
experiment milestones and experiments per path. Behaviour on a schema-only database with a driven clock."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from paperpath.db.schema_dump import build_reference_db
from paperpath.services import experiments as exps
from paperpath.services import focus, library, milestones, notebooks, passes, paths, speed, streak

T0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
NOW = T0.isoformat(timespec="seconds")


@pytest.fixture()
def c():
    conn = build_reference_db()
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def paper(c, pid=1, title=None, abstract=None):
    c.execute(
        "INSERT INTO papers(id, title, abstract, created_at, updated_at) VALUES (?,?,?,?,?)",
        (pid, title or f"Paper {pid}", abstract, NOW, NOW),
    )
    return pid


def path(c, path_id="pa1", status="active", archived=None, kind="topic"):
    c.execute(
        "INSERT INTO paths(id, title, input_kind, status, archived_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (path_id, f"Path {path_id}", kind, status, archived, NOW, NOW),
    )
    return path_id


def node(c, path_id, pid, order=0, anchor=0):
    nid = f"n-{path_id}-{pid}"
    c.execute(
        "INSERT INTO path_nodes(id, path_id, paper_id, order_idx, stage_idx, is_on_spine, is_anchor, status) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (nid, path_id, pid, order, 0, 1, anchor, "reading"),
    )
    return nid


def primary(c, path_id, pid, decided=NOW):
    c.execute(
        "INSERT INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,?,?)",
        (path_id, pid, 1, decided),
    )


def primary_paper(c, pid=1, path_id="pa1", **kw):
    paper(c, pid, **kw)
    if c.execute("SELECT 1 FROM paths WHERE id = ?", (path_id,)).fetchone() is None:
        path(c, path_id)
    node(c, path_id, pid, order=pid)
    primary(c, path_id, pid)
    return pid


def done(c, pid, n, when: datetime):
    c.execute(
        "INSERT OR REPLACE INTO pass_progress(paper_id, pass_no, done_at) VALUES (?,?,?)",
        (pid, n, when.isoformat(timespec="seconds")),
    )


def beat(c, pid, when, surface="read", kind="paper"):
    return focus.record(c, kind, pid, surface, 15, now=when)


def slots(c, pid=None):
    q = "SELECT slot, paper_id, experiment_id, pass_no, surface, source FROM focus_slots"
    args: tuple = ()
    if pid is not None:
        q += " WHERE paper_id = ?"
        args = (pid,)
    return c.execute(q + " ORDER BY slot", args).fetchall()


def experiment(c, home: Path | None = None, eid="exp-000000000001", papers=(), status="planned", **cols):
    c.execute(
        "INSERT INTO experiments(id, title, status, created_at, updated_at) VALUES (?,?,?,?,?)",
        (eid, f"Experiment {eid[-2:]}", status, NOW, NOW),
    )
    for pid in papers:
        c.execute("INSERT INTO experiment_papers(experiment_id, paper_id) VALUES (?,?)", (eid, pid))
    for k, v in cols.items():
        c.execute(f"UPDATE experiments SET {k} = ? WHERE id = ?", (v, eid))
    if home is not None:
        d = exps.folder(home, eid)
        d.mkdir(parents=True)
        (d / "main.py").write_text(exps.MAIN_PY.format(title="t", hypothesis="h"))
        (d / "requirements.txt").write_text(exps.REQUIREMENTS)
    return eid


# ---- slots and attribution ------------------------------------------------------------------------------
def test_one_slot_first_writer_wins_and_zero_seconds_write_nothing(c):
    pid = primary_paper(c)
    other = paper(c, 2)
    eid = experiment(c, papers=[other])
    e2 = experiment(c, eid="exp-000000000002")
    assert beat(c, pid, at(0))
    assert not beat(c, other, at(0.1), surface="passes")  # same 15 s slot, another page: ignored
    assert not focus.record(c, "experiment", eid, "experiment", 15, now=at(0.2))
    assert [(s[1], s[4]) for s in slots(c)] == [(pid, "read")]
    assert focus.record(c, "experiment", eid, "experiment", 15, now=at(1))
    assert not focus.record(c, "experiment", e2, "experiment", 15, now=at(1.1))  # two experiments, one slot
    assert slots(c)[-1][2] == eid
    assert not focus.record(c, "paper", pid, "read", 0, now=at(2))  # page flip and Finish PUTs
    assert len(slots(c)) == 2


def test_a_paper_that_isnt_primary_gets_slots_with_no_pass(c):
    pid = paper(c)
    beat(c, pid, at(0))
    assert slots(c, pid)[0][3] is None


def test_beats_go_to_the_lowest_pass_not_done_and_old_slots_keep_theirs(c, tmp_path):
    pid = primary_paper(c)
    beat(c, pid, at(0))
    passes.set_done(c, tmp_path, pid, 1, True)
    c.execute("UPDATE pass_progress SET done_at = ? WHERE paper_id = ?", (at(1).isoformat(), pid))
    beat(c, pid, at(2))
    c.execute("DELETE FROM pass_progress WHERE paper_id = ? AND pass_no = 1", (pid,))  # un-marked
    beat(c, pid, at(3))
    assert [s[3] for s in slots(c, pid)] == [1, 2, 1]


def test_pass_at_handles_gaps_and_a_beat_at_done_goes_to_the_next_pass_live_and_backfill(c):
    pid = primary_paper(c)
    done(c, pid, 1, at(0))
    done(c, pid, 3, at(0))
    assert focus.pass_at(c, pid, int(at(5).timestamp())) == 2
    done(c, pid, 2, at(10))
    beat(c, pid, at(10))  # exactly at pass 2's done
    live = slots(c, pid)[-1][3]
    c.execute("UPDATE focus_slots SET pass_no = NULL")
    focus.reattribute(c, [pid])
    assert live == slots(c, pid)[-1][3] == 4


def test_timestamp_formats_compare_as_the_same_instant():
    s = "2026-12-25T07:08:26"
    assert focus.unix(s + "+00:00") == focus.unix(s + ".000000Z") == focus.unix(s + ".000000+00:00")
    assert focus.unix(s + ".900000Z") // focus.SLOT == focus.unix(s + "+00:00") // focus.SLOT


def test_a_timezone_change_keeps_slots_and_done_on_the_right_side(c):
    pid = primary_paper(c)
    done(c, pid, 1, at(0))
    ist = timezone(timedelta(hours=5, minutes=30))
    beat(c, pid, at(30).astimezone(ist))  # after the done, read in another timezone
    beat(c, pid, (at(-30)).astimezone(timezone(timedelta(hours=-8))))  # before it, in yet another
    assert [s[3] for s in slots(c, pid)] == [1, 2]


# ---- becoming primary later --------------------------------------------------------------------------------
def _unattributed(c, pid):
    paper(c, pid)
    beat(c, pid, at(10 * pid))
    beat(c, pid, at(10 * pid + 1))
    assert all(s[3] is None for s in slots(c, pid))


def test_set_primary_and_accept_suggestions_fill_earlier_slots(c):
    path(c)
    _unattributed(c, 1)
    node(c, "pa1", 1)
    passes.set_primary(c, "pa1", 1, True)
    assert {s[3] for s in slots(c, 1)} == {1}
    _unattributed(c, 2)
    node(c, "pa1", 2, order=2, anchor=1)  # a topic path's anchor: suggested
    assert passes.accept_suggestions(c, "pa1") == [2]
    assert {s[3] for s in slots(c, 2)} == {1}


def test_finalise_and_unarchive_fill_earlier_slots(c):
    path(c, "pd", status="draft")
    _unattributed(c, 1)
    node(c, "pd", 1)
    primary(c, "pd", 1)
    c.execute("DELETE FROM focus_slots")
    beat(c, 1, at(0))  # a draft path isn't active: no pass yet
    assert slots(c, 1)[0][3] is None
    paths.finalise(c, "pd")
    assert slots(c, 1)[0][3] == 1
    paths.update_path(c, "pd", title=None, archived=True)
    beat(c, 1, at(5))  # archived: new beats store no pass …
    assert slots(c, 1)[-1][3] is None
    paths.update_path(c, "pd", title=None, archived=False)
    assert slots(c, 1)[-1][3] == 1  # … until it's unarchived


def test_merge_moves_slots_keeps_the_progress_with_more_reading_and_reattributes(c):
    path(c)
    for pid in (1, 2):
        paper(c, pid)
        c.execute("INSERT INTO reading_progress(paper_id, last_page) VALUES (?,?)", (pid, pid))
    beat(c, 1, at(0))
    beat(c, 1, at(1))
    beat(c, 2, at(2))
    node(c, "pa1", 2)
    primary(c, "pa1", 2)
    c.execute("INSERT INTO pass_time(paper_id, pass_no, partial) VALUES (1, 1, 1)")
    library.merge_papers(c, src=1, dst=2)
    rows = slots(c, 2)
    assert len(rows) == 3 and {r[3] for r in rows} == {1}  # moved with one UPDATE, then reattributed
    assert c.execute("SELECT last_page FROM reading_progress WHERE paper_id = 2").fetchone()[0] == 1
    assert tuple(c.execute("SELECT partial FROM pass_time WHERE paper_id = 2").fetchone()) == (1,)
    paper(c, 3)
    beat(c, 3, at(9))
    c.execute("DELETE FROM papers WHERE id = 3")
    assert slots(c)[-1][1] is None  # a deleted paper leaves its slots counting nowhere


def test_archived_path_keeps_history_in_summaries(c):
    pid = primary_paper(c)
    beat(c, pid, at(0))
    done(c, pid, 1, at(5))
    before = speed.papers(c, int(at(60).timestamp()))
    paths.update_path(c, "pa1", title=None, archived=True)
    during = speed.papers(c, int(at(60).timestamp()))
    paths.update_path(c, "pa1", title=None, archived=False)
    after = speed.papers(c, int(at(60).timestamp()))

    def strip(ps):
        return [(p["paper_id"], [(q["n"], q["active_s"], q["state"]) for q in p["passes"]]) for p in ps]

    assert strip(before) == strip(during) == strip(after) and before
    assert speed.current(during) == []  # not in progress while archived, still in the metric


# ---- experiments and discussions --------------------------------------------------------------------------
def test_experiment_time_counts_toward_a_paper_from_pass_4(c):
    pid = primary_paper(c)
    eid = experiment(c, papers=[pid])
    focus.record(c, "experiment", eid, "experiment", 15, now=at(0))
    assert slots(c)[-1][1:4] == (None, eid, None)  # pass 1: experiment time only
    for n in (1, 2, 3):
        done(c, pid, n, at(1))
    focus.record(c, "experiment", eid, "experiment", 15, now=at(2))
    assert slots(c)[-1][1:4] == (pid, eid, 4)
    lonely = experiment(c, eid="exp-000000000003")
    focus.record(c, "experiment", lonely, "experiment", 15, now=at(3))
    assert slots(c)[-1][1:3] == (None, lonely)


def test_two_candidate_papers_the_most_recently_worked_on_gets_the_slot(c):
    a, b = primary_paper(c, 1), primary_paper(c, 2)
    for pid in (a, b):
        for n in (1, 2, 3):
            done(c, pid, n, at(0))
    eid = experiment(c, papers=[a, b])
    beat(c, a, at(1))
    beat(c, b, at(2))
    focus.record(c, "experiment", eid, "experiment", 15, now=at(3))
    assert slots(c)[-1][1] == b


def test_discussions_count_on_any_pass_through_papers_and_from_pass_4_through_their_experiment(c):
    pid = primary_paper(c)
    eid = experiment(c, papers=[pid])
    for did, kind, exp_id, path_id in (("d-paper", "question", None, None), ("d-exp", "experiment", eid, None),
                                       ("d-path", "socratic", None, "pa1")):  # fmt: skip
        c.execute(
            "INSERT INTO discussions(id, title, kind, experiment_id, path_id, token_cap, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (did, did, kind, exp_id, path_id, 1000, NOW, NOW),
        )
    c.execute("INSERT INTO discussion_papers(discussion_id, paper_id) VALUES ('d-paper', ?)", (pid,))
    focus.record(c, "discussion", "d-paper", "discussion", 15, now=at(0))
    assert slots(c)[-1][1:4] == (pid, None, 1)
    focus.record(c, "discussion", "d-exp", "discussion", 15, now=at(1))
    assert slots(c)[-1][1:4] == (None, eid, None)  # pass 1: only the experiment's
    assert not focus.record(c, "discussion", "d-path", "discussion", 15, now=at(2))  # path-only: nothing
    assert len(slots(c)) == 2
    with pytest.raises(focus.FocusError):
        focus.record(c, "discussion", "d-missing", "discussion", 15, now=at(3))


# ---- the backfill ----------------------------------------------------------------------------------------
def _read_event(c, pid, when: datetime, key=None):
    c.execute(
        "INSERT INTO activity_events(id, ts, day, kind, points, idempotency_key, paper_id) VALUES (?,?,?,?,?,?,?)",
        (f"ev-{key or when.timestamp()}-{pid}", when.isoformat(timespec="seconds"), "2026-12-19", "read", 0.25,
         key or f"read:{pid}:{int(when.timestamp()) // 15}", pid),
    )  # fmt: skip


def _answer(c, pid, key, when: datetime):
    c.execute(
        "INSERT INTO pass_answers(paper_id, question_key, text, updated_at) VALUES (?,?,?,?)",
        (pid, key, "an answer", when.isoformat(timespec="seconds")),
    )


def test_backfill_counts_distinct_read_events_splits_at_done_and_judges_partial_once(c):
    pid = primary_paper(c)
    for m in range(0, 20):  # pass 1: 20 beats, answered in the reader
        _read_event(c, pid, at(m))
    _read_event(c, pid, at(0) + timedelta(seconds=5), key="dup")  # the same slot twice: one slot
    _answer(c, pid, "p1.problem", at(10))
    done(c, pid, 1, at(20))
    for m in range(30, 40):  # pass 2: answers saved where nothing was timed
        _read_event(c, pid, at(m))
    for k, m in (("p2.a", 60), ("p2.b", 70), ("p2.c", 39)):
        _answer(c, pid, k, at(m))
    done(c, pid, 2, at(80))
    _read_event(c, 999, at(90))  # a paper merged or deleted long ago: no FK on activity_events
    assert focus.backfill(c, now=at(100))
    distinct = c.execute(
        "SELECT COUNT(DISTINCT CAST(strftime('%s', ts) AS INTEGER) / 15) FROM activity_events WHERE paper_id = ?",
        (pid,),
    ).fetchone()[0]
    rows = slots(c, pid)
    assert len(rows) == distinct and all(r[5] == "backfill" for r in rows)
    assert {r[3] for r in rows if r[0] * 15 < at(20).timestamp()} == {1}
    assert {r[3] for r in rows if r[0] * 15 >= at(30).timestamp()} == {2}
    verdicts = dict(c.execute("SELECT pass_no, partial FROM pass_time WHERE paper_id = ?", (pid,)).fetchall())
    assert verdicts == {1: 0, 2: 1}
    assert focus.recording_from(c) == int(at(100).timestamp())
    _answer(c, pid, "p1.other", at(200))  # edited after the backfill: the stored verdict stands
    c.execute("DELETE FROM pass_answers WHERE question_key = 'p2.a'")
    n = len(slots(c))
    assert not focus.backfill(c, now=at(300))  # runs once
    focus._put_setting(c, focus.BACKFILL_KEY, False)
    focus.backfill(c, now=at(300))  # even forced, nothing doubles
    assert len(slots(c)) == n
    assert (
        dict(c.execute("SELECT pass_no, partial FROM pass_time WHERE paper_id = ?", (pid,)).fetchall())
        == verdicts
    )


def test_live_only_passes_are_never_partial(c):
    pid = primary_paper(c)
    focus.backfill(c, now=at(0))
    beat(c, pid, at(1))
    _answer(c, pid, "p1.problem", at(30))
    done(c, pid, 1, at(40))
    p = speed.papers(c, int(at(60).timestamp()), pid)[0]
    assert not p["passes"][0]["partial"]
    assert c.execute("SELECT COUNT(*) FROM pass_time").fetchone()[0] == 0


# ---- summaries and trends ---------------------------------------------------------------------------------
def test_pass_1_elapsed_starts_after_becoming_primary_and_a_pass_with_no_slots_isnt_recorded(c):
    paper(c, 1)
    path(c)
    node(c, "pa1", 1)
    primary(c, "pa1", 1, decided=at(60).isoformat(timespec="seconds"))
    beat(c, 1, at(0))  # read before it was picked (no pass yet, then reattributed)
    focus.reattribute(c, [1])
    beat(c, 1, at(70))
    done(c, 1, 1, at(100))
    done(c, 1, 2, at(110))  # done with no time on it
    p = speed.papers(c, int(at(200).timestamp()), 1)[0]
    p1, p2 = p["passes"][:2]
    assert p1["active_s"] == 2 * focus.SLOT  # every slot counts for active time …
    assert p1["elapsed_s"] == int((at(100) - at(70)).total_seconds())  # … elapsed starts once primary
    assert not p2["recorded"] and p2["state"] == "done"
    trends = speed.pass_trends([p])
    assert trends[1]["n"] == 0 and trends[0]["n"] == 1


def _finished_paper(c, pid, minutes_per_pass, start, partial_pass=None):
    primary_paper(c, pid)
    t = start
    for n, mins in enumerate(minutes_per_pass, start=1):
        for k in range(mins):
            beat(c, pid, at(t + k))
        t += mins
        done(c, pid, n, at(t))
        t += 1
    if partial_pass:
        c.execute("INSERT INTO pass_time(paper_id, pass_no, partial) VALUES (?,?,1)", (pid, partial_pass))
    return t


def test_trend_rules_values_median_and_first3_latest3(c):
    t = 0
    for pid, base in ((1, 10), (2, 8), (3, 6), (4, 4)):
        t = _finished_paper(c, pid, [base] * 5, t + 5)
    now = int(at(t + 100).timestamp())
    ps = speed.papers(c, now)
    tr = {r["pass"]: r for r in speed.pass_trends(ps)}
    assert tr[1]["n"] == 4 and tr[1]["median"] is None
    assert tr[1]["first3"]["active_s"] == 8 * focus.SLOT and tr[1]["latest3"]["active_s"] == 6 * focus.SLOT
    assert [v["paper_id"] for v in tr[1]["values"]] == [1, 2, 3, 4]  # in the order they finished it
    assert tr["e2e"]["n"] == 4
    three = speed.trend(tr[1]["values"][:3])
    assert three["median"]["active_s"] == 8 * focus.SLOT and three["first3"] is None
    two = speed.trend(tr[1]["values"][:2])
    assert two["median"] is None and two["first3"] is None and two["n"] == 2


def test_partial_and_in_progress_stay_out_and_a_partial_paper_is_out_of_end_to_end(c):
    t = _finished_paper(c, 1, [3, 3, 3, 3, 3], 0, partial_pass=3)
    pid = primary_paper(c, 2)
    beat(c, pid, at(t + 10))  # pass 1 in progress
    ps = speed.papers(c, int(at(t + 20).timestamp()))
    tr = {r["pass"]: r for r in speed.pass_trends(ps)}
    assert tr[3]["n"] == 0 and tr[1]["n"] == 1 and tr["e2e"]["n"] == 0
    p1 = next(p for p in ps if p["paper_id"] == 1)
    assert p1["state"] == "done" and p1["passes"][2]["partial"]


def test_a_remarked_lower_pass_keeps_its_own_elapsed_and_end_to_end_ends_at_the_latest_done(c):
    _finished_paper(c, 1, [2, 2, 2, 2, 2], 0)
    done(c, 1, 2, at(500))  # re-marked much later
    p = speed.papers(c, int(at(600).timestamp()), 1)[0]
    p2 = p["passes"][1]
    assert focus.unix(p2["done_at"]) == int(at(500).timestamp())
    assert p2["elapsed_s"] == int(at(500).timestamp()) - focus.unix(p2["started_at"])
    assert focus.unix(p["done_at"]) == int(at(500).timestamp())


def test_current_lists_papers_in_progress_most_recent_slot_first(c):
    primary_paper(c, 1)
    primary_paper(c, 2)
    for n in (1, 2, 3):
        done(c, 1, n, at(0))
    beat(c, 2, at(1))
    beat(c, 1, at(2))
    cur = speed.current(speed.papers(c, int(at(10).timestamp())))
    assert [(x["paper_id"], x["pass"]) for x in cur] == [(1, 4), (2, 1)]


def test_short_names_come_from_the_paper_itself():
    t = "Self-Supervised Learning from Images with a Joint-Embedding Predictive Architecture"
    a = "We introduce the Image-based Joint-Embedding Predictive Architecture (I-JEPA), a non-generative approach."
    assert speed.short_name(t, a) == "I-JEPA"
    assert speed.short_name("GridPool: Regional Pooling for Detection", None) == "GridPool"
    assert speed.short_name("A Plain Title (see appendix)", None) == "A Plain Title (see appendix)"


# ---- experiment milestones -------------------------------------------------------------------------------
def test_mark_is_set_once_and_coding_never_follows_a_first_run(c):
    eid = experiment(c)
    assert milestones.mark(c, eid, "first_run", int(at(0).timestamp()), "cell")
    assert not milestones.mark(c, eid, "first_run", int(at(1).timestamp()), "run")
    assert not milestones.mark(c, eid, "coding", int(at(2).timestamp()))  # backfilled first run: never coding
    m = milestones.of(c, eid, now=at(10))
    assert m["first_run_kind"] == "cell" and m["status"] == "running" and m["not_recorded"] == ["coding"]


def test_first_run_checks_the_folder_when_coding_wasnt_seen(c, tmp_path):
    eid = experiment(c, tmp_path)
    assert not milestones.first_run(c, tmp_path, eid, "run")  # the untouched scaffold
    assert c.execute("SELECT status FROM experiments WHERE id = ?", (eid,)).fetchone()[0] == "planned"
    (exps.folder(tmp_path, eid) / "requirements.txt").write_text("torch\n")  # a live install: not code
    assert not milestones.first_run(c, tmp_path, eid, "run")
    nb = {
        "cells": [{"cell_type": "code", "source": "print(1)"}],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    (exps.folder(tmp_path, eid) / "a.ipynb").write_text(json.dumps(nb))  # edited outside the app
    assert milestones.first_run(c, tmp_path, eid, "cell")
    m = milestones.of(c, eid)
    assert m["coding_approx"] and m["coding_at"] == m["first_run_at"] and m["status"] == "running"
    assert not m["segments"][0]["counts"] and not m["segments"][2]["counts"]


def test_a_retitled_experiment_keeps_its_scaffold(c, tmp_path):
    eid = experiment(c, tmp_path)
    exps.update(c, eid, {"title": "A new title"})
    assert not milestones.outside_changes(tmp_path, eid)
    (exps.folder(tmp_path, eid) / "main.py").write_text(exps.MAIN_PY + "\nprint('mine')\n")
    assert milestones.outside_changes(tmp_path, eid)


def test_done_reopened_done_keeps_the_latest_and_its_habit_day(c):
    eid = experiment(c, status="running")
    exps.update(c, eid, {"status": "done"})
    first = c.execute("SELECT done_at, done_day FROM experiments WHERE id = ?", (eid,)).fetchone()
    assert first[0] and first[1]
    exps.update(c, eid, {"status": "planned"})
    assert tuple(c.execute("SELECT done_at, done_day FROM experiments WHERE id = ?", (eid,)).fetchone()) == (
        None,
        None,
    )
    exps.update(c, eid, {"status": "done"})
    assert c.execute("SELECT done_at FROM experiments WHERE id = ?", (eid,)).fetchone()[0]


def test_segments_count_only_their_own_slots_and_follow_the_trend_rules(c):
    focus.backfill(c, now=at(-10))
    items = []
    for i in range(4):
        eid = experiment(c, eid=f"exp-00000000001{i}", status="done")
        base = i * 100
        for m in range(base, base + 10):  # before coding
            focus.record(c, "experiment", eid, "experiment", 15, now=at(m))
        milestones.mark(c, eid, "coding", int(at(base + 10).timestamp()))
        for m in range(base + 10, base + 10 + (6 - i)):
            focus.record(c, "experiment", eid, "experiment", 15, now=at(m))
        milestones.mark(c, eid, "first_run", int(at(base + 30).timestamp()), "cell")
        milestones.mark(c, eid, "done", int(at(base + 50).timestamp()))
        items.append(eid)
    m0 = milestones.of(c, items[0], now=at(1000))
    assert m0["segments"][0]["active_s"] == 6 * focus.SLOT and m0["before_coding_s"] == 10 * focus.SLOT
    ex = speed.experiments(c, int(at(1000).timestamp()))
    cr = ex["trend"][0]
    assert (
        cr["n"] == 4
        and cr["first3"]["active_s"] == 5 * focus.SLOT
        and cr["latest3"]["active_s"] == 4 * focus.SLOT
    )
    exps.update(c, items[3], {"status": "dropped"})
    assert speed.experiments(c, int(at(1000).timestamp()))["trend"][0]["n"] == 3  # dropped: out
    c.execute("UPDATE experiments SET deleted_at = ? WHERE id = ?", (NOW, items[2]))
    ex = speed.experiments(c, int(at(1000).timestamp()))
    assert items[2] not in [x["id"] for x in ex["items"]]  # deleted: out everywhere


def test_segments_before_recording_or_open_stay_out_of_the_trend(c):
    eid = experiment(c)
    milestones.mark(c, eid, "first_run", int(at(0).timestamp()), "cell")
    focus.backfill(c, now=at(60))  # recording starts after the first run
    m = milestones.of(c, eid, now=at(120))
    rd = m["segments"][1]
    assert rd["open"] and rd["partial"] and not rd["counts"] and rd["active_s"] is None
    assert rd["elapsed_s"] == 120 * 60


def test_experiment_backfill_takes_the_earliest_run_that_reached_running(c):
    eid = experiment(c)
    c.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, started_at) "
        "VALUES ('nbs-000000000001', ?, 'a.ipynb', 'local', 'local', 'ended', 'h', 600, ?)",
        (eid, NOW),
    )
    for seq, (cell, state, ts) in enumerate(
        (
            ("pp:install", "running", "2026-12-19T09:00:00.000000Z"),  # the notice's install: not code
            ("c1", "queued", "2026-12-19T09:10:00+00:00"),  # never ran
            ("c2", "ok", "2026-12-19T09:30:00.123456+00:00"),
        )
    ):
        c.execute(
            "INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) VALUES (?,?,?,?,?,?,?)",
            ("nbs-000000000001", 0, seq, "b", cell, state, ts),
        )
    c.execute(
        "INSERT INTO impl_runs(id, runner_id, experiment_id, status, log_path, created_at, started_at) "
        "VALUES ('run-1', 'local', ?, 'cancelled', NULL, ?, '2026-12-19T09:20:00Z')",
        (eid, NOW),
    )  # cancelled before running: ignored
    focus.backfill(c, now=at(0))
    m = milestones.of(c, eid)
    assert (
        focus.unix(m["first_run_at"]) == focus.unix("2026-12-19T09:30:00+00:00")
        and m["first_run_kind"] == "cell"
    )
    assert m["coding_at"] is None and m["done_at"] is None and m["status"] == "running"
    before = [tuple(r) for r in c.execute("SELECT * FROM experiments")]
    focus._put_setting(c, focus.BACKFILL_KEY, False)
    focus.backfill(c, now=at(10))
    assert [tuple(r) for r in c.execute("SELECT * FROM experiments")] == before


def test_notebook_ops_report_code_changes_only(tmp_path):
    eid = "exp-000000000001"
    d = exps.folder(tmp_path, eid)
    d.mkdir(parents=True)
    rel = "a.ipynb"
    rel = notebooks.create(tmp_path, eid, rel)
    v = notebooks.view(tmp_path, eid, rel)
    first = v["cells"][0]["id"]

    def ops(*o):
        return notebooks.apply(tmp_path, eid, rel, list(o))["code_changed"]

    assert not ops({"op": "insert", "type": "markdown", "source": "# notes", "id": "md1"})
    assert not ops({"op": "set_source", "id": "md1", "source": "# more notes"})
    assert not ops({"op": "insert", "type": "code", "source": "", "id": "c-empty"})
    assert not ops({"op": "move", "id": "md1", "after": None})
    assert ops({"op": "set_source", "id": first, "source": "x = 1"})
    assert ops({"op": "insert", "type": "code", "source": "y = 2", "id": "c2"})
    assert ops({"op": "set_type", "id": "md1", "type": "code"})
    assert not ops({"op": "delete", "id": "c2"})


# ---- experiments per path ---------------------------------------------------------------------------------
def _xp(c, eid, papers, status="planned", done_day=None):
    experiment(c, eid=eid, papers=papers, status=status)
    if done_day:
        c.execute("UPDATE experiments SET done_at = ?, done_day = ? WHERE id = ?", (NOW, done_day, eid))


def test_per_path_counts_once_per_path_and_once_in_the_total(c):
    path(c, "pa")
    path(c, "pb")
    for pid in (1, 2, 3):
        paper(c, pid)
    node(c, "pa", 1)
    node(c, "pa", 2, order=1)
    node(c, "pb", 1)
    _xp(c, "exp-00000000000a", [1, 2], "done", "2026-12-14")  # papers 1 and 2: both on pa, 1 on pb
    _xp(c, "exp-00000000000b", [3], "running")  # a paper on no path
    _xp(c, "exp-00000000000c", [], "dropped")  # no paper
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    out = experiments_per_path = exps.per_path(c, now)
    rows = {r["path_id"]: r for r in out["rows"]}
    assert rows["pa"]["done"] == rows["pb"]["done"] == 1 and out["total_done"] == 1
    assert rows[None]["running"] == 1 and rows[None]["papers_with"] is None
    assert rows["pa"]["papers_with"] == 2 and rows["pa"]["total_papers"] == 2
    one = exps.per_path(c, now, path_id="pa")
    assert (
        one["counts"]["done"] == rows["pa"]["done"] and sum(one["weeks"][i]["done"] for i in range(12)) == 1
    )
    listed = {p["paper_id"]: [x["id"] for x in p["experiments"]] for p in one["papers"]}
    assert listed == {1: ["exp-00000000000a"], 2: ["exp-00000000000a"]}
    assert experiments_per_path["total_running"] == 1


def test_per_path_states_dropped_reopened_deleted_and_finished_flags(c):
    path(c, "pa")
    for pid in (1, 2, 3):
        paper(c, pid)
        node(c, "pa", pid, order=pid)
    c.execute("INSERT INTO reading_progress(paper_id, finished_at) VALUES (1, ?), (2, ?)", (NOW, NOW))
    _xp(c, "exp-00000000000a", [2], "dropped")
    _xp(c, "exp-00000000000b", [3], "planned")
    _xp(c, "exp-00000000000d", [3], "done", "2026-12-15")
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    one = exps.per_path(c, now, path_id="pa")
    assert one["counts"] == {"done": 1, "running": 0, "planned": 1, "dropped": 1}
    assert one["papers_with"] == 2  # a dropped one still counts here
    flags = {p["paper_id"]: p["finished"] and not p["experiments"] for p in one["papers"]}
    assert flags == {1: True, 2: False, 3: False}
    exps.update(c, "exp-00000000000d", {"status": "planned"})  # reopened: out of done and its week
    one = exps.per_path(c, now, path_id="pa")
    assert one["counts"]["done"] == 0 and sum(w["done"] for w in one["weeks"]) == 0
    c.execute("UPDATE experiments SET deleted_at = ? WHERE id = 'exp-00000000000a'", (NOW,))
    one = exps.per_path(c, now, path_id="pa")
    assert one["counts"]["dropped"] == 0 and one["papers_with"] == 1


def test_per_path_weeks_use_the_stored_habit_day_and_write_nothing(c):
    path(c, "pa")
    paper(c, 1)
    node(c, "pa", 1)
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)  # a Wednesday; its week starts Monday 21 Dec
    for i, day in enumerate(
        ("2026-12-20", "2026-12-21", "2026-09-28", "2026-12-07")
    ):  # Sun, Mon, 12+ weeks ago
        _xp(c, f"exp-0000000000{i}{i}", [1], "done", day)
    changes = c.total_changes
    out = exps.per_path(c, now, path_id="pa")
    assert c.total_changes == changes  # per_path never rolls the habit day over
    weeks = [w["done"] for w in out["weeks"]]
    assert weeks[-1] == 1 and weeks[-2] == 1 and sum(weeks) == 3 and out["counts"]["done"] == 4
    assert out["compare"] == {"this_week": 1, "last4": 3, "prev4": 0}
    assert streak.week_of(datetime(2026, 12, 20).date()).isoformat() == "2026-12-14"


def test_per_path_leaves_archived_paths_out_of_the_rows_but_not_in_no_path(c):
    path(c, "pa", archived=NOW)
    paper(c, 1)
    node(c, "pa", 1)
    _xp(c, "exp-00000000000a", [1], "running")
    out = exps.per_path(c, datetime(2026, 12, 19, tzinfo=UTC))
    assert out["rows"] == [] and out["total_running"] == 1
    assert exps.per_path(c, datetime(2026, 12, 19, tzinfo=UTC), path_id="pa")["counts"]["running"] == 1


def test_per_path_runs_a_fixed_number_of_queries(c):
    def count_queries(n_paths):
        conn = build_reference_db()
        for i in range(n_paths):
            path(conn, f"p{i}")
            paper(conn, i + 1)
            node(conn, f"p{i}", i + 1)
            _xp(conn, f"exp-{i:012x}", [i + 1], "done", "2026-12-15")
        seen = []
        conn.set_trace_callback(seen.append)
        exps.per_path(conn, datetime(2026, 12, 19, tzinfo=UTC))
        conn.close()
        return len(seen)

    assert count_queries(2) == count_queries(12)
