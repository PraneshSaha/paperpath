"""Paths: build, read, draft edits, finalise, list, concepts (docs/phases/M3.md W4)."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import DB, RT
from paperpath.jobs import queue
from paperpath.pathbuilder.pipeline import BuildOptions
from paperpath.services import experiments as exps
from paperpath.services import focus, streak
from paperpath.services import paths as svc

router = APIRouter(tags=["paths"])

SUBSCRIPTION_KINDS = ("claude_code", "codex")


def _err(e: svc.PathError) -> HTTPException:
    return HTTPException(e.status, str(e))


def _changed(rt: Any, path_id: str) -> None:
    rt.bus.publish("path.changed", path_id=path_id)


# ---- availability ---------------------------------------------------------------------------------
def _availability(rt: Any) -> dict[str, Any]:
    from paperpath.llm.registry import ProviderError

    try:
        cfg = rt.router.resolve("path_builder")
    except ProviderError as e:
        return {"ok": False, "reason": str(e)}
    return {
        "ok": True,
        "provider_id": cfg.id,
        "provider": cfg.name,
        "model": cfg.model,
        "subscription": cfg.kind in SUBSCRIPTION_KINDS,
    }


@router.get("/paths/availability")
async def availability(rt: RT) -> dict[str, Any]:
    return _availability(rt)


# ---- build ----------------------------------------------------------------------------------------
class NewPathIn(BaseModel):
    kind: Literal["topic", "papers", "folder"] = "topic"
    topic: str = Field(default="", max_length=500)
    paper_ids: list[int] = Field(default=[], max_length=50)
    file_ids: list[int] = Field(default=[], max_length=50)
    folder: str = ""
    recursive: bool = True
    watch: bool = False
    depth: Literal["overview", "standard", "deep"] = "standard"
    branches: bool = True
    frontier_months: Literal[12, 24, 36] = 24
    recency: Literal["classics", "balanced", "recent"] = "balanced"
    from_year: int | None = Field(default=None, ge=1900, le=2100)
    keep_foundations: bool = True
    shape: Literal["auto", "story", "map"] = "auto"


async def _import_folder(body: NewPathIn, db: Any, rt: Any) -> list[int]:
    from paperpath.api import library as lib_api
    from paperpath.services import library as lib

    folder = lib_api._user_path(body.folder)
    if not folder.is_dir():
        raise HTTPException(422, f"That isn't a folder: {folder}")
    pdfs = lib_api._pdfs_in(folder, body.recursive)
    if not pdfs:
        raise HTTPException(422, f"No PDFs in {folder}.")
    if len(pdfs) > 50:
        raise HTTPException(
            422, f"{len(pdfs)} PDFs is too many anchors for one path (limit 50). Pick a smaller folder."
        )
    results = []
    for t in pdfs:
        try:
            staged = await asyncio.to_thread(lib.stage_copy, rt.settings, t)
            async with db.write() as c:
                results.append(lib.adopt_staged(c, rt.settings, staged, display_name=t.name, source="import"))
        except (lib.LibraryError, OSError):
            continue
    await lib_api._enqueue_parse(db, rt, results)  # queued before the build, so they're identified first
    if body.watch:
        async with db.write() as c:
            if not c.execute("SELECT 1 FROM watched_folders WHERE path = ?", (str(folder),)).fetchone():
                c.execute(
                    "INSERT INTO watched_folders(id, path, is_recursive, is_enabled) VALUES (?,?,?,1)",
                    (f"wf-{os.urandom(5).hex()}", str(folder), int(body.recursive)),
                )
        if "watcher" in rt.parts:
            await rt.parts["watcher"].refresh()
    return [r.file_id for r in results]


async def _enqueue_build(db: Any, rt: Any, path_id: str) -> str:
    """Queue the path's build, labelled with the provider and model that will run it."""
    av = _availability(rt)
    label = (f"{av['provider']} · {av['model']}" if av.get("model") else av["provider"]) if av["ok"] else None
    async with db.write() as c:
        jid = queue.enqueue(c, "path_build", {"path_id": path_id})
        svc.set_build_job(c, path_id, jid, label)
    rt.bus.publish("job.status", job_id=jid, status="queued", kind="path_build")
    rt.bus.publish("path.status", path_id=path_id, status="queued")
    rt.worker.notify()
    return jid


