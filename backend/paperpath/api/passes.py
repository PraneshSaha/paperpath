"""Primary papers, the five passes, the comparison table, the question bank (docs/phases/M7.md)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import experiments as exps
from paperpath.services import mechanisms as mech
from paperpath.services import pass_scores as scores_svc
from paperpath.services import passes as svc
from paperpath.services import reproduce as repro
from paperpath.services import research_items as items_svc
from paperpath.services import speed

router = APIRouter(tags=["passes"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.PassError) and e.missing:  # a structured detail: what Mark done still needs
            raise HTTPException(e.status, {"message": str(e), "missing": e.missing}) from None
        if isinstance(e, mech.MechanismError) and e.current is not None:  # "Replace your answers?"
            raise HTTPException(e.status, {"message": str(e), "current": e.current}) from None
        if isinstance(
            e,
            svc.PassError
            | items_svc.ItemError
            | scores_svc.ScoreError
            | mech.MechanismError
            | repro.ReproduceError,
        ):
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
    pid = out["path"]["id"] if out["path"] else None
    with rt.db.read() as c:
        out["scores"] = scores_svc.summaries(c, paper_id, pid)
        out["time"] = speed.paper_time(c, paper_id)  # how long each pass took (M15)
        out["pass4"] = _pass4(rt, c, paper_id, pid)
    out["grader"] = {"ok": scores_svc.grader_reason(rt) is None, "reason": scores_svc.grader_reason(rt)}
    return out


def _pass4(rt: Any, c: Any, paper_id: int, path_id: str | None) -> dict[str, Any]:
    """Pass 4's suggestions, its experiments (linked as pass 4's, then this paper's with no purpose) and,
    on a primary paper, whether code has run (M16 §16.3)."""
    from paperpath.services import steps

    home = Path(rt.settings.home)
    out: dict[str, Any] = {
        "suggestion": mech.latest_card(c, paper_id, path_id),
        "experiments": exps.linked(c, home, paper_id, "pass4") + exps.linked(c, home, paper_id, None),
        "model": {"ok": mech.model_reason(rt) is None, "reason": mech.model_reason(rt)},
    }
    if steps.is_primary(c, paper_id):
        out["code"] = svc.code_evidence(c, home, paper_id)
    return out


class AnswerIn(BaseModel):
    text: str = Field(max_length=svc.MAX_ANSWER)


@router.put("/papers/{paper_id}/passes/answers/{key}")
async def save_answer(
    paper_id: int, key: str, body: AnswerIn, rt: RT, path_id: str | None = None
) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.save_answer(c, paper_id, key, body.text)
            strip = svc.pass_strip(c, paper_id)
            score = scores_svc.summary(c, paper_id, int(key[1]), path_id)  # stale flips as you type (M14)
    return {"ok": True, "strip": strip, "score": score}


# ---- pass scores (M14) ----------------------------------------------------------------------------------
class ScoreIn(BaseModel):
    pass_no: int = Field(ge=1, le=5)
    path_id: str | None = Field(default=None, max_length=40)


@router.post("/papers/{paper_id}/passes/scores")
async def score_pass(paper_id: int, body: ScoreIn, rt: RT) -> dict[str, Any]:
    """Score again (or score a pass for the first time): reuse the running score, refuse when the answers
    haven't changed since the latest one, otherwise start one."""
    if reason := scores_svc.grader_reason(rt):
        raise HTTPException(409, reason)
    with _Err():
        return await scores_svc.launch(rt, paper_id, body.pass_no, body.path_id, again=True)


@router.get("/papers/{paper_id}/passes/scores")
async def list_scores(
    paper_id: int, rt: RT, pass_no: int | None = Query(default=None, ge=1, le=5), path_id: str | None = None
) -> dict[str, Any]:
    """A pass's scores, newest first; every pass's without `pass_no`."""
    with _Err(), rt.db.read() as c:
        return {"scores": [s for n in ([pass_no] if pass_no else [1, 2, 3, 4, 5])
                           for s in scores_svc.history(c, paper_id, n, path_id)]}  # fmt: skip


