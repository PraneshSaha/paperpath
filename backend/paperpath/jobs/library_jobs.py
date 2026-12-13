"""Library jobs: `paper_parse`, `paper_fetch` and `reembed` (docs/phases/M1.md W2–W4).

`paper_parse` stages, each a checkpoint (a resumed job re-enters at the first unfinished one):
    text → identify → structure → link → embed → reanchor
The PDF is re-read on resume (≈ 50 ms per 10 pages), so checkpoints only hold small results.
Every stage ends with a `library.changed` event so open Library and Reader views refresh.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from paperpath.jobs import queue
from paperpath.jobs.registry import job
from paperpath.jobs.worker import JobContext

log = logging.getLogger(__name__)


def _changed(ctx: JobContext, **data: Any) -> None:
    ctx.bus.publish("library.changed", job_id=ctx.job_id, **data)


def readable_parse_error(e: BaseException) -> str:
    msg = str(e)
    low = msg.lower()
    if "no pages" in low:
        return "This PDF has no pages."
    if "password" in low:
        return "This PDF is password-protected, so it can't be read."
    if "data format" in low or "file not in pdf format" in low or "failed to load document" in low:
        return "This file is damaged or isn't a PDF PaperPath can open."
    if isinstance(e, FileNotFoundError):
        return "The file isn't there any more (moved or deleted)."
    if isinstance(e, PermissionError):
        return "PaperPath isn't allowed to read this file."
    return f"{type(e).__name__}: {msg[:300]}"


def _http(ctx: JobContext, on_retry: Any = None) -> Any:
    from paperpath.ingest.http import CacheStore, ScholarlyHttp, credentials_from_prefs

    s = ctx.runtime.settings
    return ScholarlyHttp(
        credentials_from_prefs(ctx.db), CacheStore(s.db_path, s.home / "cache" / "http"), on_retry=on_retry
    )


def embedder_for(rt: Any) -> Any:
    """The runtime's embedder for the configured backend (loaded once per backend)."""
    from paperpath.ingest.embed import make_embedder
    from paperpath.services import prefs

    with rt.db.read() as c:
        backend = prefs.get_pref(c, "embedding_backend")
    cache = rt.parts.setdefault("embedders", {})
    if "override" in cache:  # tests
        return cache["override"]
    if backend not in cache:
        cache[backend] = make_embedder(backend, rt.settings.home)
    return cache[backend]


