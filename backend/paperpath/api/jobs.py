"""Jobs, agent runs and the multiplexed SSE stream."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from paperpath.api.deps import DB, RT
from paperpath.jobs import queue

router = APIRouter(tags=["jobs"])
HEARTBEAT_S = 15


class JobIn(BaseModel):
    kind: Literal["path_build_spike"]  # API-startable kinds only
    payload: dict[str, Any] = {}


@router.post("/jobs", status_code=202)
async def create_job(body: JobIn, db: DB, rt: RT) -> dict[str, Any]:
    async with db.write() as c:
        jid = queue.enqueue(c, body.kind, body.payload)
    rt.bus.publish("job.status", job_id=jid, status="queued", kind=body.kind)
    rt.worker.notify()
    return {"id": jid, "status": "queued"}


@router.get("/jobs")
async def list_jobs(db: DB, limit: int = 50) -> list[dict[str, Any]]:
    with db.read() as c:
        return queue.list_jobs(c, min(limit, 200))


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, db: DB) -> dict[str, Any]:
    with db.read() as c:
        j = queue.get(c, job_id)
        if j is None:
            raise HTTPException(404, "no such job")
        j["events"] = queue.events(c, job_id)
    return j


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, rt: RT) -> dict[str, Any]:
    if not await rt.worker.cancel(job_id):
        raise HTTPException(409, "job is not queued or running")
    return {"id": job_id, "cancelling": True}


@router.get("/agent-runs")
async def agent_runs(db: DB, limit: int = 50, agent: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM agent_runs"
    params: list[Any] = []
    if agent:
        sql += " WHERE agent = ?"
        params.append(agent)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(min(limit, 200))
    with db.read() as c:
        cur = c.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


@router.get("/events")
async def events(request: Request, rt: RT) -> EventSourceResponse:
    async def gen() -> AsyncIterator[dict[str, Any]]:
        async with rt.bus.subscribe() as q:
            yield {"event": "hello", "data": json.dumps({"subscribers": rt.bus.subscriber_count})}
            while True:
                if await request.is_disconnected():
                    return
                try:
                    ev = await asyncio.wait_for(q.get(), 1.0)
                except TimeoutError:
                    continue
                yield {"event": ev["type"], "id": str(ev["seq"]), "data": json.dumps(ev)}

    return EventSourceResponse(gen(), ping=HEARTBEAT_S)
