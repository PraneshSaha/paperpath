"""Reader Q&A tools (PLAN §3.3 core catalogue): paper.*, library.*, graph.*, reading.cite_reading.

Each group is a capability wrapping a FunctionToolset, so agent YAML can list it by class name.
Tools read through `ctx.deps.services` (the Runtime) and `ctx.deps.qa` (the run's state); both are
hidden from templates. Every string a tool returns is paper or web text: the UntrustedContent
capability wraps it in data tags, and no tool here writes files, runs code or fetches arbitrary URLs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import FunctionToolset

from paperpath.services import paper_text

SNIPPET = 320
RRF_K = 60


# ---- helpers ------------------------------------------------------------------------------------
def _rt(ctx: RunContext[Any]) -> Any:
    rt = ctx.deps.services
    if rt is None:
        raise ModelRetry("The paper library isn't available in this run.")
    return rt


def _paper_id(ctx: RunContext[Any]) -> int:
    paper = ctx.deps.paper
    if paper is None or paper.paper_id is None:
        raise ModelRetry("No paper is open.")
    return int(paper.paper_id)


def _parsed_file(rt: Any, paper_id: int) -> dict[str, Any] | None:
    """A paper's current file, if its text has been read (parsed)."""
    from paperpath.services import library

    with rt.db.read() as c:
        f = library.current_file(c, paper_id)
    return f if f is not None and f.get("parse_status") in ("parsed", "partial") else None


def _file(ctx: RunContext[Any]) -> dict[str, Any]:
    return file_of(_rt(ctx), _paper_id(ctx))


def file_of(rt: Any, paper_id: int) -> dict[str, Any]:
    f = _parsed_file(rt, paper_id)
    if f is None:
        raise ModelRetry("This paper's text isn't available (it has no parsed PDF).")
    return f


def _secs(f: dict[str, Any], ctx: RunContext[Any]) -> list[dict[str, Any]]:
    return _sections(_rt(ctx), f)


def _sections(rt: Any, f: dict[str, Any]) -> list[dict[str, Any]]:
    with rt.db.read() as c:
        return paper_text.sections(c, int(f["id"]))


def rrf(*rankings: list[int], k: int = RRF_K) -> list[int]:
    """Reciprocal-rank fusion of id rankings (best first)."""
    score: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            score[i] = score.get(i, 0.0) + 1.0 / (k + rank + 1)
    return [i for i, _ in sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))]


def fts_query(text: str) -> str:
    """User/model text → a safe FTS5 OR-query of quoted words (no operators can leak through)."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", text) if len(w) > 1][:12]
    return " OR ".join(f'"{w}"' for w in words)


# ---- paper.* ------------------------------------------------------------------------------------
def get_outline(ctx: RunContext[Any]) -> str:
    """List the open paper's sections in order, with the page each starts on (1-based)."""
    return outline_text(_rt(ctx), _file(ctx))


def outline_text(rt: Any, f: dict[str, Any]) -> str:
    secs = _sections(rt, f)
    if not secs:
        return f"No outline was found. The paper has {f.get('page_count') or '?'} pages; use get_page_text."
    return "\n".join(
        f"{'  ' * max(0, (s['level'] or 1) - 1)}{s['title']} (page {(s['page_start'] or 0) + 1})"
        for s in secs
    )


def get_section(ctx: RunContext[Any], section: str) -> str:
    """Return the text of one section of the open paper, by number ("3.2") or title ("Method")."""
    return section_text_of(_rt(ctx), _file(ctx), section)


def section_text_of(rt: Any, f: dict[str, Any], section: str) -> str:
    secs = _sections(rt, f)
    s = paper_text.find_section(secs, section)
    if s is None:
        titles = ", ".join(x["title"] for x in secs[:30]) or "none"
        raise ModelRetry(f"No section matches {section!r}. Sections: {titles}")
    text = paper_text.section_text(f, s, secs)
    return f"§ {s['title']} (page {(s['page_start'] or 0) + 1})\n\n{text[:12000]}"