@job("paper_parse")
async def paper_parse(ctx: JobContext) -> dict[str, Any]:
    from paperpath.ingest import embed, structure
    from paperpath.ingest.pdf_text import extract
    from paperpath.services import annotations, library

    fid = int(ctx.payload["file_id"])
    with ctx.db.read() as c:
        f = library.file_row(c, fid)
    if f is None:
        return {"skipped": "file was removed"}
    path = Path(f["path"])
    async with ctx.db.write() as c:
        c.execute("UPDATE paper_files SET parse_status = 'parsing', parse_error = NULL WHERE id = ?", (fid,))
    _changed(ctx, file_id=fid, paper_id=f["paper_id"])

    try:
        await ctx.progress(0.05, "reading text")
        ex = await asyncio.to_thread(extract, path)

        async def text_step() -> dict[str, Any]:
            chars = sum(len(p.text) for p in ex.pages)
            async with ctx.db.write() as c:
                c.execute(
                    "UPDATE paper_files SET page_count = ?, page_offsets_json = ? WHERE id = ?",
                    (len(ex.pages), json.dumps(ex.page_offsets), fid),
                )
            return {"pages": len(ex.pages), "chars": chars}

        text = await ctx.step("text", text_step)
        if text["chars"] < 50:
            raise _NoText

        # ---- identify -------------------------------------------------------------------------------
        await ctx.progress(0.2, "identifying")

        async def identify_step() -> dict[str, Any]:
            if f["identify_status"] is not None:  # fetched from arXiv / uploaded for a known paper
                return {"status": f["identify_status"], "paper_id": f["paper_id"]}
            from paperpath.ingest.arxiv import Arxiv
            from paperpath.ingest.identify import identify
            from paperpath.ingest.openalex import OpenAlex
            from paperpath.ingest.s2 import S2

            http = _http(
                ctx, on_retry=lambda m: ctx.bus.publish("job.log", job_id=ctx.job_id, level="info", message=m)
            )
            try:
                s2 = S2(http) if http.credentials().s2_api_key else None
                ident = await identify(ex, path.name, arxiv=Arxiv(http), openalex=OpenAlex(http), s2=s2)
            finally:
                await http.aclose()
            cands = [cand.as_json() for cand in ident.candidates]
            async with ctx.db.write() as c:
                if ident.status == "confirmed" and ident.best is not None:
                    pid = library.apply_identity(c, fid, ident.best.record, "confirmed", cands)
                else:
                    pid = library.apply_identity(c, fid, None, ident.status, cands)
                    if ident.title_guess:  # better than the file name
                        c.execute(
                            "UPDATE papers SET title = ?, title_norm = ? WHERE id = ? AND metadata_fetched_at IS NULL",
                            (ident.title_guess, _tn(ident.title_guess), pid),
                        )
                if ident.arxiv_version:
                    c.execute(
                        "UPDATE paper_files SET arxiv_version = ? WHERE id = ?", (ident.arxiv_version, fid)
                    )
            if ident.note:
                await ctx.log(ident.note, level="warning")
            return {
                "status": ident.status,
                "paper_id": pid,
                "title": ident.best.record.title if ident.best else ident.title_guess,
            }

        ident = await ctx.step("identify", identify_step)
        pid = int(ident["paper_id"])
        _changed(ctx, file_id=fid, paper_id=pid)

        # ---- structure --------------------------------------------------------------------------------
        await ctx.progress(0.4, "sections, references and chunks")
        parsed = await asyncio.to_thread(structure.analyse, ex)
        await _maybe_grobid(ctx, path, parsed)

        async def structure_step() -> dict[str, int]:
            async with ctx.db.write() as c:
                return structure.write(c, fid, parsed)

        counts = await ctx.step("structure", structure_step)

        # ---- link references to papers (best effort: needs OpenAlex) -------------------------------------
        await ctx.progress(0.55, "linking references")

        async def link_step() -> dict[str, Any]:
            return await _link_references(ctx, pid, fid, parsed)

        linked = await ctx.step("link", link_step)

        # ---- embeddings ---------------------------------------------------------------------------------
        async def embed_step() -> dict[str, Any]:
            emb = embedder_for(ctx.runtime)
            if emb is None:
                return {"embedded": 0, "model": None}
            with ctx.db.read() as c:
                rows = c.execute(
                    "SELECT id, text FROM chunks WHERE paper_file_id = ? ORDER BY id", (fid,)
                ).fetchall()
                first_time = embed.active_model(c) is None
            if first_time and emb.name.startswith("fastembed"):
                await ctx.log("downloading the embedding model (about 130 MB, first time only)…")
            await ctx.progress(0.7, "embeddings")
            vecs = await asyncio.to_thread(emb.embed, [t for _, t in rows])
            async with ctx.db.write() as c:
                switched = embed.activate(c, emb.name)
                embed.store(c, fid, [i for i, _ in rows], vecs)
                if switched:
                    queue.enqueue(c, "reembed", {"model": emb.name})
            return {"embedded": len(rows), "model": emb.name}

        try:
            emb_out = await ctx.step("embed", embed_step)
        except Exception as e:
            log.warning("embedding failed for file %s: %s", fid, e)
            await ctx.log(f"embeddings skipped: {readable_parse_error(e)}", level="warning")
            emb_out = {"embedded": 0, "error": str(e)[:200]}

        # ---- re-anchor annotations from other copies -------------------------------------------------------
        await ctx.progress(0.9, "placing your annotations")

        async def reanchor_step() -> dict[str, int]:
            with ctx.db.read() as c:
                cur = library.current_file(c, pid)
            if cur is None or cur["id"] != fid:
                return {"moved": 0, "orphaned": 0}
            async with ctx.db.write() as c:
                return annotations.reanchor(c, pid, library.file_row(c, fid) or f, ex, queue.now())

        anchored = await ctx.step("reanchor", reanchor_step)

        async with ctx.db.write() as c:
            c.execute(
                "UPDATE paper_files SET parse_status = 'parsed', parsed_at = ? WHERE id = ?",
                (queue.now(), fid),
            )
        _changed(ctx, file_id=fid, paper_id=pid, parse_status="parsed")
        return {
            "paper_id": pid,
            "identify": ident["status"],
            **counts,
            "linked": linked,
            "embed": emb_out,
            "anchors": anchored,
        }
    except _NoText:
        async with ctx.db.write() as c:
            c.execute(
                "UPDATE paper_files SET parse_status = 'no_text', parse_error = ? WHERE id = ?",
                (
                    "No text layer: this looks like a scanned PDF. You can read and draw area notes, but not highlight text.",
                    fid,
                ),
            )
        _changed(ctx, file_id=fid, paper_id=f["paper_id"], parse_status="no_text")
        return {"no_text": True}
    except Exception as e:
        from paperpath.jobs.worker import JobCancelled

        if isinstance(e, JobCancelled):
            raise
        async with ctx.db.write() as c:
            c.execute(
                "UPDATE paper_files SET parse_status = 'failed', parse_error = ? WHERE id = ?",
                (readable_parse_error(e), fid),
            )
        _changed(ctx, file_id=fid, paper_id=f["paper_id"], parse_status="failed")
        raise RuntimeError(readable_parse_error(e)) from e


