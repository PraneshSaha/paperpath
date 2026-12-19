"""Primary papers follow the steps: passes → quiz → implementation → finish (docs/phases/M10a.md).

`steps()` is the one place the rule lives; every gate (passes, quiz, implementation, finishing) and the
reader's step bar call it. A paper is gated only on paths where it is marked primary (`path_primary`), that
are active and not archived, and that still have a node for it (a rebuilt path has none: not gating).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

PASSES = (1, 2, 3, 4, 5)


class StepsError(Exception):
    def __init__(self, msg: str, status: int = 409, missing: list[str] | None = None) -> None:
        super().__init__(msg)
        self.status = status
        self.missing = missing or []


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _pass_mark() -> float:
    from paperpath.services.quiz import PASS

    return PASS


def _primary_nodes(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """One row per active path this paper is primary on: its node (or None when the path has none)."""
    rows = c.execute(
        "SELECT pa.id, pa.title, "
        "(SELECT n.id FROM path_nodes n WHERE n.path_id = pa.id AND n.paper_id = pp.paper_id ORDER BY n.order_idx LIMIT 1) "
        "FROM path_primary pp JOIN paths pa ON pa.id = pp.path_id "
        "WHERE pp.paper_id = ? AND pp.is_primary = 1 AND pa.status = 'active' AND pa.archived_at IS NULL "
        "ORDER BY pp.decided_at DESC",
        (paper_id,),
    ).fetchall()
    out = []
    for path_id, title, node_id in rows:
        if node_id is None:
            continue
        st, impl_kind = c.execute(
            "SELECT status, implementability FROM path_nodes WHERE id = ?", (node_id,)
        ).fetchone()
        out.append(
            {"path_id": path_id, "title": title, "node_id": node_id, "node_status": st, "impl": impl_kind}
        )
    return out


def _passes(c: sqlite3.Connection, paper_id: int) -> dict[str, Any]:
    from paperpath.services import passes

    strip = passes.pass_strip(c, paper_id)
    nxt = next((i + 1 for i, s in enumerate(strip) if s != "done"), None)
    return {"strip": strip, "done": sum(s == "done" for s in strip), "next": nxt}


def _best(c: sqlite3.Connection, paper_id: int) -> float | None:
    r = c.execute("SELECT best_score FROM paper_quiz_best WHERE paper_id = ?", (paper_id,)).fetchone()
    return float(r[0]) if r else None


def _quiz(c: sqlite3.Connection, paper_id: int, n: dict[str, Any], passes_done: bool) -> dict[str, Any]:
    q = c.execute(
        "SELECT id, status, score FROM quizzes WHERE path_node_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (n["node_id"],),
    ).fetchone()
    quiz_id, qstatus, score = q if q else (None, None, None)
    best = _best(c, paper_id)
    out: dict[str, Any] = {"quiz_id": quiz_id, "score": score, "best": best}
    if n["node_status"] == "done" or (best is not None and best >= _pass_mark()):
        out["status"] = "passed"
    elif n["node_status"] == "locked":
        out["status"] = "waiting"  # earlier papers on the path first (the path's own unlock rule)
    elif not passes_done:
        out["status"] = "locked"
    elif qstatus == "generating":
        out["status"] = "generating"
    elif qstatus == "submitted" and score is not None:
        out["status"] = "below"
    else:
        out["status"] = "ready"
    return out


def _impl(c: sqlite3.Connection, n: dict[str, Any]) -> dict[str, Any]:
    from paperpath.services.impl import levels_for

    levels = levels_for(n["impl"])
    passed = [
        r[0]
        for r in c.execute(
            "SELECT l.level FROM impl_levels l JOIN impl_exercises x ON x.id = l.exercise_id "
            "WHERE x.path_node_id = ? AND l.passed_at IS NOT NULL ORDER BY l.level",
            (n["node_id"],),
        )
        if r[0] in levels
    ]
    return {"levels": levels, "passed": passed, "required": bool(levels), "kind": n["impl"] or "none"}


def steps(c: sqlite3.Connection, paper_id: int, path_id: str | None = None) -> dict[str, Any]:
    """Where this paper is in its steps. `path_id` puts that path first (the one the reader was opened for)."""
    nodes = _primary_nodes(c, paper_id)
    if path_id:
        nodes.sort(key=lambda n: n["path_id"] != path_id)
    ps = _passes(c, paper_id)
    passes_done = ps["next"] is None
    paths = []
    missing: list[str] = []
    if nodes and not passes_done:
        missing += [f"pass {i}" for i in PASSES if ps["strip"][i - 1] != "done"]
    for n in nodes:
        qz = _quiz(c, paper_id, n, passes_done)
        im = _impl(c, n)
        many = len(nodes) > 1
        on = f" on “{n['title']}”" if many else ""
        if qz["status"] != "passed":
            missing.append(
                f"the quiz{on}" + (" (earlier papers on the path first)" if qz["status"] == "waiting" else "")
            )
        missing += [f"implementation level {lv}{on}" for lv in im["levels"] if lv not in im["passed"]]
        paths.append({"path_id": n["path_id"], "title": n["title"], "node_id": n["node_id"],
                      "node_status": n["node_status"], "quiz": qz, "impl": im})  # fmt: skip
    rp = c.execute(
        "SELECT finished_at, reopened_at, reopen_seen_at FROM reading_progress WHERE paper_id = ?",
        (paper_id,),
    ).fetchone()
    finished = bool(rp and rp[0])
    primary = bool(paths)
    can_finish = not missing
    if finished:
        nxt = "finished"
    elif not primary:
        nxt = "finish"
    elif not passes_done:
        nxt = "passes"
    elif any(p["quiz"]["status"] != "passed" for p in paths):
        nxt = "quiz"
    elif any(len(p["impl"]["passed"]) < len(p["impl"]["levels"]) for p in paths):
        nxt = "impl"
    else:
        nxt = "finish"
    return {
        "paper_id": paper_id,
        "primary": primary,
        "passes": ps,
        "paths": paths,
        "next": nxt,
        "finished": finished,
        "can_finish": can_finish,
        "missing": missing,
        "reopened": bool(rp and rp[1] and not rp[2] and not finished),
    }


# ---- gates (server side; the UI only reflects them) ---------------------------------------------------
def require_pass_order(c: sqlite3.Connection, paper_id: int, pass_no: int) -> None:
    """A primary paper's passes go in order: pass N needs pass N−1 done."""
    if pass_no <= 1 or not _primary_nodes(c, paper_id):
        return
    if _passes(c, paper_id)["strip"][pass_no - 2] != "done":
        raise StepsError(f"Do pass {pass_no - 1} first: a primary paper's passes go in order.")