def get_page_text(ctx: RunContext[Any], page: int) -> str:
    """Return the full text of one page of the open paper (1-based page number)."""
    f = _file(ctx)
    n = int(f.get("page_count") or 0)
    if not 1 <= page <= n:
        raise ModelRetry(f"Page {page} doesn't exist; the paper has pages 1-{n}.")
    return paper_text.page_text(f, page - 1)


def _passages(rt: Any, f: dict[str, Any], query: str, k: int) -> list[tuple[int, str, str]]:
    """The passages of one parsed file most relevant to `query` (keyword + meaning search, fused):
    (0-based page, section title, text), best first."""
    from paperpath.ingest import embed as embed_mod
    from paperpath.jobs.library_jobs import embedder_for

    fid = int(f["id"])
    lexical: list[int] = []
    semantic: list[int] = []
    q = fts_query(query)
    with rt.db.read() as c:
        if q and f.get("chunk_lo") is not None:
            lexical = [
                int(r[0])
                for r in c.execute(
                    "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? AND rowid BETWEEN ? AND ? "
                    "ORDER BY bm25(chunks_fts) LIMIT 20",
                    (q, f["chunk_lo"], f["chunk_hi"]),
                )
            ]
    try:
        embedder = embedder_for(rt)
    except Exception:
        embedder = None
    if embedder is not None:
        try:
            vec = embedder.embed([query])[0]
            with rt.db.read() as c:
                semantic = [
                    int(r[0])
                    for r in c.execute(
                        "SELECT rowid FROM vec_chunks WHERE embedding MATCH ? AND k = 20 AND paper_file_n = ?",
                        (embed_mod.pack(vec), fid),
                    )
                ]
        except Exception:  # embeddings off or not built for this file: keyword search still works
            semantic = []
    ids = rrf(lexical, semantic)[:k]
    if not ids:
        return []
    with rt.db.read() as c:
        rows = {
            int(r[0]): r
            for r in c.execute(
                f"SELECT c.id, c.page, c.text, s.title FROM chunks c LEFT JOIN sections s ON s.id = c.section_id "
                f"WHERE c.id IN ({','.join('?' * len(ids))})",
                ids,
            )
        }
    return [(int(rows[i][1] or 0), rows[i][3] or "?", rows[i][2].strip()) for i in ids if i in rows]


def search_paper(ctx: RunContext[Any], query: str, k: int = 5) -> str:
    """Find the passages of the open paper most relevant to a query (keyword + meaning search).

    Returns up to k passages with their section and page.
    """
    found = _passages(_rt(ctx), _file(ctx), query, max(1, min(int(k), 8)))
    if not found:
        return "No passages matched. Try other words, or read a section with get_section."
    return "\n\n---\n\n".join(f"[§ {sec}, page {page + 1}]\n{text[:900]}" for page, sec, text in found)


def passages_text(rt: Any, f: dict[str, Any], paper_id: int, query: str, k: int = 5) -> str:
    """Passages of a paper for a query, each with a link to its page in the reader (discussions)."""
    found = _passages(rt, f, query, max(1, min(int(k), 8)))
    if not found:
        return "No passages matched. Try other words, or read a section."
    return "\n\n---\n\n".join(
        f"[§ {sec}, page {page + 1}, link {passage_link(paper_id, page)}]\n{text[:900]}"
        for page, sec, text in found
    )


def _bib_entry(ctx: RunContext[Any], marker: str) -> Any:
    """The open paper's reference-list entry for a marker ("12", "[12]") or words in it, or None:
    (marker, raw text, resolved title, year, arXiv id, resolved paper id)."""
    paper = getattr(ctx.deps, "paper", None)
    if paper is None or paper.paper_id is None:
        return None
    f = _parsed_file(_rt(ctx), int(paper.paper_id))
    if f is None:
        return None
    m = marker.strip().strip("[]").strip()
    with _rt(ctx).db.read() as c:
        rows = c.execute(
            "SELECT b.marker, b.raw_text, p.title, p.year, p.arxiv_id, b.resolved_paper_id FROM bib_entries b "
            "LEFT JOIN papers p ON p.id = b.resolved_paper_id WHERE b.paper_file_id = ?",
            (f["id"],),
        ).fetchall()
    hit = next((r for r in rows if (r[0] or "").strip("[]") == m), None)
    if hit is None:
        words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", m)]
        scored = sorted(
            ((sum(w in (r[1] or "").lower() for w in words), r) for r in rows), key=lambda t: -t[0]
        )
        hit = scored[0][1] if scored and scored[0][0] else None
    return hit


