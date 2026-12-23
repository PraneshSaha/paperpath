"""Reader: PDF bytes, structure, citations, annotations, export, reading progress (docs/phases/M1.md W7).

File GETs live under /api/files/ so the browser can load them with `?t=` (PDF range requests and
images can't send headers). Everything else needs the header token, like the rest of the API.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from paperpath.api.deps import DB, RT
from paperpath.jobs import queue
from paperpath.services import annotations as ann
from paperpath.services import library as lib
from paperpath.services import prefs, steps, streak
from paperpath.services import quiz as qsvc

router = APIRouter(tags=["reader"])
MAX_IMAGE = 8 * 1024 * 1024


def _file(db: Any, fid: int) -> dict[str, Any]:
    with db.read() as c:
        f = lib.file_row(c, fid)
    if f is None:
        raise HTTPException(404, "no such file")
    return f


def _paper_file(db: Any, pid: int) -> dict[str, Any]:
    with db.read() as c:
        f = lib.current_file(c, pid)
    if f is None:
        raise HTTPException(404, "this paper has no PDF yet")
    return f


# ---- bootstrap --------------------------------------------------------------------------------------
@router.get("/papers/{paper_id}/reader")
async def reader_bootstrap(paper_id: int, db: DB) -> dict[str, Any]:
    """Everything the reader needs to open a paper, in one call."""
    with db.read() as c:
        p = c.execute(
            "SELECT id, title, year, authors_json, arxiv_id, doi, venue FROM papers WHERE id = ?", (paper_id,)
        ).fetchone()
        if p is None:
            raise HTTPException(404, "no such paper")
        f = lib.current_file(c, paper_id)
        rp = c.execute(
            "SELECT last_page, max_page, active_seconds, finished_at FROM reading_progress WHERE paper_id = ?",
            (paper_id,),
        ).fetchone()
        tags = prefs.get_pref(c, "reader_highlight_tags")
        theme = prefs.get_pref(c, "reader_theme")
        n_ann = c.execute(
            f"SELECT count(*) FROM annotations WHERE paper_id = ? AND {ann.NOT_PIN_SQL}", (paper_id,)
        ).fetchone()[0]
        nodes = [
            {"id": r[0], "path_id": r[1], "path_title": r[2], "status": r[3]}
            for r in c.execute(
                "SELECT n.id, n.path_id, pa.title, n.status FROM path_nodes n JOIN paths pa ON pa.id = n.path_id "
                "WHERE n.paper_id = ? AND pa.status = 'active' AND pa.archived_at IS NULL ORDER BY pa.updated_at DESC",
                (paper_id,),
            )
        ]
    return {
        "nodes": nodes,
        "paper": {
            "id": p[0],
            "title": p[1],
            "year": p[2],
            "authors": json.loads(p[3] or "[]")[:8],
            "arxiv_id": p[4],
            "doi": p[5],
            "venue": p[6],
        },
        "file": None
        if f is None
        else {
            "id": f["id"],
            "page_count": f["page_count"],
            "parse_status": f["parse_status"],
            "parse_error": f["parse_error"],
            "sha256": f["sha256"],
            "exists": Path(f["path"]).is_file(),
        },
        "progress": None
        if rp is None
        else {"last_page": rp[0], "max_page": rp[1], "active_seconds": rp[2] or 0, "finished": bool(rp[3])},
        "tags": tags,
        "theme": theme,
        "annotation_count": n_ann,
    }


@router.get("/files/{file_id}/pdf")
async def pdf_bytes(file_id: int, db: DB) -> FileResponse:
    f = _file(db, file_id)
    p = Path(f["path"])
    if not p.is_file():
        raise HTTPException(410, "the PDF isn't at its location any more (moved or deleted)")
    # Range requests are handled by FileResponse; pdf.js streams pages on demand.
    return FileResponse(
        p, media_type="application/pdf", headers={"Cache-Control": "private, max-age=0, must-revalidate"}
    )


@router.get("/papers/{paper_id}/sections")
async def sections(paper_id: int, db: DB) -> list[dict[str, Any]]:
    f = _paper_file(db, paper_id)
    with db.read() as c:
        return [
            {"id": r[0], "idx": r[1], "title": r[2], "level": r[3], "page": r[4], "page_end": r[5]}
            for r in c.execute(
                "SELECT id, idx, title, level, page_start, page_end FROM sections WHERE paper_file_id = ? ORDER BY idx",
                (f["id"],),
            )
        ]


# ---- citations ---------------------------------------------------------------------------------------
_CITE_CACHE: OrderedDict[tuple[str, float], dict[str, Any]] = OrderedDict()


def _compute_hits(path: Path) -> dict[str, Any]:
    from paperpath.ingest import bib_link, structure
    from paperpath.ingest.pdf_text import extract

    key = (str(path), path.stat().st_mtime)
    if key in _CITE_CACHE:
        _CITE_CACHE.move_to_end(key)
        return _CITE_CACHE[key]
    ex = extract(path)
    parsed = structure.analyse(ex)
    hits = bib_link.find_hits(ex, parsed.refs, parsed.entries)
    by_page: dict[int, list[dict[str, Any]]] = {}
    for h in hits:
        by_page.setdefault(h.page, []).append(
            {"rect": [round(v, 2) for v in h.rect], "entries": h.entries, "source": h.source}
        )
    out = {"hits": by_page, "titles": {e.idx: e.title_guess for e in parsed.entries}}
    _CITE_CACHE[key] = out
    while len(_CITE_CACHE) > 8:
        _CITE_CACHE.popitem(last=False)
    return out


def _paper_card(c: Any, pid: int | None) -> dict[str, Any] | None:
    if pid is None:
        return None
    r = c.execute(
        "SELECT id, title, year, citation_count, tldr, abstract, is_in_library, arxiv_id, oa_pdf_url, authors_json, venue "
        "FROM papers WHERE id = ?",
        (pid,),
    ).fetchone()
    if r is None:
        return None
    has_file = c.execute(
        "SELECT 1 FROM paper_files WHERE paper_id = ? AND parse_status <> 'missing'", (pid,)
    ).fetchone()
    return {
        "id": r[0],
        "title": r[1],
        "year": r[2],
        "citation_count": r[3],
        "tldr": r[4],
        "abstract": (r[5] or "")[:500] or None,
        "in_library": bool(r[6]),
        "has_file": bool(has_file),
        "open_access": bool(r[7] or r[8]),
        "authors": json.loads(r[9] or "[]")[:4],
        "venue": r[10],
    }


@router.get("/files/{file_id}/citations")
async def citations(file_id: int, db: DB) -> dict[str, Any]:
    """Clickable citation markers per page, and the bibliography entries they point to."""
    f = _file(db, file_id)
    if f["parse_status"] not in ("parsed",):
        return {"entries": [], "hits": {}}
    p = Path(f["path"])
    if not p.is_file():
        return {"entries": [], "hits": {}}
    computed = await asyncio.to_thread(_compute_hits, p)
    with db.read() as c:
        rows = c.execute(
            "SELECT id, marker, raw_text, resolved_paper_id, dest_page, dest_rect_json, confidence FROM bib_entries "
            "WHERE paper_file_id = ? ORDER BY rowid",
            (file_id,),
        ).fetchall()
        entries = []
        for eid, marker, raw, rid, page, rect, conf in rows:
            idx = int(eid.rsplit(":b", 1)[1])
            entries.append(
                {
                    "id": eid,
                    "idx": idx,
                    "marker": marker,
                    "raw": raw,
                    "title_guess": computed["titles"].get(idx, ""),
                    "page": page,
                    "rects": json.loads(rect or "[]"),
                    "confidence": conf,
                    "paper": _paper_card(c, rid),
                }
            )
    by_idx = {e["idx"]: e["id"] for e in entries}
    hits = {
        str(pg): [{**h, "entries": [by_idx[i] for i in h["entries"] if i in by_idx]} for h in hs]
        for pg, hs in computed["hits"].items()
    }
    return {"entries": entries, "hits": hits}


@router.post("/files/{file_id}/bib/{entry_id}/resolve")
async def resolve_entry(file_id: int, entry_id: str, db: DB, rt: RT) -> dict[str, Any]:
    """Look an unresolved reference up on OpenAlex (on click, not on hover: it's a network call)."""
    from rapidfuzz import fuzz

    from paperpath.ingest import resolver
    from paperpath.ingest.bib_link import guess_title
    from paperpath.ingest.http import (
        CacheStore,
        HttpError,
        ScholarlyHttp,
        credentials_from_prefs,
        unreachable_message,
    )
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.ingest.records import title_norm

    with db.read() as c:
        r = c.execute(
            "SELECT raw_text, resolved_paper_id FROM bib_entries WHERE id = ? AND paper_file_id = ?",
            (entry_id, file_id),
        ).fetchone()
        f = lib.file_row(c, file_id)
    if r is None or f is None:
        raise HTTPException(404, "no such reference")
    if r[1] is not None:
        with db.read() as c:
            return {"paper": _paper_card(c, r[1])}
    title = guess_title(re.sub(r"^\s*\[\d+\]\s*", "", r[0]))
    if len(title) < 8:
        raise HTTPException(422, "couldn't read a title from this reference")
    s = rt.settings
    http = ScholarlyHttp(
        credentials_from_prefs(db),
        CacheStore(s.db_path, s.home / "cache" / "http"),
        max_retries=2,
        max_rate_limit_retries=2,
    )
    try:
        found = await OpenAlex(http).search_title(title, limit=3)
    except (HttpError, OSError) as e:
        raise HTTPException(502, unreachable_message("OpenAlex", e)) from e
    finally:
        await http.aclose()
    best = max(
        found, key=lambda x: fuzz.token_set_ratio(title_norm(x.title), title_norm(title)), default=None
    )
    if best is None or fuzz.token_set_ratio(title_norm(best.title), title_norm(title)) < 88:
        return {"paper": None, "searched": title}
    async with db.write() as c:
        rid = resolver.upsert(c, best)
        c.execute(
            "UPDATE bib_entries SET resolved_paper_id = ?, confidence = ? WHERE id = ?", (rid, 0.9, entry_id)
        )
        if f["paper_id"] is not None:
            resolver.add_citation(c, int(f["paper_id"]), rid)
    with db.read() as c:
        return {"paper": _paper_card(c, rid)}


# ---- annotations ------------------------------------------------------------------------------------------
class AnnotationIn(BaseModel):
    kind: Literal["highlight", "note", "area"] = "highlight"  # thread pins come from /qa/ask
    page: int
    rects: list[list[float]] = Field(min_length=1, max_length=200)
    tag: str | None = None
    color: str | None = None
    note_md: str | None = Field(default=None, max_length=20000)


class AnnotationPatch(BaseModel):
    tag: str | None = None
    color: str | None = None
    note_md: str | None = Field(default=None, max_length=20000)


@router.get("/papers/{paper_id}/annotations")
async def list_annotations(paper_id: int, db: DB) -> list[dict[str, Any]]:
    with db.read() as c:
        return ann.list_for_paper(c, paper_id)


@router.post("/files/{file_id}/annotations", status_code=201)
async def create_annotation(file_id: int, body: AnnotationIn, db: DB, rt: RT) -> dict[str, Any]:
    f = _file(db, file_id)
    if f["paper_id"] is None:
        raise HTTPException(409, "this file isn't attached to a paper")
    if body.kind != "area" and f["parse_status"] not in ("parsed", "parsing"):
        raise HTTPException(409, "highlights need the text layer: wait until the paper has been processed")
    if body.color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", body.color):
        raise HTTPException(422, "color must be #rrggbb")
    if body.kind != "area":
        from paperpath.ingest.pdf_text import PAGES

        try:  # warm the page cache off the event loop; create() then resolves rects from memory
            await asyncio.to_thread(PAGES.get, Path(f["path"]), body.page)
        except (IndexError, OSError) as e:
            raise HTTPException(
                422, "page out of range" if isinstance(e, IndexError) else "the PDF can't be read"
            ) from e
    try:
        async with db.write() as c:
            a = ann.create(
                c,
                paper_id=int(f["paper_id"]),
                file=f,
                kind=body.kind,
                page=body.page,
                rects=body.rects,
                tag=body.tag,
                color=body.color,
                note_md=body.note_md,
                now=queue.now(),
            )
            _learning_hooks(c, a)
    except ann.AnnotationError as e:
        raise HTTPException(422, str(e)) from e
    rt.bus.publish("annotations.changed", paper_id=f["paper_id"])
    rt.bus.publish("review.changed")
    rt.bus.publish("habit.changed")
    return a


def _learning_hooks(c: Any, a: dict[str, Any]) -> None:
    """M4: a Confusing highlight becomes a review card; a note of 50+ words earns a focus point."""
    from paperpath.api.review import card_front
    from paperpath.review import fsrs

    if a.get("tag") == "confusing" and (a.get("quote") or "").strip():
        fsrs.create(
            c,
            source_kind="highlight",
            source_id=a["id"],
            front=card_front(a["quote"]),
            back="",
            paper_id=a["paper_id"],
            page=(a.get("page") or 0) + 1,
            annotation_id=a["id"],
        )
    if streak.words(a.get("note_md")) >= 50:
        streak.record(c, "note", streak.POINTS["note"], f"note:{a['id']}", paper_id=a["paper_id"])


def _owned(db: Any, file_id: int, aid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    f = _file(db, file_id)
    with db.read() as c:
        a = ann.get(c, aid)
    # a question pin changes only through its questions (M13 §13.1 1)
    if a is None or a["paper_id"] != f["paper_id"] or a["kind"] == "question":
        raise HTTPException(404, "no such annotation")
    return f, a


@router.patch("/files/{file_id}/annotations/{aid}")
async def patch_annotation(file_id: int, aid: str, body: AnnotationPatch, db: DB, rt: RT) -> dict[str, Any]:
    f, _ = _owned(db, file_id, aid)
    if body.color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", body.color):
        raise HTTPException(422, "color must be #rrggbb")
    async with db.write() as c:
        out = ann.update(c, aid, body.model_dump(exclude_unset=True), queue.now())
        if out is not None:
            _learning_hooks(c, out)
    rt.bus.publish("annotations.changed", paper_id=f["paper_id"])
    rt.bus.publish("review.changed")
    rt.bus.publish("habit.changed")
    assert out is not None
    return out


@router.delete("/files/{file_id}/annotations/{aid}", status_code=204)
async def delete_annotation(file_id: int, aid: str, db: DB, rt: RT) -> None:
    f, _ = _owned(db, file_id, aid)
    async with db.write() as c:
        img = c.execute("SELECT image_path FROM annotations WHERE id = ?", (aid,)).fetchone()
        c.execute("DELETE FROM annotations WHERE id = ?", (aid,))
    if img and img[0]:
        p = Path(img[0])
        if (
            rt.settings.inside_home(p)
            and p.parent.resolve() == (rt.settings.home / "attachments").resolve()
            and p.is_file()
        ):
            p.unlink()
    rt.bus.publish("annotations.changed", paper_id=f["paper_id"])


@router.post("/files/{file_id}/annotations/{aid}/image", status_code=201)
async def put_annotation_image(file_id: int, aid: str, request: Request, db: DB, rt: RT) -> dict[str, Any]:
    f, _ = _owned(db, file_id, aid)
    body = await request.body()
    if len(body) > MAX_IMAGE:
        raise HTTPException(413, "image too large (8 MB max)")
    if not body.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(422, "send a PNG")
    if not re.fullmatch(r"an-[0-9a-f]{12}", aid):
        raise HTTPException(422, "bad annotation id")
    dest = rt.settings.home / "attachments" / f"{aid}.png"
    dest.write_bytes(body)
    async with db.write() as c:
        c.execute(
            "UPDATE annotations SET image_path = ?, updated_at = ? WHERE id = ?",
            (str(dest), queue.now(), aid),
        )
    rt.bus.publish("annotations.changed", paper_id=f["paper_id"])
    return {"ok": True}


@router.get("/files/{file_id}/annotations/{aid}/image")
async def get_annotation_image(file_id: int, aid: str, db: DB, rt: RT) -> FileResponse:
    _owned(db, file_id, aid)
    with db.read() as c:
        r = c.execute("SELECT image_path FROM annotations WHERE id = ?", (aid,)).fetchone()
    if not r or not r[0] or not Path(r[0]).is_file() or not rt.settings.inside_home(Path(r[0])):
        raise HTTPException(404, "no image")
    return FileResponse(r[0], media_type="image/png")


# ---- export -----------------------------------------------------------------------------------------------
@router.post("/files/{file_id}/export")
async def export(file_id: int, db: DB, rt: RT) -> dict[str, Any]:
    from paperpath.services.export import export_annotated, slug

    f = _file(db, file_id)
    src = Path(f["path"])
    if not src.is_file():
        raise HTTPException(410, "the PDF isn't at its location any more")
    with db.read() as c:
        items = [  # the learner's own marks: pins (Ask threads, questions) aren't exported as highlights
            a
            for a in ann.list_for_paper(c, int(f["paper_id"]))
            if a["anchor_sha"] == f["sha256"] and not ann.is_pin(a["kind"])
        ]
        title = c.execute("SELECT title FROM papers WHERE id = ?", (f["paper_id"],)).fetchone()[0]
        tags = prefs.get_pref(c, "reader_highlight_tags")
    dest = lib.paper_dir(rt.settings, int(f["paper_id"])) / f"{slug(title)}.annotated.pdf"
    n = await asyncio.to_thread(
        export_annotated,
        src,
        dest,
        items,
        tag_colors={t["id"]: t["color"] for t in tags},
        tag_names={t["id"]: t["name"] for t in tags},
    )
    return {"count": n, "name": dest.name, "url": f"/api/files/{file_id}/annotated.pdf", "path": str(dest)}


@router.get("/files/{file_id}/annotated.pdf")
async def annotated_pdf(file_id: int, db: DB, rt: RT) -> FileResponse:
    from paperpath.services.export import slug

    f = _file(db, file_id)
    with db.read() as c:
        title = c.execute("SELECT title FROM papers WHERE id = ?", (f["paper_id"],)).fetchone()[0]
    p = lib.paper_dir(rt.settings, int(f["paper_id"])) / f"{slug(title)}.annotated.pdf"
    if not p.is_file():
        raise HTTPException(404, "export it first")
    return FileResponse(p, media_type="application/pdf", filename=p.name)


# ---- reading progress -----------------------------------------------------------------------------------------
class ProgressIn(BaseModel):
    page: int = Field(ge=0)
    active_s: int = Field(default=0, ge=0, le=60)
    finished: bool | None = None


@router.put("/papers/{paper_id}/progress")
async def put_progress(paper_id: int, body: ProgressIn, db: DB, rt: RT) -> dict[str, Any]:
    """Heartbeat from the reader: current page plus active seconds since the last beat (capped)."""
    f = _paper_file(db, paper_id)
    pages = int(f["page_count"] or 0)
    page = min(body.page, max(0, pages - 1)) if pages else body.page
    async with db.write() as c:
        r = c.execute(
            "SELECT last_page, max_page, pages_seen_json, active_seconds, finished_at FROM reading_progress WHERE paper_id = ?",
            (paper_id,),
        ).fetchone()
        seen = set(json.loads(r[2] or "[]")) if r else set()
        seen.add(page)
        active = (r[3] or 0 if r else 0) + min(body.active_s, 20)
        finished_at = r[4] if r else None
        stamp: str | bool | None = False  # steps_met_at: False = leave as is (M10a)
        at_end = bool(pages) and len(seen) >= max(1, int(pages * 0.9)) and page >= pages - 1
        if body.finished is True:
            if finished_at is None:
                try:  # a primary paper is finished after its passes, quiz and implementation
                    primary = steps.require_finish(c, paper_id)
                except steps.StepsError as e:
                    raise HTTPException(e.status, f"{e} Still to do: {', '.join(e.missing)}.") from None
                finished_at = queue.now()
                stamp = finished_at if primary else False
        elif body.finished is False:
            finished_at, stamp = None, None
        elif at_end and finished_at is None and not steps.steps(c, paper_id)["primary"]:
            finished_at = queue.now()  # reading to the end finishes a paper, but never a primary one
        c.execute(
            "INSERT INTO reading_progress(paper_id, last_page, max_page, pages_seen_json, active_seconds, finished_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET last_page = excluded.last_page, "
            "max_page = excluded.max_page, pages_seen_json = excluded.pages_seen_json, "
            "active_seconds = excluded.active_seconds, finished_at = excluded.finished_at",
            (
                paper_id,
                page,
                max(page, (r[1] or 0) if r else 0),
                json.dumps(sorted(seen)),
                active,
                finished_at,
            ),
        )
        if stamp is not False:
            c.execute("UPDATE reading_progress SET steps_met_at = ? WHERE paper_id = ?", (stamp, paper_id))
        nxt = steps.steps(c, paper_id)["next"] if at_end and finished_at is None else None
        # M4: focus points, the node's "reading" status, and the quiz written ahead at 70% of pages
        earned = streak.record_reading(c, paper_id, body.active_s)
        qsvc.mark_reading(c, paper_id)
        quiz_jobs = qsvc.maybe_pregenerate(
            c, paper_id, len(seen) / pages if pages else 0.0, bool(finished_at)
        )
    if body.finished is not None:
        rt.bus.publish("library.changed", paper_id=paper_id)
        rt.bus.publish("steps.changed", paper_id=paper_id)
    if earned:
        rt.bus.publish("habit.changed")
    for j in quiz_jobs:
        rt.bus.publish("job.status", job_id=j, status="queued", kind="quiz_gen")
        rt.worker.notify()
    if quiz_jobs:
        rt.bus.publish("quiz.changed", paper_id=paper_id, status="generating")
    return {
        "last_page": page,
        "pages_seen": len(seen),
        "active_seconds": active,
        "finished": bool(finished_at),
        "next_step": nxt,  # read to the end of a primary paper: what to do next (passes | quiz | impl | finish)
    }


@router.get("/papers/{paper_id}/steps")
async def get_steps(paper_id: int, db: DB, path_id: str | None = None) -> dict[str, Any]:
    """Where a paper is in its steps (passes → quiz → implementation → finish; M10a)."""
    with db.read() as c:
        return steps.steps(c, paper_id, path_id)


@router.post("/papers/{paper_id}/steps/seen", status_code=204)
async def steps_seen(paper_id: int, db: DB, rt: RT) -> None:
    """Dismiss the "reopened" notice."""
    async with db.write() as c:
        steps.seen_notice(c, paper_id)
    rt.bus.publish("steps.changed", paper_id=paper_id)


# ---- reader settings ---------------------------------------------------------------------------------------
class Tag(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,23}$")
    name: str = Field(min_length=1, max_length=24)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class ReaderSettings(BaseModel):
    theme: str = Field(pattern=r"^(light|sepia|dark)$")
    tags: list[Tag] = Field(min_length=1, max_length=8)
    embedding_backend: str = Field(default="fastembed", pattern=r"^(fastembed|ollama|off)$")


@router.get("/settings/reader")
async def get_reader_settings(db: DB) -> dict[str, Any]:
    with db.read() as c:
        return {
            "theme": prefs.get_pref(c, "reader_theme"),
            "tags": prefs.get_pref(c, "reader_highlight_tags"),
            "embedding_backend": prefs.get_pref(c, "embedding_backend"),
            "question_marks": prefs.get_pref(c, "reader_question_marks"),
        }


@router.put("/settings/reader")
async def put_reader_settings(body: ReaderSettings, db: DB, rt: RT) -> dict[str, Any]:
    if len({t.id for t in body.tags}) != len(body.tags):
        raise HTTPException(422, "tag ids must be unique")
    async with db.write() as c:
        before = prefs.get_pref(c, "embedding_backend")
        prefs.put_pref(c, "reader_theme", body.theme)
        prefs.put_pref(c, "reader_highlight_tags", [t.model_dump() for t in body.tags])
        prefs.put_pref(c, "embedding_backend", body.embedding_backend)
        if before != body.embedding_backend and body.embedding_backend != "off":
            queue.enqueue(c, "reembed", {"backend": body.embedding_backend})
    rt.worker.notify()
    return await get_reader_settings(db)


# ---- library settings (GROBID) ----------------------------------------------------------------------------
class LibrarySettings(BaseModel):
    grobid_enabled: bool = False
    grobid_url: str = Field(default="http://localhost:8070", pattern=r"^https?://[^\s]+$", max_length=200)


@router.get("/settings/library")
async def get_library_settings(db: DB) -> dict[str, Any]:
    with db.read() as c:
        return {
            "grobid_enabled": prefs.get_pref(c, "grobid_enabled"),
            "grobid_url": prefs.get_pref(c, "grobid_url"),
        }


@router.put("/settings/library")
async def put_library_settings(body: LibrarySettings, db: DB) -> dict[str, Any]:
    async with db.write() as c:
        prefs.put_pref(c, "grobid_enabled", body.grobid_enabled)
        prefs.put_pref(c, "grobid_url", body.grobid_url.rstrip("/"))
    return await get_library_settings(db)
