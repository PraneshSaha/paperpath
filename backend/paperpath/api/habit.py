"""Today, the streak and Preferences → Habit (docs/phases/M4.md W4)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import DB, RT
from paperpath.review import fsrs
from paperpath.services import focus, prefs, research, speed, steps, streak
from paperpath.services import quiz as qsvc

router = APIRouter(tags=["habit"])


@router.get("/streak")
async def get_streak(db: DB) -> dict[str, Any]:
    async with db.write() as c:  # a lazy rollover may close days
        return streak.summary(c)


class FocusIn(BaseModel):
    paper_id: int | None = None
    experiment_id: str | None = Field(default=None, max_length=40)
    discussion_id: str | None = Field(default=None, max_length=40)
    active_s: int = Field(ge=0, le=60)


@router.post("/focus", status_code=204)
async def post_focus(body: FocusIn, db: DB) -> None:
    """A focus beat from a page outside the reader (docs/phases/M15.md §15.1.3): the wide passes view, an
    experiment's pages, a discussion. Exactly one target; the surface follows from it. No points."""
    targets: list[tuple[focus.TargetKind, int | str, focus.Surface]] = []
    if body.paper_id is not None:
        targets.append(("paper", body.paper_id, "passes"))
    if body.experiment_id is not None:
        targets.append(("experiment", body.experiment_id, "experiment"))
    if body.discussion_id is not None:
        targets.append(("discussion", body.discussion_id, "discussion"))
    if len(targets) != 1:
        raise HTTPException(422, "Send exactly one of paper_id, experiment_id or discussion_id.")
    kind, target, surface = targets[0]
    if body.active_s <= 0:
        return
    try:
        async with db.write() as c:
            focus.record(c, kind, target, surface, body.active_s)
    except focus.FocusError as e:
        raise HTTPException(e.status, str(e)) from None


@router.get("/learning-speed")
async def learning_speed(db: DB) -> dict[str, Any]:
    """Time per pass of every primary paper, the trends, papers in progress, experiments' milestones and
    experiments per path (docs/phases/M15.md §15.3)."""
    with db.read() as c:
        return speed.learning_speed(c)


@router.get("/streak/heatmap")
async def get_heatmap(db: DB) -> dict[str, Any]:
    async with db.write() as c:
        return streak.heatmap(c)


def _path_card(c: Any, path_id: str) -> dict[str, Any]:
    rows = c.execute(
        "SELECT n.id, n.paper_id, n.status, n.is_on_spine, n.order_idx, p.title, p.year, rp.last_page, "
        "(SELECT f.page_count FROM paper_files f WHERE f.paper_id = n.paper_id ORDER BY (f.parse_status = 'missing'), f.created_at DESC LIMIT 1), "
        "(SELECT COUNT(*) FROM annotations a WHERE a.paper_id = n.paper_id AND a.note_md IS NOT NULL AND a.note_md != ''), "
        "(SELECT COUNT(*) FROM threads t WHERE t.paper_id = n.paper_id) "
        "FROM path_nodes n JOIN papers p ON p.id = n.paper_id LEFT JOIN reading_progress rp ON rp.paper_id = n.paper_id "
        "WHERE n.path_id = ? ORDER BY n.order_idx",
        (path_id,),
    ).fetchall()
    title = c.execute("SELECT title FROM paths WHERE id = ?", (path_id,)).fetchone()[0]
    nodes = [
        {
            "id": r[0],
            "paper_id": r[1],
            "status": r[2],
            "spine": bool(r[3]),
            "title": r[5],
            "short": qsvc.short_title(r[5]),
            "year": r[6],
            "page": (r[7] or 0) + 1 if r[7] is not None else None,
            "pages": r[8],
            "notes": r[9],
            "threads": r[10],
        }
        for r in rows
    ]
    spine = [n for n in nodes if n["spine"]]
    now = (
        next((n for n in spine if n["status"] == "reading"), None)
        or next((n for n in spine if n["status"] in ("available", "retake")), None)
        or next((n for n in nodes if n["status"] in ("reading", "available", "retake")), None)
    )
    after = [n for n in spine if n["status"] == "locked"]
    quiz = None
    if now is not None:
        q = qsvc.current_quiz(c, now["id"])
        quiz = {"status": q["status"] if q else "none", "id": q["id"] if q else None}
    cids = [
        r[0]
        for r in c.execute(
            "SELECT DISTINCT pc.concept_id FROM paper_concepts pc WHERE pc.paper_id IN "
            "(SELECT paper_id FROM path_nodes WHERE path_id = ?)",
            (path_id,),
        )
    ]
    from paperpath.services import mastery

    m = mastery.for_concepts(c, cids)
    return {
        "id": path_id,
        "title": title,
        "done": sum(1 for n in nodes if n["status"] in qsvc.COMPLETE),
        "total": len(nodes),
        "spine": [{"id": n["id"], "status": n["status"], "title": n["short"]} for n in spine],
        "now": {**now, "quiz": quiz} if now else None,
        "up_next": after[0]["short"] if after else None,
        "concepts": {"mastered": sum(1 for v in m.values() if v >= 0.7), "total": len(cids)},
    }