def get_reference(ctx: RunContext[Any], marker: str) -> str:
    """Look up an entry of the open paper's reference list by its marker ("12", "[12]") or by words in it."""
    _file(ctx)
    hit = _bib_entry(ctx, marker)
    if hit is None:
        raise ModelRetry(f"No reference matches {marker!r}.")
    marker_s, raw, title, year, arxiv, _pid = hit
    resolved = f"\nResolved: {title} ({year or '?'})" + (f", arXiv {arxiv}" if arxiv else "") if title else ""
    return f"[{marker_s or '?'}] {raw}{resolved}"


def get_abstract(ctx: RunContext[Any]) -> str:
    """Return the open paper's title, year, authors and abstract."""
    return abstract_text(_rt(ctx), _paper_id(ctx))


def abstract_text(rt: Any, pid: int) -> str:
    with rt.db.read() as c:
        r = c.execute(
            "SELECT title, year, authors_json, abstract FROM papers WHERE id = ?", (pid,)
        ).fetchone()
    if r is None:
        raise ModelRetry("The paper wasn't found.")
    authors = ", ".join(json.loads(r[2] or "[]")[:8])
    return f"{r[0]} ({r[1] or '?'})\n{authors}\n\n{r[3] or '(no abstract on record)'}"


# ---- library.* ----------------------------------------------------------------------------------
def library_search(ctx: RunContext[Any], query: str) -> str:
    """Search the learner's own library (titles and abstracts). Returns up to 8 papers."""
    q = fts_query(query)
    if not q:
        return "Give a few words to search for."
    with _rt(ctx).db.read() as c:
        rows = c.execute(
            "SELECT p.id, p.title, p.year FROM library_fts f JOIN papers p ON p.id = f.rowid "
            "WHERE library_fts MATCH ? AND p.is_in_library = 1 ORDER BY bm25(library_fts) LIMIT 8",
            (q,),
        ).fetchall()
    if not rows:
        return "Nothing in the library matches."
    return "\n".join(f"- {t} ({y or '?'}) [library paper {i}]" for i, t, y in rows)


def get_annotations(ctx: RunContext[Any]) -> str:
    """The learner's highlights and notes on the open paper (what they marked and wrote)."""
    return annotations_text(_rt(ctx), _paper_id(ctx))


def annotations_text(rt: Any, pid: int) -> str:
    with rt.db.read() as c:
        rows = c.execute(
            "SELECT page, tag, quote_exact, note_md FROM annotations WHERE paper_id = ? AND kind NOT IN ('thread', 'question') "
            "AND COALESCE(is_orphaned, 0) = 0 ORDER BY page, created_at LIMIT 40",
            (pid,),
        ).fetchall()
    if not rows:
        return "The learner hasn't highlighted anything in this paper yet."
    out = []
    for page, tag, quote, note in rows:
        line = f"- page {(page or 0) + 1} [{tag or 'highlight'}]: {(quote or '(area)')[:200]}"
        if note:
            line += f"\n  note: {note[:300]}"
        out.append(line)
    return "\n".join(out)


# ---- graph.* ------------------------------------------------------------------------------------
def _record_line(r: Any, local_id: int | None) -> str:
    authors = ", ".join(r.authors[:3]) + (" et al." if len(r.authors) > 3 else "")
    ids = ", ".join(
        x for x in (f"arXiv {r.arxiv_id}" if r.arxiv_id else "", f"doi {r.doi}" if r.doi else "") if x
    )
    where = f" [library paper {local_id}]" if local_id else ""
    return f"- {r.title} ({r.year or '?'}) {authors}. {ids}{where}\n  {(r.abstract or '')[:SNIPPET]}"


