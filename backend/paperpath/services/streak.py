"""Focus points, the adaptive daily goal and the streak (PLAN §9, docs/phases/M4.md).

- Every point comes from an `activity_events` row with an idempotency key, so a retake, a re-review or a
  repeated heartbeat never counts twice.
- Days roll over at a configurable local hour (default 04:00). Rollover is **lazy**: the first call after
  it walks every elapsed day, closes it (met / frozen / missed) and opens the next with its goal. The goal
  and its explanation are frozen when the day opens; each day row keeps the UTC offset it was opened in.
- All functions take a connection inside a write transaction (or a read one for the views) and an
  optional `now`, so tests can drive the clock.
"""

from __future__ import annotations

import json
import os
import sqlite3
import statistics
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from paperpath.services import prefs

ONBOARDING_DAYS = 5  # fewer active days than this: the goal is the floor
GROWTH = 1.05
STEP_CAP = 1.15
EASE_OFF = 0.90
PLATEAU_MET = 10  # met on at least this many of the last 14 days …
PLATEAU_NEAR = 0.9  # … and the goal is within 10% of the ceiling: hold
FREEZE_EVERY = 7
FREEZE_MAX = 2

POINTS = {"read_minute": 1.0, "review": 0.5, "path_finalised": 2.0, "note": 1.0, "open_problems": 15.0}
DAILY_CAPS = {"review": 15.0, "note": 5.0}
KIND_LABEL = {
    "read": "Reading",
    "quiz": "Quiz",
    "review": "Reviews",
    "note": "Notes",
    "path": "Paths",
    "impl": "Implementation",
    "open_problems": "Open problems",
    "research": "Research",
}
RESEARCH_NOTE = " Research checklist points count toward today but don't raise the goal."
IMPL_POINTS = {1: 4.0, 2: 6.0, 3: 10.0}  # a level's tests all passing, once; half when assisted


def local_now(now: datetime | None = None) -> datetime:
    """Aware local time. Dev mode may pin it with PAPERPATH_NOW (ISO 8601) for scenario runs."""
    if now is not None:
        return now if now.tzinfo else now.astimezone()
    pinned = os.environ.get("PAPERPATH_NOW") if os.environ.get("PAPERPATH_DEV") == "1" else None
    if pinned:
        dt = datetime.fromisoformat(pinned)
        return dt if dt.tzinfo else dt.astimezone()
    return datetime.now(UTC).astimezone()


