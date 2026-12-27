"""The optional Reproduce goal (docs/phases/M16.md §16.1.6).

A per-paper goal to reproduce the paper's results, set when the learner chooses: not set → active → done
(with a one-line note on what was reproduced). It never gates the steps and is counted on its own. It holds
the experiments linked with purpose `reproduce` and the guided reproduction levels (M5's engine), which are
per path node: `guided` has one entry per path node of this paper tagged `full` or `partial`.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

NOTE_CHARS = 200


class ReproduceError(Exception):
    def __init__(self, msg: str, status: int = 422) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _paper(c: sqlite3.Connection, paper_id: int) -> None:
    if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
        raise ReproduceError("That paper isn't in the library.", 404)


def status(c: sqlite3.Connection, paper_id: int) -> str:
    """none | active | done."""
    r = c.execute("SELECT status FROM reproduce_goals WHERE paper_id = ?", (paper_id,)).fetchone()
    return str(r[0]) if r else "none"


def statuses(c: sqlite3.Connection, paper_ids: list[int]) -> dict[int, str]:
    """paper id → active | done, for the papers that have a goal (one query)."""
    if not paper_ids:
        return {}
    return {
        int(r[0]): str(r[1])
        for r in c.execute(
            f"SELECT paper_id, status FROM reproduce_goals WHERE paper_id IN ({','.join('?' * len(paper_ids))})",
            paper_ids,
        )
    }


def guided(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """One entry per path node of this paper tagged full or partial: its levels and those passed."""
    from paperpath.services.impl import levels_for

    out = []
    for node_id, path_id, kind in c.execute(
        "SELECT n.id, n.path_id, n.implementability FROM path_nodes n JOIN paths pa ON pa.id = n.path_id "
        "WHERE n.paper_id = ? AND n.implementability IN ('full', 'partial') AND pa.archived_at IS NULL "
        "ORDER BY n.id",
        (paper_id,),
    ):
        levels = levels_for(kind)
        passed = [
            r[0]
            for r in c.execute(
                "SELECT l.level FROM impl_levels l JOIN impl_exercises x ON x.id = l.exercise_id "
                "WHERE x.path_node_id = ? AND l.passed_at IS NOT NULL ORDER BY l.level",
                (node_id,),
            )
            if r[0] in levels
        ]
        out.append(
            {"path_id": path_id, "node_id": node_id, "levels_passed": len(passed), "levels": len(levels)}
        )
    return out


def pick_guided(entries: list[dict[str, Any]], path_id: str | None) -> dict[str, Any] | None:
    """The entry the chip and cards show: the current path's node, else the most levels passed (ties: the
    lowest node id; `guided` is already in node id order)."""
    if not entries:
        return None
    if path_id is not None:
        hit = next((g for g in entries if g["path_id"] == path_id), None)
        if hit is not None:
            return hit
    return max(entries, key=lambda g: g["levels_passed"])  # max keeps the first of equals


def view(c: sqlite3.Connection, home: Any, paper_id: int, path_id: str | None = None) -> dict[str, Any]:
    """{status, note, started_at, done_at, experiments, guided, current}: `current` is the guided entry for
    the path in context."""
    from paperpath.services import experiments as exps

    _paper(c, paper_id)
    r = c.execute(
        "SELECT status, note, started_at, done_at FROM reproduce_goals WHERE paper_id = ?", (paper_id,)
    ).fetchone()
    g = guided(c, paper_id)
    return {
        "status": r[0] if r else "none",
        "note": r[1] if r else None,
        "started_at": r[2] if r else None,
        "done_at": r[3] if r else None,
        "experiments": exps.linked(c, home, paper_id, "reproduce"),
        "guided": g,
        "current": pick_guided(g, path_id),
    }


def summary(c: sqlite3.Connection, paper_id: int, path_id: str | None = None) -> dict[str, Any]:
    """What `steps()` carries (display only, never gating): {status, experiments, guided, current}."""
    (n,) = c.execute(
        "SELECT COUNT(*) FROM experiment_papers x JOIN experiments e ON e.id = x.experiment_id "
        "WHERE x.paper_id = ? AND x.purpose = 'reproduce' AND e.deleted_at IS NULL",
        (paper_id,),
    ).fetchone()
    g = guided(c, paper_id)
    return {
        "status": status(c, paper_id),
        "experiments": int(n),
        "guided": g,
        "current": pick_guided(g, path_id),
    }


def activate(c: sqlite3.Connection, paper_id: int) -> bool:
    """Set the goal active if it isn't set (a done goal stays done). True when it was set now."""
    return (
        c.execute(
            "INSERT OR IGNORE INTO reproduce_goals(paper_id, status, started_at) VALUES (?, 'active', ?)",
            (paper_id, _now()),
        ).rowcount
        == 1
    )


def set_status(c: sqlite3.Connection, paper_id: int, new: str, note: str | None = None) -> None:
    """active: set the goal, or reopen a done one (its note stays until it's done again). done: marked by
    the learner, with a one-line note on what they reproduced."""
    _paper(c, paper_id)
    if new not in ("active", "done"):
        raise ReproduceError("The goal is active or done.")
    activate(c, paper_id)
    if new == "active":
        c.execute(
            "UPDATE reproduce_goals SET status = 'active', done_at = NULL WHERE paper_id = ?", (paper_id,)
        )
        return
    text = " ".join((note or "").split())[:NOTE_CHARS] or None
    c.execute(
        "UPDATE reproduce_goals SET status = 'done', note = ?, done_at = ? WHERE paper_id = ?",
        (text, _now(), paper_id),
    )


def remove(c: sqlite3.Connection, paper_id: int) -> None:
    """Remove the goal. Experiments linked toward it keep their link and purpose."""
    _paper(c, paper_id)
    c.execute("DELETE FROM reproduce_goals WHERE paper_id = ?", (paper_id,))