@router.get("/pass-scores/{score_id}")
async def get_score(score_id: str, rt: RT) -> dict[str, Any]:
    """One score's card, with the pass's trend (its last five done scores, §14.6)."""
    with _Err(), rt.db.read() as c:
        card = scores_svc.card(c, score_id)
        card["trend"] = scores_svc.trend(c, card["paper_id"], card["pass_no"], card["path_id"])
        return card


class DoneIn(BaseModel):
    done: bool


@router.put("/papers/{paper_id}/passes/{pass_no}/done")
async def set_done(paper_id: int, pass_no: int, body: DoneIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.set_done(c, Path(rt.settings.home), paper_id, pass_no, body.done)
            strip = svc.pass_strip(c, paper_id)
    rt.bus.publish("passes.changed", paper_id=paper_id)
    return {"strip": strip}


# ---- pass 4's suggested mechanisms (M16) ----------------------------------------------------------------
class SuggestIn(BaseModel):
    again: bool = False
    path_id: str | None = Field(default=None, max_length=40)


@router.post("/papers/{paper_id}/mechanisms")
async def suggest(paper_id: int, body: SuggestIn, rt: RT) -> dict[str, Any]:
    """Suggest mechanisms: reuse the running or matching suggestion, else start one (`again`: always)."""
    if reason := mech.model_reason(rt):
        raise HTTPException(409, reason)
    with _Err():
        return await mech.launch(rt, paper_id, body.path_id, again=body.again)


@router.get("/mechanisms/{suggestion_id}")
async def get_mechanisms(suggestion_id: str, rt: RT, path_id: str | None = None) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return mech.card(c, suggestion_id, path_id)


class ChooseIn(BaseModel):
    n: int | None  # None: Keep mine (writes nothing)
    replace: bool = False


@router.post("/mechanisms/{suggestion_id}/choose")
async def choose(suggestion_id: str, body: ChooseIn, rt: RT) -> dict[str, Any]:
    """Use this: the server writes the mechanism and the plan (never the result). 409 {current} when that
    would replace different text and `replace` isn't set."""
    with _Err():
        async with rt.db.write() as c:
            written = mech.choose(c, suggestion_id, body.n, replace=body.replace)
            paper_id = c.execute(
                "SELECT paper_id FROM mechanism_suggestions WHERE id = ?", (suggestion_id,)
            ).fetchone()[0]
            strip = svc.pass_strip(c, paper_id)
    rt.bus.publish("passes.changed", paper_id=paper_id)
    return {"answers": written, "strip": strip}


@router.post("/mechanisms/{suggestion_id}/stop")
async def stop_mechanisms(suggestion_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        await mech.stop(rt, suggestion_id)
    return {"ok": True}


# ---- the Reproduce goal (M16) -----------------------------------------------------------------------------
@router.get("/papers/{paper_id}/reproduce")
async def get_reproduce(paper_id: int, rt: RT, path_id: str | None = None) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return repro.view(c, Path(rt.settings.home), paper_id, path_id)


class ReproduceIn(BaseModel):
    status: Literal["active", "done"]
    note: str | None = Field(default=None, max_length=1000)


@router.put("/papers/{paper_id}/reproduce")
async def set_reproduce(paper_id: int, body: ReproduceIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            repro.set_status(c, paper_id, body.status, body.note)
    rt.bus.publish("steps.changed", paper_id=paper_id)
    return {"ok": True}


@router.delete("/papers/{paper_id}/reproduce")
async def delete_reproduce(paper_id: int, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            repro.remove(c, paper_id)
    rt.bus.publish("steps.changed", paper_id=paper_id)
    return {"ok": True}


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


class AnchorIn(BaseModel):
    """Where a reader question was selected: the 0-based page and the selection rects in PDF user space."""

    page: int = Field(ge=0)
    rects: list[list[float]] = Field(min_length=1, max_length=200)


class ItemIn(BaseModel):
    kind: Literal["question", "experiment"] = "question"
    text: str = Field(max_length=items_svc.MAX_TEXT)
    path_id: str | None = Field(default=None, max_length=40)
    source_paper_id: int | None = None
    source_key: str | None = Field(default=None, max_length=60)
    source_quote: str | None = Field(default=None, max_length=items_svc.MAX_TEXT)
    paper_ids: list[int] = Field(default=[], max_length=20)
    parent_finding_id: str | None = Field(default=None, max_length=40)  # "New question from this finding"
    # M13: pin it to the passage it was noted from (a new pin), or to a passage that already has questions
    anchor: AnchorIn | None = None
    annotation_id: str | None = Field(default=None, max_length=40)


@router.post("/research-items", status_code=201)
async def create_item(body: ItemIn, rt: RT) -> dict[str, Any]:
    from pathlib import Path

    from paperpath.ingest.pdf_text import PAGES
    from paperpath.jobs import queue
    from paperpath.services import annotations as ann
    from paperpath.services import library as lib

    fields = body.model_dump(exclude={"anchor", "annotation_id"})
    if body.anchor is not None and body.annotation_id is not None:
        raise HTTPException(400, "Send an anchor or an annotation_id, not both.")
    f: dict[str, Any] | None = None
    if body.anchor is not None:  # a new pin: the file checks and the page text come before the write
        if body.source_paper_id is None:
            raise HTTPException(400, "A question pinned to a passage needs its paper.")
        with rt.db.read() as c:
            f = lib.current_file(c, body.source_paper_id)
        if f is None or not Path(f["path"]).is_file():
            raise HTTPException(409, "This paper has no PDF to pin the question to.")
        if f["parse_status"] not in ("parsed", "parsing"):
            raise HTTPException(409, "Wait until the paper has been processed.")
        try:
            await asyncio.to_thread(PAGES.get, Path(f["path"]), body.anchor.page)
        except (IndexError, OSError) as e:
            raise HTTPException(
                422, "page out of range" if isinstance(e, IndexError) else "the PDF can't be read"
            ) from e
    try:
        with _Err():
            async with rt.db.write() as c:
                pin: str | None = None
                if body.anchor is not None and f is not None:
                    a = ann.create(
                        c, paper_id=int(f["paper_id"]), file=f, kind="question", page=body.anchor.page,
                        rects=body.anchor.rects, tag=None, color=None, note_md=None, now=queue.now(),
                    )  # fmt: skip
                    pin = a["id"]
                    fields["source_quote"] = a["quote"]  # the resolved text, not the browser's
                    fields["source_key"] = f"rd:{body.anchor.page + 1}"
                elif body.annotation_id is not None:  # "Add another question" on a marked passage
                    got = ann.get(c, body.annotation_id)
                    if got is None or got["kind"] != "question" or got["paper_id"] != body.source_paper_id:
                        raise HTTPException(400, "That passage isn't a question mark on this paper.")
                    pin = got["id"]
                    fields["source_quote"] = got["quote"]
                    fields["source_key"] = f"rd:{(got['page'] or 0) + 1}"
                iid = items_svc.create(c, **fields, annotation_id=pin)
    except ann.AnnotationError as e:
        raise HTTPException(422, str(e)) from e
    if pin is not None:
        rt.bus.publish("annotations.changed", paper_id=body.source_paper_id)
    return {"id": iid}


def _pinned_paper(rt: Any, item_id: str) -> int | None:
    with rt.db.read() as c:
        return items_svc.pin_paper(c, item_id)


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
    if (pid := _pinned_paper(rt, item_id)) is not None:  # its mark's count or tick may change (M13)
        rt.bus.publish("annotations.changed", paper_id=pid)
    return {"ok": True}


@router.delete("/research-items/{item_id}")
async def delete_item(item_id: str, rt: RT) -> dict[str, Any]:
    from paperpath.services import answers

    await answers.cancel(rt, item_id)  # its Find answers search stops first
    pid = _pinned_paper(rt, item_id)
    with _Err():
        async with rt.db.write() as c:
            items_svc.delete(c, item_id)
    if pid is not None:
        rt.bus.publish("annotations.changed", paper_id=pid)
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