def _offset_min(dt: datetime) -> int:
    off = dt.utcoffset()
    return int(off.total_seconds() // 60) if off else 0


def rollover_hour(c: sqlite3.Connection) -> int:
    h = prefs.get_pref(c, "day_rollover_hour")
    return int(h) if isinstance(h, int | float) and 0 <= int(h) <= 12 else 4


def day_of(dt: datetime, hour: int) -> date:
    """The habit day a local time belongs to: before the rollover hour it is still yesterday."""
    return (dt - timedelta(hours=hour)).date()


def week_of(day: date) -> date:
    """The Monday of the habit day's week (weeks start on Monday)."""
    return day - timedelta(days=day.weekday())


def _bounds(c: sqlite3.Connection) -> tuple[int, int]:
    floor = int(prefs.get_pref(c, "daily_goal_floor") or 15)
    ceiling = int(prefs.get_pref(c, "daily_goal_ceiling") or 60)
    return floor, max(floor, ceiling)


# ---- the goal ---------------------------------------------------------------------------------------
def compute_goal(history: list[dict[str, Any]], floor: int, ceiling: int) -> tuple[int, dict[str, Any]]:
    """Goal for a new day from the closed days before it (oldest first) and the reasons, as numbers.

    history rows: {day, points, goal, is_met, is_freeze_used}.
    """
    prev = history[-1] if history else None
    prev_goal = float(prev["goal"]) if prev and prev["goal"] else float(floor)
    active = [h for h in history if (h["points"] or 0) > 0][-14:]
    why: dict[str, Any] = {"floor": floor, "ceiling": ceiling, "prev_goal": round(prev_goal, 1)}
    if prev and not prev["is_met"] and not prev["is_freeze_used"] and len(active) >= ONBOARDING_DAYS:
        goal = max(floor, round(prev_goal * EASE_OFF))
        why.update(rule="ease_off", goal=goal)
        return goal, why
    if len(active) < ONBOARDING_DAYS:
        why.update(rule="onboarding", active_days=len(active), goal=floor)
        return floor, why
    base = statistics.median(float(h["points"]) for h in active)
    grown = round(base * GROWTH)
    cap = min(prev_goal * STEP_CAP, ceiling)
    goal = int(max(floor, min(grown, cap)))
    why.update(rule="grow", median=round(base, 1), grown=round(base * GROWTH, 1), cap=round(cap, 1))
    last14 = history[-14:]
    met14 = sum(1 for h in last14 if h["is_met"])
    if met14 >= PLATEAU_MET and prev_goal >= ceiling * PLATEAU_NEAR and goal > prev_goal:
        goal = round(prev_goal)
        why.update(rule="plateau", met_of_14=met14)
    why["goal"] = goal
    return goal, why


def why_text(why: dict[str, Any]) -> str:
    """The "Why is today's goal N?" sentence, with the numbers that were used."""
    g, f, cl = why.get("goal"), why.get("floor"), why.get("ceiling")
    rule = why.get("rule")
    if rule == "onboarding":
        return (
            f"You have {why.get('active_days', 0)} active days so far. Until there are {ONBOARDING_DAYS}, "
            f"the goal is your floor: {g} points." + RESEARCH_NOTE
        )
    if rule == "ease_off":
        return (
            f"Yesterday's goal of {why['prev_goal']:g} was missed, so today's eases off to 90% of it: "
            f"{why['prev_goal']:g} × 0.9 → {g} (never below the floor of {f})." + RESEARCH_NOTE
        )
    s = (
        f"The median of your last 14 active days is {why['median']:g} points. "
        f"{why['median']:g} × 1.05 = {why['grown']:g}, rounded to {round(why['grown'])}. "
        f"The cap is the lower of last goal × 1.15 ({why['prev_goal'] * STEP_CAP:.1f}) and your ceiling "
        f"({cl}), and the floor is {f}"
    )
    if rule == "plateau":
        s += (
            f". You met the goal on {why['met_of_14']} of the last 14 days and it is near the ceiling, "
            f"so it holds at {g} instead of growing"
        )
    return s + f". Goal: {g}. After a missed day the goal drops to 90% of the previous one." + RESEARCH_NOTE


# ---- days and rollover ------------------------------------------------------------------------------
def _state(c: sqlite3.Connection) -> dict[str, Any]:
    r = c.execute(
        "SELECT current, longest, freezes, met_days_since_freeze, last_rollover_day FROM streak_state WHERE id = 1"
    ).fetchone()
    if r is None:
        return {
            "current": 0,
            "longest": 0,
            "freezes": 0,
            "met_days_since_freeze": 0,
            "last_rollover_day": None,
        }
    return dict(
        zip(("current", "longest", "freezes", "met_days_since_freeze", "last_rollover_day"), r, strict=True)
    )


def _save_state(c: sqlite3.Connection, s: dict[str, Any]) -> None:
    c.execute(
        "INSERT INTO streak_state(id, current, longest, freezes, met_days_since_freeze, last_rollover_day) "
        "VALUES (1,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET current = excluded.current, longest = excluded.longest, "
        "freezes = excluded.freezes, met_days_since_freeze = excluded.met_days_since_freeze, "
        "last_rollover_day = excluded.last_rollover_day",
        (s["current"], s["longest"], s["freezes"], s["met_days_since_freeze"], s["last_rollover_day"]),
    )


def _history(c: sqlite3.Connection, before: str, n: int = 60) -> list[dict[str, Any]]:
    # research checklist points count toward the day but not toward the goal (docs/phases/M10b.md b.2):
    # the history the goal grows from, and "active days", leave them out
    rows = c.execute(
        "SELECT day, points - COALESCE((SELECT SUM(e.points) FROM activity_events e "
        "WHERE e.day = daily_stats.day AND e.kind = 'research'), 0), goal, is_met, is_freeze_used "
        "FROM daily_stats WHERE day < ? ORDER BY day DESC LIMIT ?",
        (before, n),
    ).fetchall()
    return [
        dict(zip(("day", "points", "goal", "is_met", "is_freeze_used"), r, strict=True))
        for r in reversed(rows)
    ]


def _open_day(c: sqlite3.Connection, d: date, offset_min: int) -> None:
    if c.execute("SELECT 1 FROM daily_stats WHERE day = ?", (d.isoformat(),)).fetchone():
        return
    floor, ceiling = _bounds(c)
    goal, why = compute_goal(_history(c, d.isoformat()), floor, ceiling)
    c.execute(
        "INSERT INTO daily_stats(day, utc_offset_min, points, goal, is_met, is_freeze_used, why_json) "
        "VALUES (?,?,?,?,0,0,?)",
        (d.isoformat(), offset_min, 0.0, goal, json.dumps(why)),
    )


def _close_day(c: sqlite3.Connection, d: date, s: dict[str, Any]) -> None:
    r = c.execute("SELECT points, goal FROM daily_stats WHERE day = ?", (d.isoformat(),)).fetchone()
    points, goal = (r[0] or 0.0, r[1] or 0.0) if r else (0.0, 0.0)
    met = points >= goal > 0
    frozen = False
    if met:
        s["current"] += 1
        s["longest"] = max(s["longest"], s["current"])
        s["met_days_since_freeze"] += 1
        if s["met_days_since_freeze"] >= FREEZE_EVERY:
            s["met_days_since_freeze"] = 0
            s["freezes"] = min(FREEZE_MAX, s["freezes"] + 1)
    elif s["freezes"] > 0 and s["current"] > 0:
        s["freezes"] -= 1
        frozen = True  # the streak holds, and tomorrow's goal doesn't ease off
    else:
        s["current"] = 0
    c.execute(
        "UPDATE daily_stats SET is_met = ?, is_freeze_used = ? WHERE day = ?",
        (int(met), int(frozen), d.isoformat()),
    )


def ensure_rollover(c: sqlite3.Connection, now: datetime | None = None) -> date:
    """Close every day that ended since the last call and open today. Returns today's habit day."""
    lnow = local_now(now)
    today = day_of(lnow, rollover_hour(c))
    s = _state(c)
    last = date.fromisoformat(s["last_rollover_day"]) if s["last_rollover_day"] else None
    if last is not None and last > today:
        return today  # the clock went back (travel, or a pinned dev clock): keep the open day
    if last is not None and last < today:
        d = last
        while d < today:
            _open_day(c, d, _offset_min(lnow))  # a day the app never saw still gets its row
            _close_day(c, d, s)
            d += timedelta(days=1)
    _open_day(c, today, _offset_min(lnow))
    if s["last_rollover_day"] != today.isoformat():
        s["last_rollover_day"] = today.isoformat()
        _save_state(c, s)
    return today


# ---- events ---------------------------------------------------------------------------------------
def record(
    c: sqlite3.Connection,
    kind: str,
    points: float,
    key: str,
    *,
    paper_id: int | None = None,
    path_id: str | None = None,
    meta: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> float:
    """Add an event; returns the points it actually earned (0 for a repeat or once a daily cap is hit)."""
    lnow = local_now(now)
    today = ensure_rollover(c, lnow)
    if c.execute("SELECT 1 FROM activity_events WHERE idempotency_key = ?", (key,)).fetchone():
        return 0.0
    cap = DAILY_CAPS.get(kind)
    if cap is not None:
        (so_far,) = c.execute(
            "SELECT COALESCE(SUM(points), 0) FROM activity_events WHERE day = ? AND kind = ?",
            (today.isoformat(), kind),
        ).fetchone()
        points = max(0.0, min(points, cap - so_far))
    c.execute(
        "INSERT INTO activity_events(id, ts, day, utc_offset_min, kind, points, idempotency_key, paper_id, path_id, meta_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            f"ev-{uuid.uuid4().hex[:12]}",
            lnow.astimezone(UTC).isoformat(timespec="seconds"),
            today.isoformat(),
            _offset_min(lnow),
            kind,
            points,
            key,
            paper_id,
            path_id,
            json.dumps(meta) if meta else None,
        ),
    )
    c.execute(
        "UPDATE daily_stats SET points = (SELECT COALESCE(SUM(points), 0) FROM activity_events WHERE day = ?) WHERE day = ?",
        (today.isoformat(), today.isoformat()),
    )
    return points


def record_reading(c: sqlite3.Connection, paper_id: int, active_s: int, now: datetime | None = None) -> float:
    """A reader heartbeat: 1 point per active minute, keyed per paper per 15-second slot."""
    if active_s <= 0:
        return 0.0
    lnow = local_now(now)
    slot = int(lnow.timestamp()) // 15
    return record(
        c,
        "read",
        round(min(active_s, 20) / 60 * POINTS["read_minute"], 3),
        f"read:{paper_id}:{slot}",
        paper_id=paper_id,
        now=lnow,
    )


def words(text: str | None) -> int:
    return len((text or "").split())


# ---- views --------------------------------------------------------------------------------------
def _level(points: float, goal: float) -> int:
    if points <= 0:
        return 0
    r = points / goal if goal else 1.0
    return 1 if r < 0.5 else 2 if r < 1 else 3 if r < 1.5 else 4


def summary(c: sqlite3.Connection, now: datetime | None = None) -> dict[str, Any]:
    """Today's ring, legend, goal explanation and the streak card."""
    today = ensure_rollover(c, now)
    r = c.execute(
        "SELECT points, goal, why_json FROM daily_stats WHERE day = ?", (today.isoformat(),)
    ).fetchone()
    points, goal = float(r[0] or 0), float(r[1] or 0)
    why = json.loads(r[2]) if r[2] else {"goal": goal}
    by_kind = {
        k: {"points": round(p, 2), "count": n}
        for k, p, n in c.execute(
            "SELECT kind, SUM(points), COUNT(*) FROM activity_events WHERE day = ? GROUP BY kind",
            (today.isoformat(),),
        )
    }
    minutes = (by_kind.get("read", {}).get("points", 0.0)) / POINTS["read_minute"]
    s = _state(c)
    s_cur = s["current"] + (1 if points >= goal > 0 else 0)  # today counts once it is met
    return {
        "day": today.isoformat(),
        "points": round(points, 1),
        "goal": int(goal),
        "met": points >= goal > 0,
        "to_go": max(0, round(goal - points, 1)),
        "legend": [
            {
                "kind": "read",
                "label": f"Reading · {round(minutes)} min",
                "points": round(by_kind.get("read", {}).get("points", 0), 1),
            },
            {
                "kind": "review",
                "label": f"Reviews · {by_kind.get('review', {}).get('count', 0)} cards",
                "points": round(by_kind.get("review", {}).get("points", 0), 1),
            },
            {
                "kind": "quiz",
                "label": "Quiz",
                "points": round(by_kind["quiz"]["points"], 1) if "quiz" in by_kind else None,
            },
            {
                "kind": "note",
                "label": "Notes written",
                "points": round(by_kind.get("note", {}).get("points", 0), 1),
            },
            {
                "kind": "impl",
                "label": f"Implementation · {by_kind['impl']['count']} level{'s' if by_kind['impl']['count'] != 1 else ''}"
                if "impl" in by_kind
                else "Implementation",
                "points": round(by_kind["impl"]["points"], 1) if "impl" in by_kind else None,
            },
            {
                "kind": "open_problems",
                "label": "Open problems",
                "points": round(by_kind["open_problems"]["points"], 1)
                if "open_problems" in by_kind
                else None,
            },
            {
                "kind": "research",
                "label": f"Research · {by_kind['research']['count']} of 5"
                if "research" in by_kind
                else "Research",
                "points": round(by_kind["research"]["points"], 1) if "research" in by_kind else None,
            },
            {
                "kind": "path",
                "label": "Path finalised",
                "points": round(by_kind["path"]["points"], 1) if "path" in by_kind else None,
            },
        ],
        "why": why,
        "why_text": why_text(why),
        "streak": {
            "current": s_cur,
            "longest": max(s["longest"], s_cur),
            "freezes": s["freezes"],
            "freeze_max": FREEZE_MAX,
            "next_freeze_in": None
            if s["freezes"] >= FREEZE_MAX
            else FREEZE_EVERY - s["met_days_since_freeze"],
        },
    }


def heatmap(c: sqlite3.Connection, weeks: int = 26, now: datetime | None = None) -> dict[str, Any]:
    """Day cells for the last `weeks` weeks (oldest first, ending today), plus the goal trend."""
    today = ensure_rollover(c, now)
    start = today - timedelta(days=weeks * 7 - 1)
    rows = {
        d: (p or 0.0, g or 0.0, f)
        for d, p, g, f in c.execute(
            "SELECT day, points, goal, is_freeze_used FROM daily_stats WHERE day >= ? AND day <= ?",
            (start.isoformat(), today.isoformat()),
        )
    }
    days: list[dict[str, Any]] = []
    d = start
    while d <= today:
        p, g, f = rows.get(d.isoformat(), (0.0, 0.0, 0))
        days.append(
            {"day": d.isoformat(), "points": round(p, 1), "goal": g, "level": "f" if f else _level(p, g)}
        )
        d += timedelta(days=1)
    active = [float(x["points"]) for x in days if float(x["points"]) > 0]
    trend = [
        {"day": dd, "goal": g}
        for dd, g in c.execute(
            "SELECT day, goal FROM daily_stats WHERE day >= ? ORDER BY day",
            ((today - timedelta(days=89)).isoformat(),),
        )
    ]
    return {
        "days": days,
        "avg_points": round(sum(active) / len(active), 1) if active else 0.0,
        "active_days": len(active),
        "goal_trend": trend,
    }


def seed_history(c: sqlite3.Connection, days: int, now: datetime | None = None, seed: int = 7) -> int:
    """Dev only: write `days` of plausible past activity so Today has a heatmap, a goal and a streak.

    Events are synthetic `seed` events (one per day) and days are replayed through the real rollover,
    so the goal, streak and freezes come out of the same code as live use.
    """
    import random

    rnd = random.Random(seed)
    lnow = local_now(now)
    hour = rollover_hour(c)
    today = day_of(lnow, hour)
    first = today - timedelta(days=days)
    c.execute("DELETE FROM activity_events WHERE kind = 'seed'")
    c.execute("DELETE FROM daily_stats WHERE day >= ?", (first.isoformat(),))
    c.execute("DELETE FROM streak_state")
    for i in range(days):
        d = first + timedelta(days=i)
        at = datetime.combine(d, datetime.min.time(), lnow.tzinfo) + timedelta(hours=hour + 14)
        ensure_rollover(c, at)
        (goal,) = c.execute("SELECT goal FROM daily_stats WHERE day = ?", (d.isoformat(),)).fetchone()
        miss = i == days - 9 or rnd.random() < 0.08  # one known miss nine days ago, so a freeze shows
        pts = 0.0 if miss else round(goal * rnd.uniform(1.0, 1.4), 1)
        if pts:
            record(c, "seed", pts, f"seed:{d.isoformat()}", now=at)
    ensure_rollover(c, lnow)
    return days
