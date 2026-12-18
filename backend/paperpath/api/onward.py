"""New paths built onward from what you've read (docs/phases/M8.md): toward a question, or combining paths."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import onward as svc

router = APIRouter(tags=["onward"])
Depth = Literal["overview", "standard", "deep"]


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.OnwardError):
            raise HTTPException(e.status, str(e)) from None


async def _build(rt: Any, make: Any) -> dict[str, Any]:
    """Create the path (in one transaction with its links) and queue its build."""
    from paperpath.api.paths import _availability, _enqueue_build

    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"The path builder needs an AI model. {av['reason']}")
    with _Err():
        async with rt.db.write() as c:
            pid = make(c)
    label = f"{av['provider']} · {av['model']}" if av.get("model") else av["provider"]
    jid = await _enqueue_build(rt.db, rt, pid, label)
    rt.bus.publish("path.status", path_id=pid, status="queued")
    return {"id": pid, "job_id": jid}


@router.get("/research-items/{item_id}/extend")
async def question_preview(item_id: str, rt: RT, path_id: str | None = None) -> dict[str, Any]:
    """What "Extend path from this" would build on. path_id="" means none (start from the question)."""
    with _Err(), rt.db.read() as c:
        return svc.question_preview(c, item_id, path_id)


class ExtendQuestionIn(BaseModel):
    path_id: str | None = None
    known_ids: list[int] = Field(default=[], max_length=500)
    depth: Depth | None = None


@router.post("/research-items/{item_id}/extend", status_code=201)
async def extend_question(item_id: str, body: ExtendQuestionIn, rt: RT) -> dict[str, Any]:
    out = await _build(
        rt, lambda c: svc.extend_from_question(c, item_id, body.path_id or None, body.known_ids, body.depth)
    )
    rt.bus.publish("passes.changed", item_id=item_id)  # the bank and passes refresh on it
    return out


@router.get("/paths-combine/preview")
async def combine_preview(rt: RT, ids: str = "") -> dict[str, Any]:
    """ids: comma-separated path ids."""
    with _Err(), rt.db.read() as c:
        return svc.combine_preview(c, [i for i in ids.split(",") if i])


class CombineIn(BaseModel):
    parent_ids: list[str] = Field(min_length=1, max_length=8)
    goal: str = Field(max_length=500)
    anchor_ids: list[int] = Field(default=[], max_length=8)
    known_ids: list[int] = Field(default=[], max_length=500)
    depth: Depth | None = None


@router.post("/paths-combine", status_code=201)
async def combine(body: CombineIn, rt: RT) -> dict[str, Any]:
    return await _build(
        rt, lambda c: svc.combine(c, body.parent_ids, body.goal, body.anchor_ids, body.known_ids, body.depth)
    )