async def _http(ctx: RunContext[Any]) -> Any:
    from paperpath.ingest.http import CacheStore, ScholarlyHttp, credentials_from_prefs

    rt = _rt(ctx)
    s = rt.settings
    return ScholarlyHttp(
        credentials_from_prefs(rt.db),
        CacheStore(s.db_path, s.home / "cache" / "http"),
        max_retries=1,
        max_rate_limit_retries=1,
    )


def _local_id(ctx: RunContext[Any], r: Any) -> int | None:
    from paperpath.ingest.resolver import upsert

    rt = _rt(ctx)
    with rt.db.write_sync() as c:  # short write: never held across a network await
        pid = upsert(c, r)
        row = c.execute("SELECT is_in_library FROM papers WHERE id = ?", (pid,)).fetchone()
    ctx.deps.qa.known_papers[pid] = r.title
    return pid if row and row[0] else None


async def _lookup_online(ctx: RunContext[Any], identifier: str) -> Any:
    """One paper's record from OpenAlex/arXiv by arXiv id, DOI or title (None if not found). Raises
    HttpError/OSError when the databases can't be reached."""
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.ingest.records import norm_arxiv, norm_doi

    http = await _http(ctx)
    try:
        ident = identifier.strip()
        if aid := norm_arxiv(ident):
            return await Arxiv(http).by_id(aid)
        if doi := norm_doi(ident):
            return await OpenAlex(http).by_doi(doi)
        found = await OpenAlex(http).search_title(ident, limit=1)
        return found[0] if found else None
    finally:
        await http.aclose()


async def get_paper(ctx: RunContext[Any], identifier: str) -> str:
    """Look up one paper online (OpenAlex/arXiv) by arXiv id, DOI or exact title."""
    from paperpath.ingest.http import HttpError, unreachable_message

    try:
        rec = await _lookup_online(ctx, identifier)
    except (HttpError, OSError) as e:
        return unreachable_message("The paper databases", e)
    if rec is None:
        return f"No paper found for {identifier!r}."
    return _record_line(rec, _local_id(ctx, rec))


async def graph_search(ctx: RunContext[Any], query: str) -> str:
    """Search for papers online (OpenAlex) by topic or title words. Returns up to 5."""
    from paperpath.ingest.http import HttpError, unreachable_message
    from paperpath.ingest.openalex import OpenAlex

    http = await _http(ctx)
    try:
        recs = await OpenAlex(http).search_title(query, limit=5)
    except (HttpError, OSError) as e:
        return unreachable_message("The paper databases", e)
    finally:
        await http.aclose()
    if not recs:
        return "No papers found."
    return "\n".join(_record_line(r, _local_id(ctx, r)) for r in recs)


# ---- reading.cite_reading -----------------------------------------------------------------------
def path_context(ctx: RunContext[Any]) -> str:
    """Where the open paper sits on the learner's reading paths: the stage, the papers before and after
    it on the spine, and the concepts it introduces and builds on."""
    pid = _paper_id(ctx)
    with _rt(ctx).db.read() as c:
        rows = c.execute(
            "SELECT pa.id, pa.title, pa.status, n.stage_idx, n.stage_title, n.order_idx, n.is_on_spine, n.rationale "
            "FROM path_nodes n JOIN paths pa ON pa.id = n.path_id WHERE n.paper_id = ? AND pa.archived_at IS NULL "
            "ORDER BY pa.updated_at DESC LIMIT 3",
            (pid,),
        ).fetchall()
        if not rows:
            return "This paper isn't on any of the learner's reading paths."
        out = []
        for path_id, title, status, stage, stage_title, order_idx, spine, why in rows:
            seq = c.execute(
                "SELECT p.title, p.year, n.order_idx FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
                "WHERE n.path_id = ? AND n.is_on_spine = 1 ORDER BY n.order_idx",
                (path_id,),
            ).fetchall()
            before = [f"{t} ({y})" for t, y, o in seq if o < order_idx][-4:]
            after = [f"{t} ({y})" for t, y, o in seq if o > order_idx][:2]
            con = c.execute(
                "SELECT k.name, pc.role FROM paper_concepts pc JOIN concepts k ON k.id = pc.concept_id "
                "WHERE pc.paper_id = ? ORDER BY pc.role, k.name",
                (pid,),
            ).fetchall()
            intro = [n for n, r in con if r == "introduces"]
            uses = [n for n, r in con if r != "introduces"]
            lines = [
                f"Path “{title}” ({status}): stage {stage + 1} “{stage_title}”, "
                + ("on the main line." if spine else "a side paper."),
                f"Why it's there: {why}" if why else "",
                "Read before it: " + ("; ".join(before) if before else "nothing (it starts the path)."),
                "Comes next: " + ("; ".join(after) if after else "nothing (it ends the path)."),
                "Introduces: " + (", ".join(intro) or "—") + ". Builds on: " + (", ".join(uses) or "—") + ".",
            ]
            out.append("\n".join(x for x in lines if x))
    return "\n\n".join(out)


