"""Ask (M2): Explain popovers, Ask threads, and run control. Answers stream on /api/events (qa.*)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import qa

router = APIRouter(tags=["qa"])


def _fail(e: qa.AskError) -> HTTPException:
    return HTTPException(e.status, str(e))


@router.get("/qa/availability")
async def availability(rt: RT) -> dict[str, Any]:
    """Whether Explain/Ask can run now, with which model, and whether it can read images."""
    return qa.service(rt).availability()


@router.post("/qa/ask", status_code=202)
async def ask(body: qa.AskIn, rt: RT) -> dict[str, Any]:
    try:
        return await qa.service(rt).start(body)
    except qa.AskError as e:
        raise _fail(e) from e


@router.post("/qa/runs/{run_id}/cancel")
async def cancel(run_id: str, rt: RT) -> dict[str, Any]:
    return {"cancelled": await qa.service(rt).cancel(run_id)}


@router.post("/qa/runs/{run_id}/to-thread")
async def to_thread(run_id: str, rt: RT) -> dict[str, Any]:
    try:
        return {"thread_id": await qa.service(rt).to_thread(run_id)}
    except qa.AskError as e:
        raise _fail(e) from e


@router.get("/papers/{paper_id}/threads")
async def list_threads(paper_id: int, rt: RT) -> list[dict[str, Any]]:
    return qa.service(rt).list_threads(paper_id)


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: str, rt: RT) -> dict[str, Any]:
    try:
        return await qa.service(rt).get_thread(thread_id)
    except qa.AskError as e:
        raise _fail(e) from e


class ThreadPatch(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@router.patch("/threads/{thread_id}")
async def rename_thread(thread_id: str, body: ThreadPatch, rt: RT) -> dict[str, Any]:
    try:
        await qa.service(rt).rename(thread_id, body.title)
    except qa.AskError as e:
        raise _fail(e) from e
    return {"ok": True}


@router.delete("/threads/{thread_id}", status_code=204)
async def delete_thread(thread_id: str, rt: RT) -> None:
    try:
        await qa.service(rt).delete_thread(thread_id)
    except qa.AskError as e:
        raise _fail(e) from e