def _node_paper(c: sqlite3.Connection, node_id: str) -> tuple[int, str] | None:
    r = c.execute("SELECT paper_id, path_id FROM path_nodes WHERE id = ?", (node_id,)).fetchone()
    return (int(r[0]), r[1]) if r and r[0] is not None else None


def _gating_node(c: sqlite3.Connection, node_id: str) -> tuple[int, dict[str, Any]] | None:
    """(paper id, its steps entry for this node's path) when this node's paper is primary there."""
    np = _node_paper(c, node_id)
    if np is None:
        return None
    s = steps(c, np[0], np[1])
    entry = next((p for p in s["paths"] if p["node_id"] == node_id), None)
    return (np[0], {"steps": s, "path": entry}) if entry else None


def quiz_lock(c: sqlite3.Connection, node_id: str) -> str | None:
    """Why this node's quiz can't be taken yet (a primary paper's passes aren't done), or None."""
    g = _gating_node(c, node_id)
    if g is None or g[1]["steps"]["passes"]["next"] is None:
        return None
    return "The quiz opens after the five passes: this is a primary paper."


def require_quiz_open(c: sqlite3.Connection, node_id: str) -> None:
    if (why := quiz_lock(c, node_id)) is not None:
        raise StepsError(why)


def require_impl_open(c: sqlite3.Connection, node_id: str) -> None:
    """A primary paper's implementation opens once its quiz is passed (70%+)."""
    g = _gating_node(c, node_id)
    if g is None:
        return
    if g[1]["steps"]["passes"]["next"] is not None:
        raise StepsError("Implementation opens after the five passes and the quiz: this is a primary paper.")
    if g[1]["path"]["quiz"]["status"] != "passed":
        raise StepsError(
            "Implementation opens once you pass the quiz (70% or more): this is a primary paper."
        )


def require_finish(c: sqlite3.Connection, paper_id: int) -> bool:
    """Raise with what's missing when a primary paper can't be finished yet. True when it is primary."""
    s = steps(c, paper_id)
    if s["primary"] and not s["can_finish"]:
        raise StepsError(
            "A primary paper is finished after its passes, quiz and implementation.", missing=s["missing"]
        )
    return bool(s["primary"])


# ---- papers finished before the rule ------------------------------------------------------------------
def reopen_unmet(c: sqlite3.Connection, paper_ids: list[int] | None = None) -> list[int]:
    """Reopen finished primary papers whose steps aren't met (a one-time notice says so); stamp those that
    are. Papers waiting on a locked node are left alone. Idempotent: stamped rows are never checked again."""
    q = "SELECT paper_id FROM reading_progress WHERE finished_at IS NOT NULL AND steps_met_at IS NULL"
    args: list[Any] = []
    if paper_ids is not None:
        if not paper_ids:
            return []
        q += f" AND paper_id IN ({','.join('?' * len(paper_ids))})"
        args = list(paper_ids)
    reopened = []
    for (pid,) in c.execute(q, args).fetchall():
        s = steps(c, pid)
        if not s["primary"]:
            continue  # not gated (yet): checked again if it becomes primary
        if any(p["node_status"] == "locked" for p in s["paths"]):
            continue
        if s["can_finish"]:
            c.execute("UPDATE reading_progress SET steps_met_at = ? WHERE paper_id = ?", (_now(), pid))
        else:
            c.execute(
                "UPDATE reading_progress SET finished_at = NULL, reopened_at = ?, reopen_seen_at = NULL WHERE paper_id = ?",
                (_now(), pid),
            )
            reopened.append(pid)
    return reopened


def reopen_on_path(c: sqlite3.Connection, path_id: str) -> list[int]:
    """After a path becomes active (finalised, unarchived) or gets primaries: recheck its papers."""
    ids = [
        r[0]
        for r in c.execute(
            "SELECT paper_id FROM path_primary WHERE path_id = ? AND is_primary = 1", (path_id,)
        )
    ]
    return reopen_unmet(c, ids)


def seen_notice(c: sqlite3.Connection, paper_id: int) -> None:
    c.execute("UPDATE reading_progress SET reopen_seen_at = ? WHERE paper_id = ?", (_now(), paper_id))