@router.post("/paths", status_code=201)
async def create(body: NewPathIn, db: DB, rt: RT) -> dict[str, Any]:
    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"The path builder needs an AI model. {av['reason']}")
    if body.kind == "topic" and not body.topic.strip():
        raise HTTPException(422, "Type a topic or a question.")
    if body.kind == "papers" and not (body.paper_ids or body.file_ids):
        raise HTTPException(422, "Pick at least one paper.")
    file_ids = list(body.file_ids)
    if body.kind == "folder":
        if not body.folder.strip():
            raise HTTPException(422, "Type a folder path.")
        file_ids += await _import_folder(body, db, rt)
        if not file_ids:
            raise HTTPException(422, "None of the PDFs in that folder could be imported.")
    if body.paper_ids:
        with db.read() as c:
            q = ",".join("?" * len(body.paper_ids))
            found = {r[0] for r in c.execute(f"SELECT id FROM papers WHERE id IN ({q})", body.paper_ids)}
        if missing := [p for p in body.paper_ids if p not in found]:
            raise HTTPException(422, f"Unknown papers: {missing}")
    opts = BuildOptions(
        kind=body.kind,
        topic=body.topic.strip(),
        paper_ids=body.paper_ids,
        file_ids=file_ids,
        folder=body.folder.strip(),
        depth=body.depth,
        branches=body.branches,
        frontier_months=body.frontier_months,
        recency=body.recency,
        from_year=body.from_year,
        keep_foundations=body.keep_foundations,
        shape=body.shape,
    )
    async with db.write() as c:
        pid = svc.create_path(c, opts)
    jid = await _enqueue_build(db, rt, pid)
    return {"id": pid, "job_id": jid}


async def create_child(
    rt: Any,
    parent_id: str,
    opts: BuildOptions,
    kind: str,
    *,
    title: str | None = None,
    seed_paper_id: int | None = None,
    recheck: Callable[[sqlite3.Connection], None] | None = None,
    after: Callable[[sqlite3.Connection, str], None] | None = None,
) -> tuple[str, str]:
    """A child path of `parent_id` (Extend, Expand), in one write transaction: `recheck` re-runs the checks
    made before it (it raises to refuse), then the row, its link to the parent and the kind's `after`
    update. Then its build is queued and the parent page told. → (path id, job id)."""
    async with rt.db.write() as c:
        if recheck is not None:
            recheck(c)
        pid = svc.create_path(c, opts, title=title)
        c.execute(
            "UPDATE paths SET parent_path_id = ?, extension_kind = ?, seed_paper_id = ? WHERE id = ?",
            (parent_id, kind, seed_paper_id, pid),
        )
        if after is not None:
            after(c, pid)
    jid = await _enqueue_build(rt.db, rt, pid)
    _changed(rt, parent_id)
    return pid, jid


@router.post("/paths/{path_id}/retry")
async def retry(path_id: str, db: DB, rt: RT, fresh: bool = False) -> dict[str, Any]:
    """Re-run a failed build (saved model results are reused), or rebuild from scratch with `fresh`."""
    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"The path builder needs an AI model. {av['reason']}")
    try:
        async with db.write() as c:
            (svc.rebuild_fresh if fresh else svc.retry_path)(c, path_id)
    except svc.PathError as e:
        raise _err(e) from None
    return {"id": path_id, "job_id": await _enqueue_build(db, rt, path_id)}


# ---- read -----------------------------------------------------------------------------------------
@router.get("/paths")
async def list_paths(db: DB, status: Literal["all", "active", "draft", "archived"] = "all") -> dict[str, Any]:
    with db.read() as c:
        return {"items": svc.list_paths(c, status), "counts": svc.counts(c)}


@router.get("/paths/{path_id}")
async def get_path(path_id: str, db: DB) -> dict[str, Any]:
    try:
        with db.read() as c:
            return svc.get_path(c, path_id)
    except svc.PathError as e:
        raise _err(e) from None


@router.get("/paths/{path_id}/experiments")
async def path_experiments(path_id: str, db: DB) -> dict[str, Any]:
    """Experiments on this path: counts, done per week, and each paper's experiments (M15 §15.7)."""
    with db.read() as c:
        if c.execute("SELECT 1 FROM paths WHERE id = ?", (path_id,)).fetchone() is None:
            raise HTTPException(404, "That path doesn't exist.")
        return exps.per_path(c, path_id=path_id)