def get_concept(ctx: RunContext[Any], name: str) -> str:
    """Look up a concept from the learner's paths by name: its description, the papers that introduce
    and use it, and what it builds on."""
    from paperpath.services.paths import find_concept
    from paperpath.services.paths import get_concept as load

    with _rt(ctx).db.read() as c:
        cid = find_concept(c, name)
        if cid is None:
            return f"No concept called {name!r} on the learner's paths. Explain it from general knowledge."
        k = load(c, cid)

    def titles(xs: list[dict[str, Any]]) -> str:
        return "; ".join(f"{x['title']} ({x['year']})" for x in xs[:5]) or "—"

    return "\n".join(
        [
            f"{k['name']}: {k['description'] or '(no description yet)'}",
            f"Introduced by: {titles(k['papers'].get('introduces', []))}",
            f"Used by: {titles(k['papers'].get('uses', []) + k['papers'].get('improves', []))}",
            "Builds on: " + (", ".join(x["name"] for x in k["prerequisites"]) or "—"),
        ]
    )


def cite_reading(
    ctx: RunContext[Any],
    kind: Literal["section", "paper", "concept"],
    target: str,
    reason: str = "",
    page: int | None = None,
) -> str:
    """Attach a "read this" chip under your answer.

    kind="section": target is a section of the open paper ("3.2" or its title).
    kind="paper": target is a paper's title, arXiv id or DOI (look it up first if unsure); page (1-based)
    opens it at that page, e.g. a passage read_cited_paper found.
    kind="concept": target is a concept name.
    reason: a few words on why it helps.
    """
    qa = ctx.deps.qa
    ref: dict[str, Any] = {"kind": kind, "reason": reason[:200]}
    if kind == "section":
        f = _file(ctx)
        s = paper_text.find_section(_secs(f, ctx), target)
        if s is None:
            raise ModelRetry(f"No section matches {target!r}; call get_outline for the list.")
        ref.update(label=s["title"], section_id=s["id"], page=s["page_start"] or 0)
    elif kind == "paper":
        ref.update(_paper_ref(ctx, target))
        if page and page >= 1:
            ref["page"] = int(page) - 1  # 0-based, like a section chip's
    else:
        from paperpath.services.paths import find_concept

        with _rt(ctx).db.read() as c:
            cid = find_concept(c, target)
        ref.update(label=target.strip()[:80], **({"concept_id": cid} if cid else {}))
    key = (ref["kind"], ref.get("section_id") or ref.get("paper_id") or ref["label"])
    if key in qa.ref_keys:
        return "Already attached."
    if len(qa.refs) >= 6:
        return "You've attached enough chips; finish the answer."
    qa.ref_keys.add(key)
    qa.refs.append(ref)
    qa.emit_ref(ref)
    return f"Attached: {ref['label']}"


