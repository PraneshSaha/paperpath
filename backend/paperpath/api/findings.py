"""Findings (docs/phases/M11.md §11.3): the learner's answers to questions, with their own verdict."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import findings as svc

router = APIRouter(tags=["findings"])

Verdict = Literal["supported", "refuted", "mixed", "inconclusive"]


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.FindingError):
            raise HTTPException(e.status, str(e)) from None


def _changed(rt: Any, experiment_id: str | None = None) -> None:
    # the question's stage and the journal timeline both change
    rt.bus.publish("journal.changed", experiment_id=experiment_id)
    rt.bus.publish("passes.changed")


class FindingIn(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=svc.MAX_ITEMS)
    verdict: Verdict  # required: the learner sets it, never a default
    body: str = Field(min_length=1, max_length=svc.MAX_BODY)
    answers: bool = False
    experiment_id: str | None = Field(default=None, max_length=40)
    run_id: str | None = Field(default=None, max_length=40)
    session_id: str | None = Field(default=None, max_length=40)
    paper_id: int | None = None
    metrics: dict[str, Any] | None = None
    drafted: bool = False


@router.post("/findings", status_code=201)
async def create(body: FindingIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            ids = svc.create(c, **body.model_dump())
    _changed(rt, body.experiment_id)
    return {"ids": ids}


class FindingPatch(BaseModel):
    verdict: Verdict | None = None
    answers: bool | None = None
    body: str | None = Field(default=None, min_length=1, max_length=svc.MAX_BODY)


@router.patch("/findings/{fid}")
async def update(fid: str, body: FindingPatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.update(c, fid, **body.model_dump())
    _changed(rt)
    return {"ok": True}


@router.delete("/findings/{fid}")
async def delete(fid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.delete(c, fid)
    _changed(rt)
    return {"ok": True}


class DraftIn(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=svc.MAX_ITEMS)


@router.post("/runs/{rid}/draft-finding")
async def draft_finding(rid: str, body: DraftIn, rt: RT) -> dict[str, Any]:
    """A draft of a finding's words from one finished run (§11.3). Text only: it writes nothing, and never
    suggests a verdict."""
    from pathlib import Path

    from paperpath.agents.deps import BaseDeps, Input
    from paperpath.services import agent_runs

    with _Err(), rt.db.read() as c:
        ctx = svc.draft_context(c, Path(rt.settings.home), rid, body.item_ids)
    deps = BaseDeps(input=Input(context=ctx), services=rt)  # type: ignore[call-arg]
    deps.learner.name = "the learner"
    try:
        async with agent_runs.slots(rt):
            fr = await rt.factory.run("finding_draft", deps)
    except Exception as e:
        raise HTTPException(502, agent_runs.error_message(e)) from None
    return {"text": str(fr.output).strip()}