READING_LIMIT = 5


def _reading(c: Any, limit: int = READING_LIMIT) -> list[dict[str, Any]]:
    """Papers you've been reading, newest reader activity first: not finished, and not done or awaiting
    review on any path. Each with its page, when it was last read, and its path node (the newest, unfinished
    one) with that node's quiz status."""
    done = ",".join("?" * len(qsvc.COMPLETE))
    rows = c.execute(
        "SELECT a.paper_id, MAX(a.ts) AS last, p.title, p.year, rp.last_page, "
        "(SELECT f.page_count FROM paper_files f WHERE f.paper_id = a.paper_id ORDER BY (f.parse_status = 'missing'), f.created_at DESC LIMIT 1) "
        "FROM activity_events a JOIN papers p ON p.id = a.paper_id LEFT JOIN reading_progress rp ON rp.paper_id = a.paper_id "
        "WHERE a.kind = 'read' AND a.paper_id IS NOT NULL AND rp.finished_at IS NULL "
        f"AND NOT EXISTS (SELECT 1 FROM path_nodes n WHERE n.paper_id = a.paper_id AND n.status IN ({done})) "
        "GROUP BY a.paper_id ORDER BY last DESC LIMIT ?",
        (*qsvc.COMPLETE, limit),
    ).fetchall()
    out = []
    for pid, last, title, year, last_page, pages in rows:
        node = c.execute(
            "SELECT n.id FROM path_nodes n JOIN paths pa ON pa.id = n.path_id WHERE n.paper_id = ? AND pa.archived_at IS NULL "
            "ORDER BY (pa.status = 'active') DESC, pa.updated_at DESC LIMIT 1",
            (pid,),
        ).fetchone()
        # a quiz written ahead isn't "ready" while it waits for the paper's passes (M10a), as in Today's due list
        q = qsvc.current_quiz(c, node[0]) if node and steps.quiz_lock(c, node[0]) is None else None
        out.append({
            "paper_id": pid, "node_id": node[0] if node else None, "title": title, "short": qsvc.short_title(title),
            "year": year, "page": (last_page or 0) + 1 if last_page is not None else None, "pages": pages,
            "last_read_at": last, "quiz": q["status"] if q else None,
        })  # fmt: skip
    return out