def _paper_ref(ctx: RunContext[Any], target: str) -> dict[str, Any]:
    from paperpath.ingest.records import norm_arxiv, norm_doi, title_norm

    t = target.strip()
    rt = _rt(ctx)
    with rt.db.read() as c:
        row = None
        if aid := norm_arxiv(t):
            row = c.execute(
                "SELECT id, title, year, arxiv_id, is_in_library FROM papers WHERE arxiv_id = ?", (aid,)
            ).fetchone()
        elif doi := norm_doi(t):
            row = c.execute(
                "SELECT id, title, year, arxiv_id, is_in_library FROM papers WHERE doi = ?", (doi,)
            ).fetchone()
        if row is None:
            row = c.execute(
                "SELECT id, title, year, arxiv_id, is_in_library FROM papers WHERE title_norm = ? "
                "ORDER BY is_in_library DESC LIMIT 1",
                (title_norm(t),),
            ).fetchone()
    if row is None:
        return {"label": t[:120]}
    pid, title, year, arxiv, in_lib = row
    return {"label": title, "paper_id": pid, "year": year, "arxiv_id": arxiv, "in_library": bool(in_lib)}


# ---- cited papers and the web -------------------------------------------------------------------
CITED_WAIT_S = 75.0  # how long read_cited_paper waits for a download and its parsing
CITED_POLL_S = 1.0


def passage_link(paper_id: int, page0: int) -> str:
    """The in-app link to a page of a paper in the reader (answers hyperlink passages with it)."""
    return f"/read/{paper_id}?page={page0 + 1}"


def _bib_query(raw: str) -> str:
    """What to look a reference-list entry up by: its arXiv id or DOI if it gives one, else its title.
    (Seen live: the whole entry, authors and venue included, found nothing online.)"""
    from paperpath.ingest.bib_link import guess_title
    from paperpath.ingest.identify import find_arxiv_id, find_doi

    arxiv = find_arxiv_id("", raw)
    if arxiv:
        return arxiv[0]
    return find_doi(raw) or guess_title(raw)


async def _cited_paper_id(ctx: RunContext[Any], reference: str) -> int | None:
    """Which paper `reference` means: a marker of the open paper's reference list ("[12]"), or a title,
    arXiv id or DOI. Looked up in the reference list, then the database, then online (which adds it)."""
    from paperpath.ingest.http import HttpError

    ref = reference.strip()
    if re.fullmatch(r"\[?\s*\d+[a-z]?\s*\]?", ref):  # a marker: only the reference list knows it
        hit = _bib_entry(ctx, ref)
        if hit is None:
            return None
        if hit[5]:
            return int(hit[5])
        ref = _bib_query(hit[1] or "")  # unresolved: look it up by what the reference names
    else:
        known = _paper_ref(ctx, ref).get("paper_id")
        if known:
            return int(known)
        hit = _bib_entry(ctx, ref)
        if hit is not None and hit[5]:
            return int(hit[5])
    try:
        rec = await _lookup_online(ctx, ref[:300])
    except (HttpError, OSError):
        return None
    if rec is None:
        return None
    _local_id(ctx, rec)  # adds the record to the database
    return _paper_ref(ctx, rec.arxiv_id or rec.title).get("paper_id")


