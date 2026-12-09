"""Library: list/search, import (upload, paths, folders), watched folders, arXiv search and fetch,
identification, removal (docs/phases/M1.md W7)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel

from paperpath.api.deps import DB, RT
from paperpath.jobs import queue
from paperpath.services import library as lib

router = APIRouter(tags=["library"])

STATUS = Literal["all", "unread", "reading", "finished", "attention"]
SORT = Literal["added", "year", "title", "opened"]
PAGE = 50


# ---- list ------------------------------------------------------------------------------------------
_ITEM_SQL = """
SELECT p.id, p.title, p.year, p.venue, p.authors_json, p.created_at, p.arxiv_id, p.doi, p.citation_count,
       f.id AS file_id, f.parse_status, f.parse_error, f.identify_status, f.page_count, f.source, f.created_at AS added_at,
       rp.last_page, rp.max_page, rp.active_seconds, rp.finished_at
FROM papers p
LEFT JOIN paper_files f ON f.id = (
    SELECT id FROM paper_files WHERE paper_id = p.id
    ORDER BY (parse_status = 'missing'), coalesce(arxiv_version, 0) DESC, created_at DESC, id DESC LIMIT 1)
LEFT JOIN reading_progress rp ON rp.paper_id = p.id
"""


def _status(r: dict[str, Any]) -> str:
    if r["file_id"] is None:
        return "metadata"
    # "unidentified" is not an emergency: the paper is readable; the row shows a quiet "Not identified" pill
    if r["parse_status"] in ("failed", "missing") or r["identify_status"] == "needs_confirm":
        return "attention"
    if r["finished_at"]:
        return "finished"
    if r["last_page"] is not None:
        return "reading"
    return "unread"


def _item(r: dict[str, Any]) -> dict[str, Any]:
    authors = json.loads(r["authors_json"] or "[]")
    return {
        "id": r["id"],
        "title": r["title"],
        "year": r["year"],
        "venue": r["venue"],
        "authors": authors[:6],
        "arxiv_id": r["arxiv_id"],
        "doi": r["doi"],
        "citation_count": r["citation_count"],
        "added_at": r["added_at"] or r["created_at"],
        "status": _status(r),
        "file": None
        if r["file_id"] is None
        else {
            "id": r["file_id"],
            "parse_status": r["parse_status"],
            "parse_error": r["parse_error"],
            "identify_status": r["identify_status"],
            "page_count": r["page_count"],
            "source": r["source"],
        },
        "progress": None
        if r["last_page"] is None
        else {
            "last_page": r["last_page"],
            "max_page": r["max_page"],
            "active_seconds": r["active_seconds"] or 0,
            "finished": bool(r["finished_at"]),
        },
    }


def _rows(c: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    cur = c.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _fts_query(q: str) -> str:
    """User text → an FTS5 query: words as prefix terms, all required. Never raw FTS syntax."""
    words = re.findall(r"[\w’'-]+", q.lower())[:12]
    return " ".join(f'"{w}"*' for w in words if w)


@router.get("/library/papers")
async def list_papers(
    db: DB, q: str = "", status: STATUS = "all", sort: SORT = "added", offset: int = 0
) -> dict[str, Any]:
    order = {
        "added": "coalesce(f.created_at, p.created_at) DESC",
        "year": "p.year DESC NULLS LAST, p.title",
        "title": "p.title COLLATE NOCASE",
        "opened": "rp.last_page IS NULL, p.updated_at DESC",
    }[sort]
    where = "p.is_in_library = 1"
    params: list[Any] = []
    fts = _fts_query(q)
    if fts:
        where += " AND p.id IN (SELECT rowid FROM library_fts WHERE library_fts MATCH ?)"
        params.append(fts)
    with db.read() as c:
        rows = _rows(c, f"{_ITEM_SQL} WHERE {where} ORDER BY {order}", tuple(params))
        counts = {k: 0 for k in ("all", "unread", "reading", "finished", "attention", "metadata")}
        items = []
        for r in rows:
            it = _item(r)
            counts["all"] += 1
            counts[it["status"]] += 1
            if (
                status == "all"
                or it["status"] == status
                or (status == "attention" and it["status"] == "metadata")
            ):
                items.append(it)
        active = _active_jobs(c)
    page = items[offset : offset + PAGE]
    for it in page:
        it["job"] = active.get(it["id"]) or (active.get(f"f{it['file']['id']}") if it["file"] else None)
    return {
        "items": page,
        "total": len(items),
        "counts": counts,
        "next": offset + PAGE if offset + PAGE < len(items) else None,
    }


def _active_jobs(c: sqlite3.Connection) -> dict[Any, dict[str, Any]]:
    out: dict[Any, dict[str, Any]] = {}
    for jid, kind, status, progress, stage, payload in c.execute(
        "SELECT id, kind, status, progress, stage, payload_json FROM jobs "
        "WHERE status IN ('queued','running') AND kind IN ('paper_parse','paper_fetch')"
    ):
        p = json.loads(payload or "{}")
        info = {"id": jid, "kind": kind, "status": status, "progress": progress, "stage": stage}
        if p.get("paper_id") is not None:
            out[int(p["paper_id"])] = info
        if p.get("file_id") is not None:
            out[f"f{int(p['file_id'])}"] = info
    return out


@router.get("/library/papers/{paper_id}")
async def get_paper(paper_id: int, db: DB, rt: RT) -> dict[str, Any]:
    with db.read() as c:
        rows = _rows(c, f"{_ITEM_SQL} WHERE p.id = ?", (paper_id,))
        if not rows:
            raise HTTPException(404, "no such paper")
        it = _item(rows[0])
        extra = c.execute(
            "SELECT abstract, tldr, s2_id, openalex_id, oa_pdf_url, is_in_library FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
        it.update(
            abstract=extra[0],
            tldr=extra[1],
            s2_id=extra[2],
            openalex_id=extra[3],
            oa_pdf_url=extra[4],
            in_library=bool(extra[5]),
        )
        cand = None
        if it["file"]:
            r = c.execute(
                "SELECT identify_candidates_json, path FROM paper_files WHERE id = ?", (it["file"]["id"],)
            ).fetchone()
            cand = json.loads(r[0]) if r and r[0] else []
            it["file"]["name"] = Path(r[1]).name if r else None
            it["file"]["in_place"] = not lib.managed(rt.settings, r[1]) if r else False
        it["candidates"] = cand or []
        it["files"] = [
            {"id": f[0], "source": f[1], "parse_status": f[2], "arxiv_version": f[3], "created_at": f[4]}
            for f in c.execute(
                "SELECT id, source, parse_status, arxiv_version, created_at FROM paper_files WHERE paper_id = ? ORDER BY id",
                (paper_id,),
            )
        ]
        it["job"] = _active_jobs(c).get(paper_id)
    return it


# ---- import ----------------------------------------------------------------------------------------
async def _enqueue_parse(db: Any, rt: Any, results: list[lib.ImportResult]) -> list[str]:
    jobs = []
    async with db.write() as c:
        for r in results:
            if not r.duplicate:
                jobs.append(queue.enqueue(c, "paper_parse", {"file_id": r.file_id, "paper_id": r.paper_id}))
    for j in jobs:
        rt.bus.publish("job.status", job_id=j, status="queued", kind="paper_parse")
    rt.worker.notify()
    rt.bus.publish("library.changed")
    return jobs


def _res(r: lib.ImportResult) -> dict[str, Any]:
    return {"file_id": r.file_id, "paper_id": r.paper_id, "duplicate": r.duplicate, "title": r.title}


@router.post("/library/import", status_code=201)
async def import_upload(request: Request, files: list[UploadFile], db: DB, rt: RT) -> dict[str, Any]:
    settings = rt.settings
    results: list[lib.ImportResult] = []
    errors: list[dict[str, str]] = []
    for uf in files:
        name = Path(uf.filename or "upload.pdf").name
        staged = settings.home / "uploads" / f"incoming-{os.urandom(6).hex()}.pdf"
        size = 0
        try:
            with staged.open("wb") as out:
                while block := await uf.read(1 << 20):
                    size += len(block)
                    if size > lib.MAX_PDF_BYTES:
                        raise lib.LibraryError(
                            f"{name} is larger than {lib.MAX_PDF_BYTES // (1024 * 1024)} MB"
                        )
                    out.write(block)
            if not lib.looks_like_pdf(staged):
                raise lib.LibraryError(f"{name} isn't a PDF")
            async with db.write() as c:
                results.append(lib.adopt_staged(c, settings, staged, display_name=name, source="upload"))
        except lib.LibraryError as e:
            lib.safe_unlink(settings, staged)
            errors.append({"name": name, "error": str(e)})
    jobs = await _enqueue_parse(db, rt, results)
    return {"imported": [_res(r) for r in results], "errors": errors, "jobs": jobs}


class PathsIn(BaseModel):
    paths: list[str] = []
    folder: str | None = None
    recursive: bool = True


def _user_path(raw: str) -> Path:
    p = Path(os.path.expanduser(raw.strip()))
    if not p.is_absolute():
        raise HTTPException(422, f"use an absolute path: {raw}")
    return p


def _pdfs_in(folder: Path, recursive: bool) -> list[Path]:
    it = folder.rglob("*") if recursive else folder.glob("*")
    return sorted(
        p
        for p in it
        if p.suffix.lower() == ".pdf"
        and p.is_file()
        and not any(part.startswith(".") for part in p.parts[len(folder.parts) :])
    )


@router.post("/library/import/paths", status_code=201)
async def import_paths(body: PathsIn, db: DB, rt: RT) -> dict[str, Any]:
    """Copy PDFs you name (or every PDF in a folder) into the library. Your files are only read."""
    targets = [_user_path(p) for p in body.paths]
    if body.folder:
        folder = _user_path(body.folder)
        if not folder.is_dir():
            raise HTTPException(422, f"not a folder: {folder}")
        targets += _pdfs_in(folder, body.recursive)
    if not targets:
        raise HTTPException(422, "nothing to import")
    if len(targets) > 2000:
        raise HTTPException(422, f"{len(targets)} files is too many for one import (limit 2000)")
    results: list[lib.ImportResult] = []
    errors: list[dict[str, str]] = []
    for t in targets:
        try:
            staged = await asyncio.to_thread(lib.stage_copy, rt.settings, t)
            async with db.write() as c:
                results.append(lib.adopt_staged(c, rt.settings, staged, display_name=t.name, source="import"))
        except (lib.LibraryError, OSError) as e:
            errors.append(
                {
                    "name": str(t),
                    "error": str(e) if isinstance(e, lib.LibraryError) else f"can't read {t.name}",
                }
            )
    jobs = await _enqueue_parse(db, rt, results)
    return {"imported": [_res(r) for r in results], "errors": errors, "jobs": jobs}


# ---- watched folders --------------------------------------------------------------------------------
class WatchIn(BaseModel):
    path: str
    recursive: bool = True


@router.get("/library/watched")
async def list_watched(db: DB) -> list[dict[str, Any]]:
    with db.read() as c:
        out = []
        for wid, path, rec, en, last in c.execute(
            "SELECT id, path, is_recursive, is_enabled, last_scan_at FROM watched_folders ORDER BY path"
        ):
            n = c.execute(
                "SELECT count(*) FROM paper_files WHERE path LIKE ? AND source = 'watched'",
                (path.rstrip("/") + "/%",),
            ).fetchone()[0]
            out.append(
                {
                    "id": wid,
                    "path": path,
                    "recursive": bool(rec),
                    "enabled": bool(en),
                    "last_scan_at": last,
                    "files": n,
                    "exists": Path(path).is_dir(),
                }
            )
        return out


@router.post("/library/watched", status_code=201)
async def add_watched(body: WatchIn, db: DB, rt: RT) -> dict[str, Any]:
    folder = _user_path(body.path)
    if not folder.is_dir():
        raise HTTPException(422, f"not a folder: {folder}")
    if rt.settings.inside_home(folder) or rt.settings.home.resolve().is_relative_to(folder.resolve()):
        raise HTTPException(422, "pick a folder outside PaperPath's own data folder")
    wid = f"wf-{os.urandom(5).hex()}"
    async with db.write() as c:
        if c.execute("SELECT 1 FROM watched_folders WHERE path = ?", (str(folder),)).fetchone():
            raise HTTPException(409, "that folder is already watched")
        c.execute(
            "INSERT INTO watched_folders(id, path, is_recursive, is_enabled) VALUES (?,?,?,1)",
            (wid, str(folder), int(body.recursive)),
        )
    await rt.parts["watcher"].refresh()
    return {"id": wid, "path": str(folder)}


@router.delete("/library/watched/{wid}", status_code=204)
async def remove_watched(wid: str, db: DB, rt: RT) -> None:
    async with db.write() as c:
        c.execute("DELETE FROM watched_folders WHERE id = ?", (wid,))
    await rt.parts["watcher"].refresh()


@router.post("/library/watched/{wid}/scan")
async def scan_watched(wid: str, rt: RT) -> dict[str, Any]:
    added = await rt.parts["watcher"].scan(wid)
    return {"added": added}


# ---- arXiv -----------------------------------------------------------------------------------------
class ArxivSearchIn(BaseModel):
    q: str
    start: int = 0


@router.post("/library/arxiv/search")
async def arxiv_search(body: ArxivSearchIn, db: DB, rt: RT) -> dict[str, Any]:
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import (
        CacheStore,
        HttpError,
        ScholarlyHttp,
        credentials_from_prefs,
        unreachable_message,
    )

    q = body.q.strip()
    if len(q) < 2:
        raise HTTPException(422, "type at least two characters")
    s = rt.settings
    http = ScholarlyHttp(
        credentials_from_prefs(db),
        CacheStore(s.db_path, s.home / "cache" / "http"),
        max_retries=2,
        max_rate_limit_retries=2,
    )
    try:
        recs = await Arxiv(http).search_page(q, start=max(0, body.start), max_results=20)
    except (HttpError, OSError) as e:
        raise HTTPException(502, unreachable_message("arXiv", e)) from e
    finally:
        await http.aclose()
    with db.read() as c:
        have = {
            r[0]: r[1]
            for r in c.execute(
                f"SELECT arxiv_id, id FROM papers WHERE is_in_library = 1 AND arxiv_id IN ({','.join('?' * len(recs)) or 'NULL'})",
                [r.arxiv_id for r in recs],
            )
        }
    return {
        "items": [
            {
                "arxiv_id": r.arxiv_id,
                "title": r.title,
                "authors": r.authors[:6],
                "year": r.year,
                "abstract": (r.abstract or "")[:600],
                "in_library": have.get(r.arxiv_id),
            }
            for r in recs
        ],
        "next": body.start + 20 if len(recs) == 20 else None,
    }


class FetchIn(BaseModel):
    arxiv_id: str | None = None
    paper_id: int | None = None


@router.post("/library/fetch", status_code=202)
async def fetch(body: FetchIn, db: DB, rt: RT) -> dict[str, Any]:
    """Add a paper by arXiv id (metadata from arXiv, then the PDF), or fetch the PDF of a known paper."""
    from paperpath.ingest import resolver
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import (
        CacheStore,
        HttpError,
        ScholarlyHttp,
        credentials_from_prefs,
        unreachable_message,
    )
    from paperpath.ingest.records import norm_arxiv

    if body.paper_id is None and not body.arxiv_id:
        raise HTTPException(422, "give an arxiv_id or a paper_id")
    pid = body.paper_id
    if pid is None:
        aid = norm_arxiv(body.arxiv_id)
        if not aid or not re.fullmatch(r"\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7}", aid):
            raise HTTPException(422, "that doesn't look like an arXiv id (e.g. 1504.08083)")
        s = rt.settings
        http = ScholarlyHttp(
            credentials_from_prefs(db), CacheStore(s.db_path, s.home / "cache" / "http"), max_retries=2
        )
        try:
            rec = await Arxiv(http).by_id(aid)
        except (HttpError, OSError) as e:
            raise HTTPException(502, unreachable_message("arXiv", e)) from e
        finally:
            await http.aclose()
        if rec is None:
            raise HTTPException(404, f"arXiv has no paper {aid}")
        async with db.write() as c:
            pid = resolver.upsert(c, rec)
            c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (pid,))
    with db.read() as c:
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (pid,)).fetchone() is None:
            raise HTTPException(404, "no such paper")
        has_file = c.execute(
            "SELECT id FROM paper_files WHERE paper_id = ? AND parse_status <> 'missing'", (pid,)
        ).fetchone()
    if has_file:
        return {"paper_id": pid, "job_id": None, "already": True}
    async with db.write() as c:
        c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (pid,))
        jid = queue.enqueue(c, "paper_fetch", {"paper_id": pid})
    rt.bus.publish("job.status", job_id=jid, status="queued", kind="paper_fetch")
    rt.bus.publish("library.changed", paper_id=pid)
    rt.worker.notify()
    return {"paper_id": pid, "job_id": jid, "already": False}


@router.post("/library/papers/{paper_id}/upload", status_code=201)
async def upload_for_paper(paper_id: int, files: list[UploadFile], db: DB, rt: RT) -> dict[str, Any]:
    """Attach a PDF you have to a paper PaperPath only knows by metadata (e.g. from a citation)."""
    if len(files) != 1:
        raise HTTPException(422, "upload exactly one PDF")
    with db.read() as c:
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
            raise HTTPException(404, "no such paper")
    uf = files[0]
    dest = lib.paper_dir(rt.settings, paper_id) / "paper.pdf"
    tmp = dest.with_name("paper.pdf.part")
    with tmp.open("wb") as out:
        size = 0
        while block := await uf.read(1 << 20):
            size += len(block)
            if size > lib.MAX_PDF_BYTES:
                lib.safe_unlink(rt.settings, tmp)
                raise HTTPException(413, "that file is too large")
            out.write(block)
    if not lib.looks_like_pdf(tmp):
        lib.safe_unlink(rt.settings, tmp)
        raise HTTPException(422, "that isn't a PDF")
    tmp.replace(dest)
    sha = await asyncio.to_thread(lib.sha256_file, dest)
    async with db.write() as c:
        existing = c.execute("SELECT id FROM paper_files WHERE path = ?", (str(dest),)).fetchone()
        if existing:
            fid = int(existing[0])
            c.execute(
                "UPDATE paper_files SET sha256 = ?, size = ?, parse_status = 'queued' WHERE id = ?",
                (sha, size, fid),
            )
        else:
            fid = lib.add_file_row(
                c,
                paper_id=paper_id,
                path=dest,
                source="upload",
                sha=sha,
                size=size,
                identify_status="confirmed",
            )
    jobs = await _enqueue_parse(db, rt, [lib.ImportResult(fid, paper_id, False, "")])
    return {"file_id": fid, "jobs": jobs}


# ---- identify / retry / remove ------------------------------------------------------------------------
class IdentifyIn(BaseModel):
    choice: int | None = None  # index into the file's candidates
    arxiv_id: str | None = None
    doi: str | None = None
    keep_unidentified: bool = False
    again: bool = False


@router.post("/library/papers/{paper_id}/identify")
async def identify_paper(paper_id: int, body: IdentifyIn, db: DB, rt: RT) -> dict[str, Any]:
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import (
        CacheStore,
        HttpError,
        ScholarlyHttp,
        credentials_from_prefs,
        unreachable_message,
    )
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.ingest.records import PaperRecord, norm_arxiv, norm_doi

    with db.read() as c:
        f = lib.current_file(c, paper_id)
    if f is None:
        raise HTTPException(404, "this paper has no file to identify")
    fid = int(f["id"])
    cands = json.loads(f["identify_candidates_json"] or "[]")
    if body.again:
        async with db.write() as c:
            c.execute(
                "UPDATE paper_files SET identify_status = NULL, parse_status = 'queued' WHERE id = ?", (fid,)
            )
            c.execute(
                "DELETE FROM job_steps WHERE job_id IN (SELECT id FROM jobs WHERE kind = 'paper_parse' AND json_extract(payload_json, '$.file_id') = ?)",
                (fid,),
            )
            jid = queue.enqueue(c, "paper_parse", {"file_id": fid, "paper_id": paper_id})
        rt.worker.notify()
        rt.bus.publish("library.changed", paper_id=paper_id)
        return {"paper_id": paper_id, "job_id": jid}
    if body.keep_unidentified:
        async with db.write() as c:
            c.execute("UPDATE paper_files SET identify_status = 'confirmed' WHERE id = ?", (fid,))
        rt.bus.publish("library.changed", paper_id=paper_id)
        return {"paper_id": paper_id}
    rec: PaperRecord | None = None
    if body.choice is not None:
        if not 0 <= body.choice < len(cands):
            raise HTTPException(422, "no such candidate")
        cd = cands[body.choice]
        ids = cd.get("ids") or {}
        rec = PaperRecord(
            title=cd["title"],
            year=cd.get("year"),
            authors=cd.get("authors") or [],
            s2_id=ids.get("s2_id"),
            arxiv_id=ids.get("arxiv_id"),
            doi=ids.get("doi"),
            openalex_id=ids.get("openalex_id"),
        )
    elif body.arxiv_id or body.doi:
        s = rt.settings
        http = ScholarlyHttp(
            credentials_from_prefs(db), CacheStore(s.db_path, s.home / "cache" / "http"), max_retries=2
        )
        try:
            if body.arxiv_id:
                rec = await Arxiv(http).by_id(norm_arxiv(body.arxiv_id) or "")
            else:
                rec = await OpenAlex(http).by_doi(norm_doi(body.doi) or "")
        except (HttpError, OSError) as e:
            raise HTTPException(502, unreachable_message("arXiv" if body.arxiv_id else "OpenAlex", e)) from e
        finally:
            await http.aclose()
        if rec is None:
            raise HTTPException(404, "no paper found for that id")
    else:
        raise HTTPException(422, "pick a candidate, give an arXiv id or DOI, or keep it unidentified")
    async with db.write() as c:
        new_pid = lib.apply_identity(c, fid, rec, "confirmed", cands)
        # re-link references with the new identity on the next parse; structure stays valid
    rt.bus.publish("library.changed", paper_id=new_pid)
    return {"paper_id": new_pid}


@router.post("/library/papers/{paper_id}/retry", status_code=202)
async def retry_parse(paper_id: int, db: DB, rt: RT) -> dict[str, Any]:
    with db.read() as c:
        f = lib.current_file(c, paper_id)
    if f is None:
        raise HTTPException(404, "this paper has no file")
    async with db.write() as c:
        c.execute(
            "UPDATE paper_files SET parse_status = 'queued', parse_error = NULL WHERE id = ?", (f["id"],)
        )
        jid = queue.enqueue(c, "paper_parse", {"file_id": f["id"], "paper_id": paper_id})
    rt.worker.notify()
    rt.bus.publish("library.changed", paper_id=paper_id)
    return {"job_id": jid}


@router.delete("/library/papers/{paper_id}")
async def remove_paper(paper_id: int, db: DB, rt: RT) -> dict[str, Any]:
    async with db.write() as c:
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
            raise HTTPException(404, "no such paper")
        deleted = lib.remove_from_library(c, rt.settings, paper_id)
    rt.bus.publish("library.changed", paper_id=paper_id)
    return {"removed": paper_id, "deleted_files": len(deleted)}