@router.get("/today")
async def today(db: DB) -> dict[str, Any]:
    async with db.write() as c:
        s = streak.summary(c)
        h = streak.heatmap(c)
        rd = research.view(c)
    with db.read() as c:
        paths = c.execute(
            "SELECT id, title, status FROM paths WHERE archived_at IS NULL AND status IN ('active','draft') "
            "ORDER BY (status = 'active') DESC, updated_at DESC"
        ).fetchall()
        current = _path_card(c, paths[0][0]) if paths and paths[0][2] == "active" else None
        others = []
        for pid, title, st in paths[1 if current else 0 : 4]:
            (done,) = c.execute(
                "SELECT COUNT(*) FROM path_nodes WHERE path_id = ? AND status IN ('done','needs_review')",
                (pid,),
            ).fetchone()
            (tot,) = c.execute("SELECT COUNT(*) FROM path_nodes WHERE path_id = ?", (pid,)).fetchone()
            others.append({"id": pid, "title": title, "status": st, "done": done, "total": tot})
        quizzes = [
            {
                "node_id": r[0],
                "path_id": r[1],
                "title": qsvc.short_title(r[2]),
                "status": r[3],
                "quiz_id": r[4],
            }
            for r in c.execute(
                "SELECT n.id, n.path_id, p.title, z.status, z.id FROM quizzes z JOIN path_nodes n ON n.id = z.path_node_id "
                "JOIN papers p ON p.id = n.paper_id JOIN paths pa ON pa.id = n.path_id "
                "WHERE z.status IN ('ready','generating','failed') AND pa.archived_at IS NULL "
                "AND z.created_at = (SELECT MAX(created_at) FROM quizzes WHERE path_node_id = n.id) ORDER BY z.created_at"
            )
        ]
        # a primary paper's quiz waits for its passes (M10a): not due until then
        quizzes = [d for d in quizzes if steps.quiz_lock(c, d["node_id"]) is None]
        retakes = [
            {"node_id": r[0], "path_id": r[1], "title": qsvc.short_title(r[2]), "status": r[3]}
            for r in c.execute(
                "SELECT n.id, n.path_id, p.title, n.status FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
                "JOIN paths pa ON pa.id = n.path_id WHERE n.status IN ('needs_review','retake') AND pa.archived_at IS NULL"
            )
        ]
        due = fsrs.count_due(c)
        reading = _reading(c)
    return {
        **s,
        "heatmap": h,
        "path": current,
        "reading": reading,
        "other_paths": others,
        "due": {"review": due, "quizzes": quizzes, "retakes": retakes},
        "research": rd,
    }


class ResearchLine(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/today/research/{item}")
async def write_research(item: str, body: ResearchLine, rt: RT) -> dict[str, Any]:
    """Write the real thing from the Today card: a question in Questions (uncertainty), a journal note
    (learned), an experiment idea (next). Its own service function ticks the item, as anywhere else."""
    from paperpath.services import experiments as ex
    from paperpath.services import research_items as items_svc

    if item not in research.WRITABLE:
        raise HTTPException(422, "That item is ticked by a run, not by writing a line.")
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Write one line first.")
    async with rt.db.write() as c:
        if not research.enabled(c):
            raise HTTPException(409, "The research checklist is off (Preferences → Habit).")
        try:
            if item == "learned":
                ref = ex.add_note(c, text)
            else:
                ref = items_svc.create(
                    c, kind="question" if item == "uncertainty" else "experiment", text=text
                )
        except (ex.ExperimentError, items_svc.ItemError) as e:
            raise HTTPException(getattr(e, "status", 400), str(e)) from None
        rd = research.view(c)
    if item == "learned":
        rt.bus.publish("journal.changed", experiment_id=None)
    return {"id": ref, "research": rd}


class HabitIn(BaseModel):
    daily_goal_floor: int = Field(ge=1, le=200)
    daily_goal_ceiling: int = Field(ge=1, le=500)
    day_rollover_hour: int = Field(ge=0, le=6)
    require_quiz_pass: bool
    reminder_enabled: bool
    reminder_time: str
    research_checklist: bool | None = None  # optional: older clients send the six fields above


KEYS = (
    "daily_goal_floor",
    "daily_goal_ceiling",
    "day_rollover_hour",
    "require_quiz_pass",
    "reminder_enabled",
    "reminder_time",
    "research_checklist",
)


@router.get("/settings/habit")
async def get_habit(db: DB) -> dict[str, Any]:
    with db.read() as c:
        return {k: prefs.get_pref(c, k) for k in KEYS}


@router.put("/settings/habit")
async def put_habit(body: HabitIn, db: DB, rt: RT) -> dict[str, Any]:
    if body.daily_goal_ceiling < body.daily_goal_floor:
        raise HTTPException(422, "The ceiling can't be below the floor.")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", body.reminder_time):
        raise HTTPException(422, "Reminder time must be HH:MM.")
    async with db.write() as c:
        for k, v in body.model_dump().items():
            if v is not None:
                prefs.put_pref(c, k, v)
    rt.bus.publish("habit.changed")
    with db.read() as c:
        return {k: prefs.get_pref(c, k) for k in KEYS}
