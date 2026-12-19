"""Paper quizzes (docs/phases/M4.md W4). The answer key never leaves the server before submit."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import DB, RT
from paperpath.services import quiz as svc
from paperpath.services import steps

router = APIRouter(tags=["quiz"])


def _err(e: svc.QuizError) -> HTTPException:
    return HTTPException(e.status, str(e))


def _run_agent(rt: Any) -> Any:
    async def run(agent_id: str, deps: Any) -> Any:
        return (await rt.factory.run(agent_id, deps)).output

    return run


def _queued(rt: Any, jid: str | None, quiz_id: str) -> None:
    if jid:
        rt.bus.publish("job.status", job_id=jid, status="queued", kind="quiz_gen")
        rt.bus.publish("quiz.changed", quiz_id=quiz_id, status="generating")
        rt.worker.notify()


@router.get("/quiz/node/{node_id}")
async def node_quiz(node_id: str, db: DB) -> dict[str, Any]:
    """The node's current quiz, or {status: 'none'} with the node when none has been written yet."""
    with db.read() as c:
        try:
            n = svc.node(c, node_id)
        except svc.QuizError as e:
            raise _err(e) from None
        q = svc.current_quiz(c, node_id)
        if q is not None:
            return svc.view(c, q["id"])
        return {
            "id": None,
            "status": "none",
            "node": {
                "id": n["id"],
                "status": n["status"],
                "path_id": n["path_id"],
                "path_title": n["path_title"],
                "paper_id": n["paper_id"],
                "title": n["title"],
                "spine": bool(n["is_on_spine"]),
            },
            "require_pass": svc.require_pass(c, n["require_pass"]),
            "pass_mark": svc.PASS,
            "locked": steps.quiz_lock(c, node_id),
            "questions": [],
        }


@router.post("/quiz/paper/{node_id}")
async def start_quiz(node_id: str, db: DB, rt: RT) -> dict[str, Any]:
    """Write the node's quiz (or retry a failed one). Returns at once; the job fills it in."""
    try:
        async with db.write() as c:
            q, jid = svc.start(c, node_id)
    except svc.QuizError as e:
        raise _err(e) from None
    _queued(rt, jid, q["id"])
    with db.read() as c:
        return svc.view(c, q["id"])


@router.get("/quiz/{quiz_id}")
async def get_quiz(quiz_id: str, db: DB) -> dict[str, Any]:
    with db.read() as c:
        try:
            return svc.view(c, quiz_id)
        except svc.QuizError as e:
            raise _err(e) from None


class AnswerIn(BaseModel):
    question_id: str
    response: str = Field(default="", max_length=4000)


@router.post("/quiz/{quiz_id}/answer", status_code=204)
async def answer(quiz_id: str, body: AnswerIn, db: DB) -> None:
    try:
        async with db.write() as c:
            svc.save_answer(c, quiz_id, body.question_id, body.response)
    except svc.QuizError as e:
        raise _err(e) from None


class SubmitIn(BaseModel):
    answers: dict[str, str] = Field(default={}, max_length=16)


@router.post("/quiz/{quiz_id}/submit")
async def submit(quiz_id: str, body: SubmitIn, db: DB, rt: RT) -> dict[str, Any]:
    from paperpath.services.agent_runs import error_message

    try:
        out = await svc.submit(db, quiz_id, body.answers, _run_agent(rt))
    except svc.QuizError as e:
        raise _err(e) from None
    except Exception as e:  # the grader failed: nothing was saved, so submitting again is safe
        raise HTTPException(
            502, f"Grading failed: {error_message(e)} Your answers are kept; submit again."
        ) from e
    for j in out.pop("fetch_jobs", []):
        rt.bus.publish("job.status", job_id=j, status="queued", kind="paper_fetch")
        rt.worker.notify()
    rt.bus.publish("path.changed", path_id=out["node"]["path_id"])
    rt.bus.publish("habit.changed")
    rt.bus.publish("review.changed")
    return out


@router.post("/quiz/{quiz_id}/retake")
async def retake(quiz_id: str, db: DB, rt: RT) -> dict[str, Any]:
    with db.read() as c:
        try:
            node_id = svc.view(c, quiz_id)["node"]["id"]
            svc.require_open(c, node_id)
        except svc.QuizError as e:
            raise _err(e) from None
    try:
        async with db.write() as c:
            q, jid = svc.start(c, node_id, retake=True)
    except svc.QuizError as e:
        raise _err(e) from None
    _queued(rt, jid, q["id"])
    with db.read() as c:
        return svc.view(c, q["id"])


class RequirePassIn(BaseModel):
    value: bool | None  # None: follow the default in Preferences → Habit


@router.put("/paths/{path_id}/require-pass")
async def set_require_pass(path_id: str, body: RequirePassIn, db: DB, rt: RT) -> dict[str, Any]:
    async with db.write() as c:
        cur = c.execute(
            "UPDATE paths SET require_pass = ? WHERE id = ?",
            (None if body.value is None else int(body.value), path_id),
        )
        if not cur.rowcount:
            raise HTTPException(404, "no such path")
        eff = svc.require_pass(c, None if body.value is None else int(body.value))
    rt.bus.publish("path.changed", path_id=path_id)
    return {"require_pass": body.value, "effective": eff}
