"""The open-problems stage and Extend (docs/phases/M6.md §1.4–1.6)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import open_problems as svc

router = APIRouter(tags=["open-problems"])


def _soc(rt: Any) -> svc.Socratic:
    s = rt.parts.get("socratic")
    if s is None:
        s = rt.parts["socratic"] = svc.Socratic(rt)
    return s  # type: ignore[no-any-return]


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.OPError):
            raise HTTPException(e.status, str(e)) from None


@router.get("/paths/{path_id}/open-problems")
async def stage(path_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return svc.stage(c, path_id, _soc(rt).running())


@router.post("/paths/{path_id}/open-problems/mine")
async def mine(path_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            jid = svc.queue_mining(c, path_id)
    if jid:
        rt.bus.publish("job.status", job_id=jid, status="queued", kind="open_problems")
        rt.worker.notify()
    return {"job_id": jid}


class AnswerIn(BaseModel):
    answer: str = Field(max_length=8000)


@router.post("/paths/{path_id}/open-problems/session", status_code=201)
async def start(path_id: str, body: AnswerIn, rt: RT) -> dict[str, Any]:
    with _Err():
        sid = await _soc(rt).start(path_id, body.answer)
    return {"session_id": sid}


class ReplyIn(BaseModel):
    text: str = Field(max_length=6000)


@router.post("/socratic/{session_id}/reply")
async def reply(session_id: str, body: ReplyIn, rt: RT) -> dict[str, Any]:
    with _Err():
        await _soc(rt).reply(session_id, body.text)
    return {"ok": True}


@router.post("/socratic/{session_id}/done")
async def done(session_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        await _soc(rt).done(session_id)
    return {"ok": True}


@router.post("/socratic/{session_id}/stop")
async def stop(session_id: str, rt: RT) -> dict[str, Any]:
    """Stop the opponent's turn: nothing of it is kept and it doesn't count (M10-1)."""
    return {"stopped": await _soc(rt).stop(session_id)}


@router.post("/socratic/{session_id}/again")
async def again(session_id: str, rt: RT) -> dict[str, Any]:
    """Ask again: re-run the opponent on the learner's last, unanswered message."""
    with _Err():
        await _soc(rt).again(session_id)
    return {"ok": True}


class ExtendIn(BaseModel):
    kind: Literal["frontier", "deeper", "weak_concept", "open_problem"]
    ref: str | None = Field(default=None, max_length=60)  # stage index, concept id or open problem id


@router.post("/paths/{path_id}/extend", status_code=201)
async def extend(path_id: str, body: ExtendIn, rt: RT) -> dict[str, Any]:
    """A child path, built by the usual builder, linked to this one."""
    from paperpath.api.paths import _availability, _enqueue_build
    from paperpath.pathbuilder.pipeline import BuildOptions
    from paperpath.services import paths as psvc

    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"The path builder needs an AI model. {av['reason']}")
    with _Err():
        async with rt.db.write() as c:
            topic, extra = svc.extend_topic(c, path_id, body.kind, body.ref)
            parent = c.execute("SELECT depth FROM paths WHERE id = ?", (path_id,)).fetchone()
            opts = BuildOptions(kind="topic", topic=topic, depth=(parent[0] if parent and parent[0] else "overview"), branches=True,
                                frontier_months=int(extra.get("frontier_months", 24)),
                                **{k: extra[k] for k in ("recency", "from_year", "keep_foundations") if k in extra})  # fmt: skip
            pid = psvc.create_path(c, opts)
            c.execute(
                "UPDATE paths SET parent_path_id = ?, extension_kind = ? WHERE id = ?",
                (path_id, body.kind, pid),
            )
            if body.kind == "open_problem":
                c.execute("UPDATE open_problems SET child_path_id = ? WHERE id = ?", (pid, body.ref))
    label = f"{av['provider']} · {av['model']}" if av.get("model") else av["provider"]
    jid = await _enqueue_build(rt.db, rt, pid, label)
    return {"id": pid, "job_id": jid, "topic": topic}
