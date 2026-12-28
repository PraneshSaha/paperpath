"""What the learner already knows, across paths (docs/phases/M8.md §8.1, §8.4).

- Known papers: what a new path (an extension toward a question, a combine) builds onward from instead of
  repeating. Read = a node in COMPLETE or `retake` on a parent path (a failed quiz still means it was read),
  or a parent path's paper marked finished in the reader, plus a question's linked papers.
- Carry-over: each paper's best quiz score outlives its path (paper_quiz_best). When a path is finalised,
  a node whose paper was passed starts done; one that was failed starts as a retest.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

READ_STATUSES = ("done", "needs_review", "retake")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- quiz results that outlive their path -----------------------------------------------------------
def record_quiz(c: sqlite3.Connection, paper_id: int, score: float, path_title: str | None) -> None:
    """Keep the paper's best submitted score (a lower retest never lowers it)."""
    c.execute(
        "INSERT INTO paper_quiz_best(paper_id, best_score, at, path_title) VALUES (?,?,?,?) "
        "ON CONFLICT(paper_id) DO UPDATE SET best_score = excluded.best_score, at = excluded.at, "
        "path_title = excluded.path_title WHERE excluded.best_score > paper_quiz_best.best_score",
        (paper_id, score, _now(), path_title),
    )


def best(c: sqlite3.Connection, paper_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not paper_ids:
        return {}
    q = ",".join("?" * len(paper_ids))
    return {
        r[0]: {"score": r[1], "at": r[2], "path_title": r[3]}
        for r in c.execute(
            f"SELECT paper_id, best_score, at, path_title FROM paper_quiz_best WHERE paper_id IN ({q})",
            paper_ids,
        )
    }


def apply_carry_over(c: sqlite3.Connection, path_id: str) -> int:
    """At finalise: a node whose paper was passed anywhere starts done; one that was failed starts as a
    retest under require_pass (or needs review without it). Returns how many nodes it changed."""
    from paperpath.services.quiz import PASS, require_pass

    row = c.execute("SELECT require_pass FROM paths WHERE id = ?", (path_id,)).fetchone()
    strict = require_pass(c, row[0] if row else None)
    nodes = c.execute("SELECT id, paper_id FROM path_nodes WHERE path_id = ?", (path_id,)).fetchall()
    got = best(c, [r[1] for r in nodes])
    n = 0
    for nid, pid in nodes:
        b = got.get(pid)
        if b is None:
            continue
        st = "done" if b["score"] >= PASS else ("retake" if strict else "needs_review")
        c.execute("UPDATE path_nodes SET status = ? WHERE id = ?", (st, nid))
        n += 1
    return n


def carried_note(b: dict[str, Any] | None) -> str | None:
    """The line a carried node shows: "Passed on <path> (78%)" or "Quiz 62% on <path> · retest to pass"."""
    from paperpath.services.quiz import PASS

    if b is None:
        return None
    pct = round(b["score"] * 100)
    where = f" on {b['path_title']}" if b.get("path_title") else ""
    return f"Passed{where} ({pct}%)" if b["score"] >= PASS else f"Quiz {pct}%{where} · retest to pass"


# ---- known papers -----------------------------------------------------------------------------------
def known_papers(
    c: sqlite3.Connection, parent_ids: list[str], *, linked: list[int] | None = None, library: bool = False
) -> list[dict[str, Any]]:
    """Papers the learner has read on these paths (plus `linked`, first), with why each counts.
    Linked papers first, then the most recently read: the builder expands from the first few. `library`
    adds the papers finished in the library that are on no path (an expansion skips those too, M18)."""
    out: dict[int, dict[str, Any]] = {}
    for pid in linked or []:
        r = c.execute("SELECT id, title, year FROM papers WHERE id = ?", (pid,)).fetchone()
        if r:
            out[r[0]] = {"paper_id": r[0], "title": r[1], "year": r[2], "why": "linked to the question"}
    read: list[tuple[str, dict[str, Any]]] = []
    if parent_ids:
        q = ",".join("?" * len(parent_ids))
        st = ",".join("?" * len(READ_STATUSES))
        rows = c.execute(
            f"SELECT DISTINCT p.id, p.title, p.year, n.status, rp.finished_at "
            f"FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
            f"LEFT JOIN reading_progress rp ON rp.paper_id = p.id "
            f"WHERE n.path_id IN ({q}) AND (n.status IN ({st}) OR rp.finished_at IS NOT NULL)",
            [*parent_ids, *READ_STATUSES],
        ).fetchall()
        quiz = best(c, [r[0] for r in rows])
        for pid, title, year, status, finished in rows:
            if pid in out or any(x["paper_id"] == pid for _, x in read):
                continue
            b = quiz.get(pid)
            parts = []
            if finished:
                parts.append("finished")
            if b is not None:
                parts.append(f"quiz {round(b['score'] * 100)}%")
            why = " · ".join(parts) or "read on the path"
            if status in ("needs_review", "retake"):
                why += " (read, needs review)"
            when = finished or (b["at"] if b else "")
            read.append((when, {"paper_id": pid, "title": title, "year": year, "why": why}))
    if library:
        seen = set(out) | {x["paper_id"] for _, x in read}
        for pid, title, year, finished in c.execute(
            "SELECT p.id, p.title, p.year, rp.finished_at FROM reading_progress rp JOIN papers p ON p.id = rp.paper_id "
            "WHERE rp.finished_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM path_nodes n WHERE n.paper_id = p.id)"
        ):
            if pid not in seen:
                read.append(
                    (
                        finished,
                        {"paper_id": pid, "title": title, "year": year, "why": "finished in your library"},
                    )
                )
    read.sort(key=lambda x: x[0], reverse=True)
    return [*out.values(), *(x for _, x in read)]
