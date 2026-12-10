"""Concept mastery: an EWMA of quiz and review outcomes per concept (PLAN §7.2, docs/phases/M4.md)."""

from __future__ import annotations

import sqlite3
from typing import Any

ALPHA = 0.3
RATING_VALUE = {"again": 0.0, "hard": 0.5, "good": 0.8, "easy": 1.0}


def level(m: float | None) -> str:
    if m is None:
        return "unseen"
    return "weak" if m < 0.4 else "learning" if m < 0.7 else "mastered"


def observe(c: sqlite3.Connection, concept_id: int, value: float, source: str, now: str) -> float:
    """Fold one outcome (0–1) into the concept's mastery; the first observation sets it."""
    value = max(0.0, min(1.0, float(value)))
    r = c.execute("SELECT mastery, n_obs FROM concept_mastery WHERE concept_id = ?", (concept_id,)).fetchone()
    m = value if r is None or not r[1] else float(r[0]) + ALPHA * (value - float(r[0]))
    c.execute(
        "INSERT INTO concept_mastery(concept_id, mastery, n_obs, updated_at) VALUES (?,?,1,?) "
        "ON CONFLICT(concept_id) DO UPDATE SET mastery = excluded.mastery, n_obs = n_obs + 1, updated_at = excluded.updated_at",
        (concept_id, m, now),
    )
    c.execute(
        "INSERT INTO mastery_events(concept_id, source, value, mastery, at) VALUES (?,?,?,?,?)",
        (concept_id, source, value, m, now),
    )
    return m


def get(c: sqlite3.Connection, concept_id: int) -> dict[str, Any] | None:
    r = c.execute(
        "SELECT mastery, n_obs, updated_at FROM concept_mastery WHERE concept_id = ?", (concept_id,)
    ).fetchone()
    if r is None:
        return None
    return {"value": round(float(r[0]), 3), "n_obs": r[1], "updated_at": r[2], "level": level(float(r[0]))}


def for_concepts(c: sqlite3.Connection, ids: list[int]) -> dict[int, float]:
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {
        i: float(m)
        for i, m in c.execute(
            f"SELECT concept_id, mastery FROM concept_mastery WHERE concept_id IN ({q})", ids
        )
    }
