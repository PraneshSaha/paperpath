"""Primary papers, the five passes, the comparison table, the question bank (docs/phases/M7.md)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import passes as svc
from paperpath.services import research_items as items_svc

router = APIRouter(tags=["passes"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.PassError | items_svc.ItemError):
            raise HTTPException(e.status, str(e)) from None


def _model(rt: Any) -> dict[str, Any]:
    from paperpath.api.paths import _availability

    return _availability(rt)


async def _queue_dims(rt: Any, path_id: str, *, more: bool = False) -> str | None:
    """Propose pass 2's dimensions if the path needs them (never on a suggestion alone: callers are an
    explicit mark, "Accept all", opening Passes or the comparison, or "Propose more")."""
    async with rt.db.write() as c:
        jid = svc.queue_dimensions(c, path_id, model=_model(rt), more=more)
    if jid:
        rt.bus.publish("job.status", job_id=jid, status="queued", kind="pass_dimensions")
        rt.worker.notify()
    rt.bus.publish("passes.changed", path_id=path_id)
    return jid


# ---- primary ------------------------------------------------------------------------------------------
class PrimaryIn(BaseModel):
    value: bool | None  # True = primary, False = unmark / dismiss, None = clear my choice


@router.put("/paths/{path_id}/primary/{paper_id}")
async def set_primary(path_id: str, paper_id: int, body: PrimaryIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            state = svc.set_primary(c, path_id, paper_id, body.value)
    if body.value:
        await _queue_dims(rt, path_id)
    rt.bus.publish("path.changed", path_id=path_id)
    return {"state": state}


@router.post("/paths/{path_id}/primary/accept-all")
async def accept_all(path_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            picked = svc.accept_suggestions(c, path_id)
    if picked:
        await _queue_dims(rt, path_id)
    rt.bus.publish("path.changed", path_id=path_id)
    return {"marked": picked}


# ---- dimensions and the comparison ----------------------------------------------------------------------
@router.get("/paths/{path_id}/dimensions")
async def get_dimensions(path_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        p = svc._path(c, path_id)
        return {**svc.dimensions(c, path_id), "status": p["dims_status"], "error": p["dims_error"]}


class DimIn(BaseModel):
    name: str = Field(max_length=200)
    question: str = Field(default="", max_length=1000)


@router.post("/paths/{path_id}/dimensions", status_code=201)
async def add_dimension(path_id: str, body: DimIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            did = svc.add_dimension(c, path_id, body.name, body.question)
    rt.bus.publish("passes.changed", path_id=path_id)
    return {"id": did}


@router.put("/paths/{path_id}/dimensions/{dim_id}")
async def update_dimension(path_id: str, dim_id: str, body: DimIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.update_dimension(c, path_id, dim_id, body.name, body.question)
    rt.bus.publish("passes.changed", path_id=path_id)
    return {"ok": True}


@router.delete("/paths/{path_id}/dimensions/{dim_id}")
async def remove_dimension(path_id: str, dim_id: str, rt: RT) -> dict[str, Any]:
    """Removes the dimension; the learner's answers to it are kept."""
    with _Err():
        async with rt.db.write() as c:
            svc.remove_dimension(c, path_id, dim_id)
    rt.bus.publish("passes.changed", path_id=path_id)
    return {"ok": True}


