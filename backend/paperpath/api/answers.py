"""Find answers (docs/phases/M12.md §12.4): papers that may already answer a question."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from paperpath.api.deps import RT
from paperpath.services import answers as svc

router = APIRouter(tags=["answers"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.AnswerError):
            raise HTTPException(e.status, str(e)) from None


class SearchIn(BaseModel):
    wider: bool = False  # Search more widely: add the topic search to the list you have


@router.post("/research-items/{item_id}/answers/search", status_code=202)
async def search(item_id: str, rt: RT, body: SearchIn | None = None) -> dict[str, Any]:
    with _Err():
        await svc.launch(rt, item_id, "wider" if body and body.wider else "search")
    return {"ok": True}


@router.post("/research-items/{item_id}/answers/rank", status_code=202)
async def rank(item_id: str, rt: RT) -> dict[str, Any]:
    """Retry ranking: the AI screen only, for the papers it hasn't ranked."""
    with _Err():
        await svc.launch(rt, item_id, "rank")
    return {"ok": True}


@router.get("/research-items/{item_id}/answers")
async def get(item_id: str, rt: RT, include_dismissed: bool = False) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return svc.get(c, item_id, include_dismissed=include_dismissed)


class CandidatePatch(BaseModel):
    dismissed: bool


@router.patch("/answer-candidates/{cid}")
async def patch(cid: str, body: CandidatePatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            iid = svc.dismiss(c, cid, body.dismissed)
    rt.bus.publish("answers.changed", item_id=iid, status="dismissed")
    return {"ok": True}


@router.post("/answer-candidates/{cid}/read")
async def read(cid: str, rt: RT) -> dict[str, Any]:
    """Read now: in the library (its PDF fetched when there's a source), not yet linked to the question."""
    with _Err():
        out = await svc.read_now(rt, cid)
    rt.bus.publish("passes.changed")  # the board's "in your library" marks
    return {"paper_id": out["paper_id"], "job_id": out["job_id"]}
