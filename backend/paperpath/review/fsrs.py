"""Spaced review on FSRS (PLAN §7.2): cards, the due queue, ratings and their next intervals.

Uses the `fsrs` package with fuzzing off, so the same answers always give the same schedule.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fsrs import Card, Rating, Scheduler

from paperpath.services import mastery, streak

SCHED = Scheduler(enable_fuzzing=False)
RATINGS = ("again", "hard", "good", "easy")
_R = {"again": Rating.Again, "hard": Rating.Hard, "good": Rating.Good, "easy": Rating.Easy}
COLS = (
    "id",
    "source_kind",
    "source_id",
    "concept_id",
    "front",
    "back",
    "fsrs_json",
    "due_at",
    "is_suspended",
    "created_at",
    "paper_id",
    "page",
    "annotation_id",
)


def _now(now: datetime | None) -> datetime:
    return (now or streak.local_now()).astimezone(UTC)


def suggest(score: float) -> str:
    """The rating a grade suggests; the learner can pick another."""
    return "easy" if score >= 0.85 else "good" if score >= 0.6 else "hard" if score >= 0.3 else "again"


def human(delta: timedelta) -> str:
    s = delta.total_seconds()
    if s < 3600:
        return f"{max(1, round(s / 60))} min"
    if s < 86400:
        return f"{round(s / 3600)} h"
    d = s / 86400
    return f"{round(d)} d" if d < 60 else f"{round(d / 30)} mo"


def create(
    c: sqlite3.Connection,
    *,
    source_kind: str,
    source_id: str,
    front: str,
    back: str,
    concept_id: int | None = None,
    paper_id: int | None = None,
    page: int | None = None,
    annotation_id: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """Add a card; a second card from the same source is ignored. Returns the new id or None."""
    t = _now(now)
    cid = f"card-{uuid.uuid4().hex[:12]}"
    card = Card(due=t)
    cur = c.execute(
        "INSERT OR IGNORE INTO review_cards(id, source_kind, source_id, concept_id, front, back, fsrs_json, due_at, "
        "is_suspended, created_at, paper_id, page, annotation_id) VALUES (?,?,?,?,?,?,?,?,0,?,?,?,?)",
        (
            cid,
            source_kind,
            source_id,
            concept_id,
            front,
            back,
            json.dumps(card.to_dict()),
            t.isoformat(timespec="seconds"),
            t.isoformat(timespec="seconds"),
            paper_id,
            page,
            annotation_id,
        ),
    )
    return cid if cur.rowcount else None


def get(c: sqlite3.Connection, card_id: str) -> dict[str, Any] | None:
    r = c.execute(f"SELECT {', '.join(COLS)} FROM review_cards WHERE id = ?", (card_id,)).fetchone()
    return dict(zip(COLS, r, strict=True)) if r else None


def due(c: sqlite3.Connection, now: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
    t = _now(now).isoformat(timespec="seconds")
    rows = c.execute(
        f"SELECT {', '.join(COLS)} FROM review_cards WHERE is_suspended = 0 AND due_at <= ? ORDER BY due_at, created_at LIMIT ?",
        (t, limit),
    ).fetchall()
    return [dict(zip(COLS, r, strict=True)) for r in rows]


def count_due(c: sqlite3.Connection, now: datetime | None = None) -> int:
    (n,) = c.execute(
        "SELECT COUNT(*) FROM review_cards WHERE is_suspended = 0 AND due_at <= ?",
        (_now(now).isoformat(timespec="seconds"),),
    ).fetchone()
    return int(n)


def next_due(c: sqlite3.Connection) -> str | None:
    r = c.execute("SELECT MIN(due_at) FROM review_cards WHERE is_suspended = 0").fetchone()
    return r[0] if r else None


def preview(card: dict[str, Any], now: datetime | None = None) -> dict[str, str]:
    """Each rating's next interval, as the buttons show it."""
    t = _now(now)
    out = {}
    for name in RATINGS:
        nxt, _ = SCHED.review_card(Card.from_dict(json.loads(card["fsrs_json"])), _R[name], t)
        out[name] = human(nxt.due - t)
    return out


def rate(
    c: sqlite3.Connection,
    card_id: str,
    rating: str,
    *,
    response: str = "",
    grade: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    card = get(c, card_id)
    if card is None:
        raise KeyError(card_id)
    t = _now(now)
    nxt, _ = SCHED.review_card(Card.from_dict(json.loads(card["fsrs_json"])), _R[rating], t)
    c.execute(
        "UPDATE review_cards SET fsrs_json = ?, due_at = ? WHERE id = ?",
        (json.dumps(nxt.to_dict()), nxt.due.astimezone(UTC).isoformat(timespec="seconds"), card_id),
    )
    c.execute(
        "INSERT INTO review_logs(id, card_id, rating, response, grade, reviewed_at) VALUES (?,?,?,?,?,?)",
        (f"rl-{uuid.uuid4().hex[:12]}", card_id, rating, response, grade, t.isoformat(timespec="seconds")),
    )
    stamp = t.isoformat(timespec="seconds")
    if card["concept_id"]:
        mastery.observe(c, int(card["concept_id"]), mastery.RATING_VALUE[rating], "review", stamp)
    today = streak.ensure_rollover(c, now)
    earned = streak.record(
        c,
        "review",
        streak.POINTS["review"],
        f"review:{card_id}:{today.isoformat()}",
        paper_id=card["paper_id"],
        now=now,
    )
    return {
        "due_at": nxt.due.astimezone(UTC).isoformat(timespec="seconds"),
        "interval": human(nxt.due - t),
        "points": earned,
    }