@router.get("/paths/{path_id}/candidates")
async def candidates(path_id: str, db: DB, q: str = "", limit: int = 20) -> list[dict[str, Any]]:
    """Papers you could add: the build's candidate pool first, then your library."""
    like = f"%{q.strip()}%"
    with db.read() as c:
        on_path = {r[0] for r in c.execute("SELECT paper_id FROM path_nodes WHERE path_id = ?", (path_id,))}
        pool = [
            {
                "paper_id": r[0],
                "title": r[1],
                "year": r[2],
                "score": r[3],
                "reason": r[4] or "",
                "from": "pool",
            }
            for r in c.execute(
                "SELECT p.id, p.title, p.year, cp.score, cp.reason FROM candidate_pool cp JOIN papers p ON p.id = cp.paper_id "
                "WHERE cp.path_id = ? AND cp.is_selected = 0 AND p.title LIKE ? ORDER BY cp.score DESC LIMIT ?",
                (path_id, like, limit),
            )
        ]
        seen = {x["paper_id"] for x in pool} | on_path
        lib = [
            {"paper_id": r[0], "title": r[1], "year": r[2], "score": None, "reason": "", "from": "library"}
            for r in c.execute(
                "SELECT id, title, year FROM papers WHERE is_in_library = 1 AND title LIKE ? ORDER BY title LIMIT ?",
                (like, limit),
            )
            if r[0] not in seen
        ]
    return (pool + lib)[:limit]


# ---- draft edits ----------------------------------------------------------------------------------
class AddIn(BaseModel):
    paper_id: int | None = None
    ident: str = Field(default="", max_length=200, description="an arXiv id or a DOI")


ARXIV = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.I)
DOI = re.compile(r"^(?:doi:|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)$", re.I)


async def _resolve_ident(ident: str, db: Any, rt: Any) -> int:
    """An arXiv id or DOI → a papers row (from OpenAlex, with its references linked to known papers)."""
    from paperpath.ingest import resolver
    from paperpath.ingest.http import CacheStore, HttpError, ScholarlyHttp, credentials_from_prefs
    from paperpath.ingest.openalex import BASE
    from paperpath.pathbuilder.source import SCHOLAR_SELECT, _oa_full

    s = ident.strip()
    if m := ARXIV.match(s):
        doi = f"10.48550/arxiv.{m.group(1)}"
    elif m := DOI.match(s):
        doi = m.group(1)
    else:
        raise HTTPException(422, "Type an arXiv id (e.g. 1504.08083) or a DOI (e.g. 10.1109/ICCV.2015.169).")
    from paperpath.pathbuilder import devworld

    s_ = rt.settings
    http: Any = (
        devworld.SyntheticOpenAlex()
        if devworld.enabled()
        else ScholarlyHttp(credentials_from_prefs(db), CacheStore(s_.db_path, s_.home / "cache" / "http"))
    )
    try:
        w = await http.get_json(f"{BASE}/works/doi:{doi}", {"select": SCHOLAR_SELECT})
    except HttpError as e:
        if e.status == 404:
            raise HTTPException(404, f"OpenAlex doesn't know {s}.") from None
        raise HTTPException(502, f"OpenAlex answered {e.status}. Try again in a minute.") from None
    finally:
        await http.aclose()
    rec = _oa_full(w)
    async with db.write() as c:
        pid = resolver.upsert(c, rec)
        if rec.references:
            q = ",".join("?" * len(rec.references))
            for (cited,) in c.execute(f"SELECT id FROM papers WHERE openalex_id IN ({q})", rec.references):
                resolver.add_citation(c, pid, cited)
    return pid


@router.post("/paths/{path_id}/nodes", status_code=201)
async def add_node(path_id: str, body: AddIn, db: DB, rt: RT) -> dict[str, Any]:
    pid = body.paper_id
    if pid is None:
        if not body.ident.strip():
            raise HTTPException(422, "Pick a paper, or type an arXiv id or DOI.")
        pid = await _resolve_ident(body.ident, db, rt)
    try:
        async with db.write() as c:
            nid = svc.add_paper(c, path_id, pid)
            focus.reattribute(c, [pid])  # primary here already (a re-added node): its slots get passes (M15)
    except svc.PathError as e:
        raise _err(e) from None
    _changed(rt, path_id)
    return {"node_id": nid, "paper_id": pid}