@router.post("/paths/{path_id}/dimensions/{dim_id}/keep")
async def keep_dimension(path_id: str, dim_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.keep_suggestion(c, path_id, dim_id)
    rt.bus.publish("passes.changed", path_id=path_id)
    return {"ok": True}


class ProposeIn(BaseModel):
    more: bool = True


@router.post("/paths/{path_id}/dimensions/propose")
async def propose(path_id: str, body: ProposeIn, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc._path(c, path_id)
    av = _model(rt)
    if not av["ok"]:
        raise HTTPException(409, f"Proposing dimensions needs an AI model. {av['reason']}")
    return {"job_id": await _queue_dims(rt, path_id, more=body.more)}


@router.get("/paths/{path_id}/comparison")
async def comparison(path_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        has = svc.has_primary(c, path_id)
    if has:
        await _queue_dims(rt, path_id)  # first open of the table
    with _Err(), rt.db.read() as c:
        p = svc._path(c, path_id)
        return {**svc.comparison(c, path_id), "status": p["dims_status"], "error": p["dims_error"]}


# ---- one paper's passes ---------------------------------------------------------------------------------
@router.get("/papers/{paper_id}/passes")
async def paper_passes(paper_id: int, rt: RT, path_id: str | None = None) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
            raise HTTPException(404, "That paper isn't in the library.")
        out = svc.paper_passes(c, paper_id, path_id)
    if out["path"] is not None and not out["dimensions"] and out["path"]["dims_status"] is None:
        await _queue_dims(rt, out["path"]["id"])  # first open of Passes on this path
        with rt.db.read() as c:
            out = svc.paper_passes(c, paper_id, out["path"]["id"])
    return out


class AnswerIn(BaseModel):
    text: str = Field(max_length=svc.MAX_ANSWER)


@router.put("/papers/{paper_id}/passes/answers/{key}")
async def save_answer(paper_id: int, key: str, body: AnswerIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.save_answer(c, paper_id, key, body.text)
            strip = svc.pass_strip(c, paper_id)
    return {"ok": True, "strip": strip}


class DoneIn(BaseModel):
    done: bool


@router.put("/papers/{paper_id}/passes/{pass_no}/done")
async def set_done(paper_id: int, pass_no: int, body: DoneIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.set_done(c, paper_id, pass_no, body.done)
            strip = svc.pass_strip(c, paper_id)
    rt.bus.publish("passes.changed", paper_id=paper_id)
    return {"strip": strip}


@router.get("/papers/{paper_id}/notes.md")
async def notes_md(paper_id: int, rt: RT) -> Response:
    """The paper's notes and passes as Markdown, beside the annotated PDF."""
    from paperpath.services import prefs
    from paperpath.services.export import notes_markdown, slug

    with rt.db.read() as c:
        try:
            md = notes_markdown(
                c, paper_id, {t["id"]: t["name"] for t in prefs.get_pref(c, "reader_highlight_tags")}
            )
        except LookupError:
            raise HTTPException(404, "That paper isn't in the library.") from None
        title = c.execute("SELECT title FROM papers WHERE id = ?", (paper_id,)).fetchone()[0]
    name = f"{slug(title or 'paper')}.notes.md"
    return Response(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# ---- the question bank ----------------------------------------------------------------------------------
@router.get("/research-items")
async def list_items(
    rt: RT,
    stage: Literal["open", "exploring", "testing", "answered", "dropped"] | None = None,
    kind: Literal["question", "experiment"] | None = None,
    path_id: str | None = None,
    paper_id: int | None = None,
) -> dict[str, Any]:
    from paperpath.services import answers

    with rt.db.read() as c:
        all_items = items_svc.items(c, kind=kind, path_id=path_id, paper_id=paper_id)
        found = answers.summary(c, [i["id"] for i in all_items])
        for i in all_items:  # Find answers on the card (M12 §12.4)
            i["answers"] = found.get(i["id"])
        paths = [{"id": r[0], "title": r[1]} for r in c.execute(
            "SELECT DISTINCT pa.id, pa.title FROM research_items i JOIN paths pa ON pa.id = i.path_id ORDER BY pa.title")]  # fmt: skip
        # every live path, for the New question form: a new item can go to a path with nothing in the bank yet
        all_paths = [{"id": r[0], "title": r[1]} for r in c.execute(
            "SELECT id, title FROM paths WHERE archived_at IS NULL AND title IS NOT NULL ORDER BY COALESCE(updated_at, created_at) DESC")]  # fmt: skip
    counts = {s: sum(1 for i in all_items if i["stage"] == s) for s in items_svc.STAGES}
    shown = [i for i in all_items if stage is None or i["stage"] == stage]
    return {
        "items": shown,
        "counts": {"all": len(all_items), **counts},
        "paths": paths,
        "all_paths": all_paths,
    }


class ItemIn(BaseModel):
    kind: Literal["question", "experiment"] = "question"
    text: str = Field(max_length=items_svc.MAX_TEXT)
    path_id: str | None = Field(default=None, max_length=40)
    source_paper_id: int | None = None
    source_key: str | None = Field(default=None, max_length=60)
    source_quote: str | None = Field(default=None, max_length=items_svc.MAX_TEXT)
    paper_ids: list[int] = Field(default=[], max_length=20)
    parent_finding_id: str | None = Field(default=None, max_length=40)  # "New question from this finding"


@router.post("/research-items", status_code=201)
async def create_item(body: ItemIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            iid = items_svc.create(c, **body.model_dump())
    return {"id": iid}


class ItemPatch(BaseModel):
    text: str | None = Field(default=None, max_length=items_svc.MAX_TEXT)
    status: Literal["open", "answered", "dropped"] | None = None  # the learner's mark; the stage is derived
    kind: Literal["question", "experiment"] | None = None
    notes: str | None = Field(default=None, max_length=20_000)


@router.get("/research-items/{item_id}")
async def get_item(item_id: str, rt: RT) -> dict[str, Any]:
    from paperpath.services import answers

    with _Err(), rt.db.read() as c:
        it = items_svc.item(c, item_id)
        it["answers"] = answers.summary(c, [item_id]).get(item_id)
        return it


@router.patch("/research-items/{item_id}")
async def update_item(item_id: str, body: ItemPatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            items_svc.update(c, item_id, **body.model_dump())
    return {"ok": True}


@router.delete("/research-items/{item_id}")
async def delete_item(item_id: str, rt: RT) -> dict[str, Any]:
    from paperpath.services import answers

    await answers.cancel(rt, item_id)  # its Find answers search stops first
    with _Err():
        async with rt.db.write() as c:
            items_svc.delete(c, item_id)
    return {"ok": True}


@router.put("/research-items/{item_id}/papers/{paper_id}")
async def link_paper(item_id: str, paper_id: int, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            items_svc.link_paper(c, item_id, paper_id)
    return {"ok": True}


@router.delete("/research-items/{item_id}/papers/{paper_id}")
async def unlink_paper(item_id: str, paper_id: int, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            items_svc.unlink_paper(c, item_id, paper_id)
    return {"ok": True}


@router.post("/open-problems/{problem_id}/to-bank")
async def open_problem_to_bank(problem_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            iid = items_svc.from_open_problem(c, problem_id)
    return {"id": iid}