async def _maybe_grobid(ctx: JobContext, path: Path, parsed: Any) -> None:
    """Optional: better reference titles from a GROBID server (off by default; Preferences → Library)."""
    from paperpath.ingest import grobid
    from paperpath.services import prefs

    with ctx.db.read() as c:
        on = prefs.get_pref(c, "grobid_enabled")
        url = prefs.get_pref(c, "grobid_url")
    if not on or not parsed.entries:
        return
    try:
        tei = await grobid.process(url, path)
    except Exception as e:
        await ctx.log(
            f"GROBID unavailable at {url} ({type(e).__name__}); using the built-in parser", level="warning"
        )
        return
    n = grobid.improve_entries(parsed.entries, tei)
    await ctx.log(f"GROBID improved {n} of {len(parsed.entries)} references")


class _NoText(Exception):
    pass


def _tn(t: str) -> str:
    from paperpath.ingest.records import title_norm

    return title_norm(t)


async def _link_references(ctx: JobContext, pid: int, fid: int, parsed: Any) -> dict[str, Any]:
    """Match bibliography entries to papers: ones already known as this paper's references, plus
    OpenAlex's `referenced_works` when the paper has an OpenAlex id. Network failure → partial links."""
    from paperpath.ingest import bib_link, resolver, structure
    from paperpath.ingest.openalex import OpenAlex

    if not parsed.entries:
        return {"entries": 0, "resolved": 0}
    with ctx.db.read() as c:
        oa = c.execute("SELECT openalex_id FROM papers WHERE id = ?", (pid,)).fetchone()
        oa_id = oa[0] if oa else None
    fetched = 0
    note = None
    if oa_id:
        http = _http(ctx)
        try:
            refs = await OpenAlex(http).references(oa_id)
        except Exception as e:
            refs, note = [], f"OpenAlex references unavailable ({type(e).__name__})"
        finally:
            await http.aclose()
        if refs:
            async with ctx.db.write() as c:
                for r in refs:
                    rid = resolver.upsert(c, r)
                    resolver.add_citation(c, pid, rid)
            fetched = len(refs)
    with ctx.db.read() as c:
        known = [
            (int(r[0]), r[1], r[2])
            for r in c.execute(
                "SELECT p.id, p.title, p.year FROM citations ci JOIN papers p ON p.id = ci.cited_id WHERE ci.citing_id = ?",
                (pid,),
            )
        ]
    matches = bib_link.resolve_titles(parsed.entries, known)
    async with ctx.db.write() as c:
        for idx, (rid, conf) in matches.items():
            c.execute(
                "UPDATE bib_entries SET resolved_paper_id = ?, confidence = ? WHERE id = ?",
                (rid, conf, structure.entry_id(fid, idx)),
            )
    if note:
        await ctx.log(note, level="warning")
    return {"entries": len(parsed.entries), "resolved": len(matches), "fetched_refs": fetched}


