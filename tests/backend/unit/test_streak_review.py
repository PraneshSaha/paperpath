"""M4 units: the adaptive goal, lazy rollover, freezes, point caps, FSRS and mastery (docs/phases/M4.md §4)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.review import fsrs
from paperpath.services import mastery, prefs, streak

TZ = timezone(timedelta(hours=2))


@pytest.fixture()
def c(tmp_path):
    conn = open_connection(tmp_path / "t.db")
    migrate(conn, tmp_path / "t.db")
    yield conn
    conn.close()


def at(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 3, 1, hour, tzinfo=TZ) + timedelta(days=day)


def h(points, goal=20, met=None, frozen=0):
    return {
        "day": "x",
        "points": points,
        "goal": goal,
        "is_met": int(points >= goal) if met is None else met,
        "is_freeze_used": frozen,
    }


# ---- goal formula ---------------------------------------------------------------------------------
def test_onboarding_goal_is_the_floor_until_five_active_days():
    g, why = streak.compute_goal([h(30), h(40), h(0), h(50)], 15, 60)
    assert g == 15 and why["rule"] == "onboarding" and why["active_days"] == 3


def test_goal_grows_five_percent_over_the_median_of_active_days():
    hist = [h(p, goal=24) for p in (20, 22, 26, 30, 28, 0, 24)]  # median of active = 25
    g, why = streak.compute_goal(hist, 15, 60)
    assert why["median"] == 25 and g == round(25 * 1.05) == 26 and why["rule"] == "grow"
    # the numbers the "why" panel shows: the unrounded growth and the step cap it stayed under
    assert why["grown"] == 26.2 and why["cap"] == round(24 * 1.15, 1) and why["prev_goal"] == 24
    assert why["goal"] == g


def test_step_cap_and_ceiling_and_floor():
    # median 100 but last goal 20: capped at 20 × 1.15 = 23
    g, _ = streak.compute_goal([h(100, goal=20)] * 6, 15, 60)
    assert g == 23
    g, _ = streak.compute_goal([h(100, goal=58)] * 6, 15, 60)
    assert g == 60  # the ceiling
    g, _ = streak.compute_goal([h(5, goal=15, met=1)] * 6, 15, 60)
    assert g == 15  # never below the floor


def test_plateau_holds_the_goal_near_the_ceiling():
    hist = [h(70, goal=56)] * 14
    g, why = streak.compute_goal(hist, 15, 60)
    assert why["rule"] == "plateau" and g == 56 and why["met_of_14"] == 14


def test_missed_day_eases_off_but_a_frozen_one_does_not():
    hist = [h(30, goal=30)] * 6 + [h(3, goal=30)]
    g, why = streak.compute_goal(hist, 15, 60)
    assert why["rule"] == "ease_off" and g == 27
    hist[-1] = h(3, goal=30, frozen=1)
    _, why2 = streak.compute_goal(hist, 15, 60)
    assert why2["rule"] != "ease_off"


# ---- rollover, points, freezes ------------------------------------------------------------------
def test_rollover_hour_puts_late_night_on_the_previous_day(c):
    assert streak.day_of(at(0, 3), 4) == at(-1).date()
    assert streak.day_of(at(0, 5), 4) == at(0).date()


def test_events_are_idempotent_and_capped(c):
    assert streak.record(c, "quiz", 12, "quiz:n1:first_completion", now=at(0)) == 12
    assert streak.record(c, "quiz", 12, "quiz:n1:first_completion", now=at(0)) == 0  # a retake earns nothing
    got = sum(streak.record(c, "review", 0.5, f"review:card{i}:d", now=at(0)) for i in range(40))
    assert got == 15  # review cap
    got = sum(streak.record(c, "note", 1, f"note:{i}", now=at(0)) for i in range(9))
    assert got == 5
    s = streak.summary(c, now=at(0))
    assert s["points"] == 32 and s["goal"] == 15 and s["met"]
    legend = {x["kind"]: x for x in s["legend"]}
    assert legend["review"]["points"] == 15 and legend["quiz"]["points"] == 12


def test_reading_heartbeats_earn_a_point_a_minute(c):
    t = at(0)
    for i in range(8):  # 2 minutes of 15-s beats
        streak.record_reading(c, 1, 15, now=t + timedelta(seconds=15 * i))
    streak.record_reading(c, 1, 15, now=t + timedelta(seconds=15 * 7, milliseconds=300))  # same slot: ignored
    assert streak.summary(c, now=t)["points"] == 2.0


def test_lazy_rollover_walks_missed_days_and_freezes(c):
    for d in range(7):  # seven met days earn a freeze
        streak.record(c, "seed", 20, f"s{d}", now=at(d))
    s = streak.summary(c, now=at(7))
    assert s["streak"]["current"] == 7 and s["streak"]["freezes"] == 1
    # nothing on day 7, the app reopens on day 9: day 7 frozen, day 8 missed
    s = streak.summary(c, now=at(9))
    rows = dict(c.execute("SELECT day, is_freeze_used FROM daily_stats").fetchall())
    assert rows[at(7).date().isoformat()] == 1 and rows[at(8).date().isoformat()] == 0
    assert s["streak"]["current"] == 0 and s["streak"]["longest"] == 7 and s["streak"]["freezes"] == 0
    # day 9's goal eases off from day 8's (missed, not frozen)
    assert s["why"]["rule"] == "ease_off"


def test_goal_is_frozen_at_day_start_and_rows_keep_their_offset(c):
    streak.summary(c, now=at(0))
    with c:
        prefs.put_pref(c, "daily_goal_floor", 25)
    assert streak.summary(c, now=at(0))["goal"] == 15  # today's goal doesn't move
    assert streak.summary(c, now=at(1))["goal"] == 25
    off = {r[0] for r in c.execute("SELECT utc_offset_min FROM daily_stats")}
    assert off == {120}


def test_heatmap_has_26_weeks_ending_today(c):
    streak.record(c, "seed", 40, "s", now=at(0))
    hm = streak.heatmap(c, now=at(0))
    assert len(hm["days"]) == 182 and hm["days"][-1]["day"] == at(0).date().isoformat()
    assert hm["days"][-1]["level"] == 4 and hm["active_days"] == 1


def test_seed_history_runs_through_the_real_rollover(c):
    streak.seed_history(c, 60, now=at(60))
    s = streak.summary(c, now=at(60))
    assert s["why"]["rule"] in ("grow", "plateau", "ease_off") and s["streak"]["longest"] >= 7
    assert any(d["level"] == "f" for d in streak.heatmap(c, now=at(60))["days"])


# ---- FSRS and mastery ---------------------------------------------------------------------------
def test_fsrs_ratings_order_the_next_due_and_preview_matches_the_rating(c):
    t0 = at(0)
    assert fsrs.create(c, source_kind="quiz", source_id="q-again", front="F", back="B", now=t0)
    assert (
        fsrs.create(c, source_kind="quiz", source_id="q-again", front="F", back="B", now=t0) is None
    )  # dedup
    ids = {
        r: fsrs.create(c, source_kind="quiz", source_id=f"q-{r}", front="F", back="B", now=t0)
        for r in fsrs.RATINGS[1:]
    }
    ids["again"] = c.execute("SELECT id FROM review_cards WHERE source_id = 'q-again'").fetchone()[0]
    assert fsrs.count_due(c, now=t0) == 4  # new cards are due at once
    due = {}
    for r in fsrs.RATINGS:
        shown = fsrs.preview(fsrs.get(c, ids[r]), now=t0)
        out = fsrs.rate(c, ids[r], r, grade=0.5, now=t0)
        assert out["interval"] == shown[r]  # the button promised what rating it does
        due[r] = datetime.fromisoformat(out["due_at"])
        assert fsrs.get(c, ids[r])["due_at"] == out["due_at"]
    assert due["again"] < due["hard"] < due["good"] < due["easy"] and due["again"] > t0
    # the queue holds exactly the cards whose time has come, just before and at each due time
    for d in due.values():
        for t in (d - timedelta(seconds=1), d):
            assert fsrs.count_due(c, now=t) == sum(x <= t for x in due.values())
    assert [r[0] for r in c.execute("SELECT rating FROM review_logs ORDER BY rowid")] == list(fsrs.RATINGS)


def test_fsrs_schedule_is_deterministic(c):
    a = fsrs.create(c, source_kind="quiz", source_id="a", front="F", back="B", now=at(0))
    b = fsrs.create(c, source_kind="quiz", source_id="b", front="F", back="B", now=at(0))
    for rating, day in (("good", 0), ("good", 3), ("hard", 9), ("good", 30), ("easy", 90)):
        ra = fsrs.rate(c, a, rating, now=at(day))
        rb = fsrs.rate(c, b, rating, now=at(day))
        assert ra["due_at"] == rb["due_at"]  # no fuzzing: same answers, same schedule


@pytest.mark.parametrize(
    ("score", "rating"),
    [(0, "again"), (0.2999, "again"), (0.3, "hard"), (0.5999, "hard"), (0.6, "good"), (0.8499, "good"),
     (0.85, "easy"), (1, "easy")],
)  # fmt: skip
def test_grade_suggests_a_rating(score, rating):
    assert fsrs.suggest(score) == rating


def test_mastery_is_an_ewma(c):
    c.execute("INSERT INTO concepts(id, name) VALUES (1, 'RoI pooling')")
    assert mastery.observe(c, 1, 1.0, "quiz", "t") == 1.0
    assert mastery.observe(c, 1, 0.0, "quiz", "t") == pytest.approx(0.7)
    m = mastery.get(c, 1)
    assert m["n_obs"] == 2 and m["level"] == "mastered"
    assert mastery.level(0.39) == "weak" and mastery.level(None) == "unseen"
    assert c.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0] == 2


# ---- quiz: conceptual questions only -------------------------------------------------------------
def test_reference_list_is_cut_before_the_quiz_writer_sees_it():
    from paperpath.services.quiz import strip_references

    pages = [
        {"page": 1, "text": "References to prior work are discussed later. GridPool pools regions."},
        {
            "page": 2,
            "text": "We conclude that sharing features helps. References [1] R. Girshick. Fast R-CNN.",
        },
        {"page": 3, "text": "[9] K. He. Mask R-CNN. 2017."},
    ]
    out = strip_references(pages)
    assert [p["page"] for p in out] == [1, 2]
    assert out[0]["text"] == pages[0]["text"]  # an early "References" word isn't a heading
    assert out[1]["text"] == "We conclude that sharing features helps."
    # author-year lists and papers without one
    ay = [{"page": 1, "text": "Intro."}, {"page": 2, "text": "End. Bibliography Smith, J. (2019) A paper."}]
    assert strip_references(ay)[-1]["text"] == "End."
    assert strip_references([{"page": 1, "text": "No list here."}]) == [{"page": 1, "text": "No list here."}]


def test_recall_questions_are_recognised():
    from paperpath.services.quiz import is_recall

    for p in [
        "According to the excerpt, what does reference [4] contribute?",
        "Which statement matches what the paper says on page 3?",
        "What does Table 2 report for VOC?",
        "What is shown in Figure 3?",
        "Who proposed the RoI pooling layer?",
    ]:
        assert is_recall(p), p
    for p in [
        "Why does pooling every region from one shared feature map make detection faster?",
        "What would go wrong if the grid size depended on the region's size?",
        "How does GridPool's trade-off differ from running the network once per region?",
    ]:
        assert not is_recall(p), p