@router.delete("/paths/{path_id}/nodes/{node_id}", status_code=204)
async def remove_node(path_id: str, node_id: str, db: DB, rt: RT) -> None:
    try:
        async with db.write() as c:
            svc.remove_node(c, path_id, node_id)
    except svc.PathError as e:
        raise _err(e) from None
    _changed(rt, path_id)


class NodePatch(BaseModel):
    stage: int | None = Field(default=None, ge=0, le=50)
    implementability: Literal["full", "partial", "theory"] | None = None


@router.patch("/paths/{path_id}/nodes/{node_id}")
async def patch_node(path_id: str, node_id: str, body: NodePatch, db: DB, rt: RT) -> dict[str, Any]:
    try:
        async with db.write() as c:
            if body.implementability is not None:
                svc.set_impl(c, path_id, node_id, body.implementability)
            if body.stage is not None:
                svc.move_node(c, path_id, node_id, body.stage)
    except svc.PathError as e:
        raise _err(e) from None
    _changed(rt, path_id)
    return {"ok": True}


class StageIn(BaseModel):
    stage: int = Field(ge=0, le=50)


@router.post("/paths/{path_id}/regenerate-stage", status_code=202)
async def regenerate(path_id: str, body: StageIn, db: DB, rt: RT) -> dict[str, Any]:
    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"Regenerating a stage needs an AI model. {av['reason']}")
    with db.read() as c:
        try:
            p = svc.get_path(c, path_id, why_not_n=0)
        except svc.PathError as e:
            raise _err(e) from None
    if p["status"] != "draft":
        raise HTTPException(409, "Only a draft can be edited. Rebuild the path to change it.")
    async with db.write() as c:
        jid = queue.enqueue(c, "path_regenerate_stage", {"path_id": path_id, "stage": body.stage})
    rt.bus.publish("job.status", job_id=jid, status="queued", kind="path_regenerate_stage")
    rt.worker.notify()
    return {"job_id": jid}


@router.post("/paths/{path_id}/finalise")
async def finalise(path_id: str, db: DB, rt: RT) -> dict[str, Any]:
    try:
        async with db.write() as c:
            fetch = svc.finalise(c, path_id)
            jobs = [queue.enqueue(c, "paper_fetch", {"paper_id": pid}) for pid in fetch]
            # build step 9, deferred until now (M6): the open problems, hidden until the Socratic stage
            from paperpath.services import open_problems

            if op_job := open_problems.queue_mining(c, path_id):
                jobs.append(op_job)
            streak.record(
                c, "path", streak.POINTS["path_finalised"], f"path:{path_id}:finalised", path_id=path_id
            )
    except svc.PathError as e:
        raise _err(e) from None
    for j in jobs:
        rt.bus.publish("job.status", job_id=j, status="queued", kind="paper_fetch")
    if jobs:
        rt.worker.notify()
    rt.bus.publish("path.status", path_id=path_id, status="active")
    _changed(rt, path_id)
    return {"status": "active", "downloads": len(fetch), "jobs": jobs}


class PathPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    archived: bool | None = None


@router.patch("/paths/{path_id}")
async def patch_path(path_id: str, body: PathPatch, db: DB, rt: RT) -> dict[str, Any]:
    try:
        async with db.write() as c:
            svc.update_path(c, path_id, title=body.title, archived=body.archived)
    except svc.PathError as e:
        raise _err(e) from None
    _changed(rt, path_id)
    return {"ok": True}


@router.delete("/paths/{path_id}", status_code=204)
async def delete_path(path_id: str, db: DB, rt: RT) -> None:
    try:
        async with db.write() as c:
            svc.delete_path(c, path_id)
    except svc.PathError as e:
        raise _err(e) from None
    _changed(rt, path_id)


# ---- concepts -------------------------------------------------------------------------------------
@router.get("/concepts/{concept_id}")
async def concept(concept_id: int, db: DB) -> dict[str, Any]:
    try:
        with db.read() as c:
            return svc.get_concept(c, concept_id)
    except svc.PathError as e:
        raise _err(e) from None


@router.get("/concepts")
async def concept_by_name(name: str, db: DB) -> dict[str, Any]:
    with db.read() as c:
        cid = svc.find_concept(c, name)
        if cid is None:
            raise HTTPException(404, f"No concept called “{name}” yet.")
        return svc.get_concept(c, cid)