@job("paper_fetch")
async def paper_fetch(ctx: JobContext) -> dict[str, Any]:
    """Download a paper's PDF (arXiv → S2/OpenAlex open-access URL) into the library, then parse it."""
    from paperpath.ingest.arxiv import pdf_url
    from paperpath.ingest.http import download_pdf
    from paperpath.services import library

    pid = int(ctx.payload["paper_id"])
    with ctx.db.read() as c:
        row = c.execute("SELECT arxiv_id, oa_pdf_url, title FROM papers WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise RuntimeError("that paper is no longer in the database")
    arxiv_id, oa_url, title = row
    urls = ([pdf_url(arxiv_id)] if arxiv_id else []) + (
        [oa_url] if oa_url and "arxiv.org" not in oa_url else []
    )
    if not urls:
        raise RuntimeError(f"No open-access PDF is known for “{title}”. Use Upload PDF if you have it.")
    dest = library.paper_dir(ctx.runtime.settings, pid) / "paper.pdf"
    await ctx.progress(0.1, "downloading")

    async def download() -> dict[str, Any]:
        http = _http(
            ctx, on_retry=lambda m: ctx.bus.publish("job.log", job_id=ctx.job_id, level="info", message=m)
        )
        last: Exception | None = None
        try:
            for url in urls:
                try:
                    size = await download_pdf(http, url, dest)
                    return {"url": url, "size": size}
                except Exception as e:
                    last = e
                    await ctx.log(
                        f"couldn't download from {url.split('/')[2]}: {type(e).__name__}", level="warning"
                    )
        finally:
            await http.aclose()
        raise RuntimeError(f"Couldn't download the PDF ({type(last).__name__ if last else 'no source'}).")

    got = await ctx.step("download", download)
    sha = await asyncio.to_thread(library.sha256_file, dest)
    async with ctx.db.write() as c:
        dup = library.find_by_sha(c, sha)
        if dup is not None and dup[1] == pid:
            return {"duplicate": True, "file_id": dup[0]}
        existing = c.execute("SELECT id FROM paper_files WHERE path = ?", (str(dest),)).fetchone()
        if existing:
            fid = int(existing[0])
            c.execute(
                "UPDATE paper_files SET sha256 = ?, size = ?, parse_status = 'queued', identify_status = 'confirmed' WHERE id = ?",
                (sha, got["size"], fid),
            )
        else:
            fid = library.add_file_row(
                c,
                paper_id=pid,
                path=dest,
                source="arxiv" if arxiv_id else "oa",
                sha=sha,
                size=got["size"],
                identify_status="confirmed",
            )
        c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (pid,))
        child = queue.enqueue(c, "paper_parse", {"file_id": fid, "paper_id": pid}, parent_id=ctx.job_id)
    ctx.runtime.worker.notify()
    _changed(ctx, paper_id=pid, file_id=fid)
    return {"file_id": fid, "parse_job": child, **got}


@job("reembed")
async def reembed(ctx: JobContext) -> dict[str, Any]:
    """After an embedding-model switch: re-embed every parsed file with the active model."""
    from paperpath.ingest import embed

    emb = embedder_for(ctx.runtime)
    if emb is None:
        return {"skipped": "embeddings are off"}
    with ctx.db.read() as c:
        files = [
            int(r[0])
            for r in c.execute("SELECT id FROM paper_files WHERE parse_status = 'parsed' ORDER BY id")
        ]
    done = 0
    for k, fid in enumerate(files):

        async def one(fid: int = fid) -> int:
            with ctx.db.read() as c:
                rows = c.execute(
                    "SELECT id, text FROM chunks WHERE paper_file_id = ? ORDER BY id", (fid,)
                ).fetchall()
            vecs = await asyncio.to_thread(emb.embed, [t for _, t in rows])
            async with ctx.db.write() as c:
                embed.activate(c, emb.name)
                embed.store(c, fid, [i for i, _ in rows], vecs)
            return len(rows)

        done += await ctx.step(f"file-{fid}", one)
        await ctx.progress((k + 1) / max(1, len(files)), f"re-embedding {k + 1}/{len(files)}")
    return {"files": len(files), "chunks": done, "model": emb.name}
