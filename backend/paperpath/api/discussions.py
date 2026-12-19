"""Your research agents and group discussions (docs/phases/M10.md §10.2)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import agents as ag
from paperpath.services import discussions as svc
from paperpath.services import prefs

router = APIRouter(tags=["discussions"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.DiscussionError | ag.AgentError):
            raise HTTPException(e.status, str(e)) from None


def _agents_changed(rt: Any) -> None:
    rt.bus.publish("agents.changed")


def _changed(rt: Any, did: str) -> None:
    rt.bus.publish("discussion.changed", discussion_id=did, running=did in svc.service(rt).running())


# ---- your agents -----------------------------------------------------------------------------------
class AgentBody(BaseModel):
    name: str | None = Field(default=None, max_length=ag.MAX_NAME)
    speciality: str | None = Field(default=None, max_length=ag.MAX_SPECIALITY)
    provider_id: str | None = Field(default=None, max_length=100)
    tools: list[str] | None = Field(default=None, max_length=len(ag.TOOL_GROUPS))
    color: int | None = None


@router.get("/agents/mine")
async def my_agents(rt: RT) -> dict[str, Any]:
    with rt.db.read() as c:
        return {"agents": ag.listing(c), "token_cap": prefs.get_pref(c, "discussion_token_cap")}


@router.get("/agents/tools")
async def tool_groups(rt: RT) -> dict[str, Any]:
    """The tool groups an agent may be given, what each reaches and writes, and who runs web search."""
    from paperpath.agents.web_search import searcher

    s = searcher(rt.factory, "reader_web_search", lambda x: x, whose="the Ask provider", reply="")
    return {
        "groups": ag.groups_info(),
        "web_search": {"available": s.run is not None, "provider": s.provider, "reason": s.reason},
    }


@router.post("/agents/mine")
async def new_agent(body: AgentBody, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            a = ag.create(c, body.model_dump(exclude_unset=True))
    _agents_changed(rt)
    return a


@router.patch("/agents/mine/{agent_id}")
async def edit_agent(agent_id: str, body: AgentBody, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            a = ag.update(c, agent_id, body.model_dump(exclude_unset=True))
    _agents_changed(rt)
    return a


@router.delete("/agents/mine/{agent_id}")
async def delete_agent(agent_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            ag.delete(c, agent_id)
    _agents_changed(rt)
    return {"ok": True}


# ---- discussions -----------------------------------------------------------------------------------
class NewDiscussion(BaseModel):
    kind: Literal["experiment", "question", "journal"]
    member_ids: list[str] = Field(min_length=1, max_length=svc.MAX_MEMBERS)
    experiment_id: str | None = Field(default=None, max_length=60)
    item_id: str | None = Field(default=None, max_length=60)
    range_from: str | None = Field(default=None, max_length=10)
    range_to: str | None = Field(default=None, max_length=10)
    title: str | None = Field(default=None, max_length=200)
    message: str | None = Field(default=None, max_length=20_000)
    rounds: int = Field(default=1, ge=1, le=svc.MAX_ROUNDS)
    preset: Literal["look_back"] | None = None


@router.get("/discussions")
async def list_discussions(
    rt: RT,
    experiment_id: str | None = None,
    item_id: str | None = None,
    paper_id: int | None = None,
    kind: Literal["experiment", "question", "journal"] | None = None,
) -> dict[str, Any]:
    running = svc.service(rt).running()
    with rt.db.read() as c:
        items = svc.listing(c, experiment_id=experiment_id, item_id=item_id, paper_id=paper_id, kind=kind)
    for d in items:
        d["running"] = d["id"] in running
    return {"discussions": items}


@router.get("/discussions/defaults")
async def defaults(rt: RT) -> dict[str, Any]:
    """What the Discuss drawer starts with: Skeptic and Methodologist, the last 7 days, the cap."""
    a, b = svc.default_range()
    with rt.db.read() as c:
        live = {x["id"] for x in ag.listing(c)}
        cap = prefs.get_pref(c, "discussion_token_cap")
    return {"member_ids": [i for i in ("ag-skeptic", "ag-methodologist") if i in live],
            "range_from": a, "range_to": b, "token_cap": cap}  # fmt: skip


@router.post("/discussions")
async def new_discussion(body: NewDiscussion, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            did = svc.create(c, **body.model_dump(exclude={"message", "rounds"}))
        rt.bus.publish("discussion.changed", discussion_id=did, running=False)
        out: dict[str, Any] = {"id": did}
        if body.message and body.message.strip():
            out["posted"] = await svc.service(rt).post(did, body.message, body.rounds)
        elif body.preset == "look_back":  # the Reviewer opens with its first question
            with rt.db.read() as c:
                reviewer = svc.members(c, did)[0]
            await svc.service(rt).say(did, None, reviewer)
    return out


@router.get("/discussions/{did}")
async def get_discussion(did: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        d = svc.view(c, did)
    d["running"] = did in svc.service(rt).running()
    return d


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@router.patch("/discussions/{did}")
async def rename(did: str, body: Rename, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.rename(c, did, body.title)
    _changed(rt, did)
    return {"ok": True}


@router.delete("/discussions/{did}")
async def delete(did: str, rt: RT) -> dict[str, Any]:
    with _Err():
        await svc.service(rt).stop(did)
        async with rt.db.write() as c:
            svc.delete(c, did)
    _changed(rt, did)
    return {"ok": True}


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    rounds: int = Field(default=1, ge=1, le=svc.MAX_ROUNDS)


@router.post("/discussions/{did}/messages")
async def post_message(did: str, body: Message, rt: RT) -> dict[str, Any]:
    with _Err():
        return await svc.service(rt).post(did, body.text, body.rounds)


@router.post("/discussions/{did}/stop")
async def stop(did: str, rt: RT) -> dict[str, Any]:
    with _Err():
        with rt.db.read() as c:
            svc._disc(c, did)
        return {"stopped": await svc.service(rt).stop(did)}


class Ids(BaseModel):
    ids: list[str] = Field(max_length=svc.MAX_MEMBERS)


@router.put("/discussions/{did}/members")
async def set_members(did: str, body: Ids, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.set_members(c, did, body.ids)
    _changed(rt, did)
    return {"ok": True}


class PaperIds(BaseModel):
    ids: list[int] = Field(max_length=40)


@router.put("/discussions/{did}/papers")
async def set_papers(did: str, body: PaperIds, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.set_papers(c, did, body.ids)
    _changed(rt, did)
    return {"ok": True}


class ToJournal(BaseModel):
    text: str | None = Field(default=None, max_length=50_000)


def _journal_changed(rt: Any, did: str) -> None:
    with rt.db.read() as c:
        eid = svc._disc(c, did)["experiment_id"]
    rt.bus.publish("journal.changed", experiment_id=eid)


@router.post("/discussions/{did}/turns/{tid}/to-journal")
async def turn_to_journal(did: str, tid: str, rt: RT, body: ToJournal | None = None) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            if svc.turn(c, tid)["id"] not in {t["id"] for t in svc.turns(c, did)}:
                raise svc.DiscussionError("That turn isn't in this discussion.", 404)
            jid = svc.to_journal(c, did, turn_id=tid, text=body.text if body else None)
        _journal_changed(rt, did)
    return {"id": jid}


@router.post("/discussions/{did}/summary")
async def summary(did: str, rt: RT) -> dict[str, Any]:
    with _Err():
        return {"text": await svc.service(rt).summary(did)}


class SaveSummary(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)


@router.post("/discussions/{did}/summary/save")
async def save_summary(did: str, body: SaveSummary, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            jid = svc.to_journal(c, did, text=body.text)
        _journal_changed(rt, did)
    return {"id": jid}