async def _wait_for_text(rt: Any, paper_id: int, job_id: str | None) -> tuple[dict[str, Any] | None, str]:
    """The paper's parsed file once its download (job_id) and parsing finish, or (None, why not)."""
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + CITED_WAIT_S
    while True:
        f = _parsed_file(rt, paper_id)
        if f is not None:
            return f, ""
        if job_id:
            with rt.db.read() as c:
                row = c.execute("SELECT status, error FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row and row[0] in ("failed", "cancelled"):
                return None, row[1] or "the download failed"
        if loop.time() >= deadline:
            return None, "the download is still queued or running (it continues in the background)"
        await asyncio.sleep(CITED_POLL_S)


async def read_cited_paper(ctx: RunContext[Any], reference: str, question: str) -> str:
    """Read a paper the open paper cites (or any paper) to answer a question from it.

    reference: its marker in the open paper's reference list ("12" or "[12]"), or its title, arXiv id or DOI.
    question: what you need from it.
    Downloads the paper into the learner's library when it isn't there (this can take up to a minute), then
    returns its most relevant passages, each with its page and a link to that page in the reader. Hyperlink
    what you use from it with those links.
    """
    from paperpath.services import library

    rt = _rt(ctx)
    pid = await _cited_paper_id(ctx, reference)
    if pid is None:
        return f"Couldn't identify {reference!r}. Try its exact title, or web_search for it."
    with rt.db.read() as c:
        title, year, abstract = c.execute(
            "SELECT title, year, abstract FROM papers WHERE id = ?", (pid,)
        ).fetchone()
    head = f"{title} ({year or '?'}) — library paper {pid}, link {passage_link(pid, 0)}"
    f = _parsed_file(rt, pid)
    if f is None:
        try:
            job = await library.request_pdf(rt, pid)
        except LookupError:
            job = None
        with rt.db.read() as c:
            src = c.execute("SELECT arxiv_id, oa_pdf_url FROM papers WHERE id = ?", (pid,)).fetchone()
        if job is None and not (src and library.pdf_sources(src[0], src[1])):
            f, why = _parsed_file(rt, pid), "no open-access PDF is known (the learner can upload it)"
        else:
            f, why = await _wait_for_text(rt, pid, job)
        if f is None:
            return f"{head}\nIts full text isn't available: {why}.\nAbstract: {(abstract or 'none known')[:1200]}"
    found = _passages(rt, f, question, 4)
    if not found:
        return f"{head}\nNothing in it matched; its abstract: {(abstract or 'none known')[:1200]}"
    return (
        head
        + "\n\n"
        + "\n\n---\n\n".join(
            f"[§ {sec}, page {page + 1}, link {passage_link(pid, page)}]\n{text[:900]}"
            for page, sec, text in found
        )
    )


def _searched(text: str) -> str:
    """A web search reply must name its sources (a reply without links didn't really search)."""
    if "http" not in text:
        raise ValueError("the reply named no web sources")
    return text


async def web_search(ctx: RunContext[Any], query: str) -> str:
    """Search the web for background the paper doesn't give (definitions, other work, explanations
    elsewhere). Returns a short summary with its source links. Slower than the paper tools: use it when
    they aren't enough."""
    from paperpath.agents.deps import BaseDeps, Input
    from paperpath.agents.web_search import searcher

    rt = _rt(ctx)
    source = "the paper" if getattr(ctx.deps, "paper", None) is not None else "the discussion"
    s = searcher(
        rt.factory,
        "reader_web_search",
        _searched,
        whose="the Ask provider",
        reply="reply with what you found and the links you found it at",
    )
    if s.run is None:
        return f"Web search isn't available ({s.reason}). Answer from {source} and what you know."
    try:
        return await s.run(BaseDeps(input=Input(question=query[:500])))
    except ValueError as e:
        return f"The web search found nothing usable ({e}). Answer from {source} and what you know."


# ---- capabilities -------------------------------------------------------------------------------
@dataclass
class PaperTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset(
            [get_outline, get_section, get_page_text, search_paper, get_reference, get_abstract]
        )


@dataclass
class LibraryTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return _library_toolset()


def _library_toolset() -> FunctionToolset[Any]:
    ts: FunctionToolset[Any] = FunctionToolset()
    ts.add_function(library_search, name="library_search")
    ts.add_function(get_annotations, name="get_annotations")
    return ts


@dataclass
class GraphTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        ts: FunctionToolset[Any] = FunctionToolset()
        ts.add_function(get_paper, name="get_paper")
        ts.add_function(graph_search, name="search_papers_online")
        ts.add_function(path_context, name="path_context")
        ts.add_function(get_concept, name="get_concept")
        return ts


@dataclass
class ResearchTools(AbstractCapability[Any]):
    """Beyond the open paper: read the papers it cites, and search the web."""

    def get_toolset(self) -> Any:
        return FunctionToolset([read_cited_paper, web_search])


@dataclass
class ReadingTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([cite_reading])
