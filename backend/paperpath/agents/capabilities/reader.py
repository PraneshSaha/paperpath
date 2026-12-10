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


def _file(ctx: RunContext[Any]) -> dict[str, Any]:
    from paperpath.services import library

    with _rt(ctx).db.read() as c:
        f = library.current_file(c, _paper_id(ctx))
    if f is None or f.get("parse_status") not in ("parsed", "partial"):
        raise ModelRetry("This paper's text isn't available (it has no parsed PDF).")
    return f


def _secs(f: dict[str, Any], ctx: RunContext[Any]) -> list[dict[str, Any]]:
    with _rt(ctx).db.read() as c:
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
    f = _file(ctx)
    secs = _secs(f, ctx)
    if not secs:
        return f"No outline was found. The paper has {f.get('page_count') or '?'} pages; use get_page_text."
    return "\n".join(
        f"{'  ' * max(0, (s['level'] or 1) - 1)}{s['title']} (page {(s['page_start'] or 0) + 1})"
        for s in secs
    )


def get_section(ctx: RunContext[Any], section: str) -> str:
    """Return the text of one section of the open paper, by number ("3.2") or title ("Method")."""
    f = _file(ctx)
    secs = _secs(f, ctx)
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


def search_paper(ctx: RunContext[Any], query: str, k: int = 5) -> str:
    """Find the passages of the open paper most relevant to a query (keyword + meaning search).

    Returns up to k passages with their section and page.
    """
    from paperpath.ingest import embed as embed_mod
    from paperpath.jobs.library_jobs import embedder_for

    f = _file(ctx)
    k = max(1, min(int(k), 8))
    rt = _rt(ctx)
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
        return "No passages matched. Try other words, or read a section with get_section."
    with rt.db.read() as c:
        rows = {
            int(r[0]): r
            for r in c.execute(
                f"SELECT c.id, c.page, c.text, s.title FROM chunks c LEFT JOIN sections s ON s.id = c.section_id "
                f"WHERE c.id IN ({','.join('?' * len(ids))})",
                ids,
            )
        }
    out = []
    for i in ids:
        if i in rows:
            _, page, text, title = rows[i]
            out.append(f"[§ {title or '?'}, page {(page or 0) + 1}]\n{text.strip()[:900]}")
    return "\n\n---\n\n".join(out)


def get_reference(ctx: RunContext[Any], marker: str) -> str:
    """Look up an entry of the open paper's reference list by its marker ("12", "[12]") or by words in it."""
    f = _file(ctx)
    m = marker.strip().strip("[]").strip()
    with _rt(ctx).db.read() as c:
        rows = c.execute(
            "SELECT b.marker, b.raw_text, p.title, p.year, p.arxiv_id FROM bib_entries b "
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
    if hit is None:
        raise ModelRetry(f"No reference matches {marker!r}.")
    marker_s, raw, title, year, arxiv = hit
    resolved = f"\nResolved: {title} ({year or '?'})" + (f", arXiv {arxiv}" if arxiv else "") if title else ""
    return f"[{marker_s or '?'}] {raw}{resolved}"


def get_abstract(ctx: RunContext[Any]) -> str:
    """Return the open paper's title, year, authors and abstract."""
    pid = _paper_id(ctx)
    with _rt(ctx).db.read() as c:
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
    pid = _paper_id(ctx)
    with _rt(ctx).db.read() as c:
        rows = c.execute(
            "SELECT page, tag, quote_exact, note_md FROM annotations WHERE paper_id = ? AND kind <> 'thread' "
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


async def get_paper(ctx: RunContext[Any], identifier: str) -> str:
    """Look up one paper online (OpenAlex/arXiv) by arXiv id, DOI or exact title."""
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import HttpError, unreachable_message
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.ingest.records import norm_arxiv, norm_doi

    http = await _http(ctx)
    try:
        ident = identifier.strip()
        if aid := norm_arxiv(ident):
            rec = await Arxiv(http).by_id(aid)
        elif doi := norm_doi(ident):
            rec = await OpenAlex(http).by_doi(doi)
        else:
            found = await OpenAlex(http).search_title(ident, limit=1)
            rec = found[0] if found else None
    except (HttpError, OSError) as e:
        return unreachable_message("The paper databases", e)
    finally:
        await http.aclose()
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
    ctx: RunContext[Any], kind: Literal["section", "paper", "concept"], target: str, reason: str = ""
) -> str:
    """Attach a "read this" chip under your answer.

    kind="section": target is a section of the open paper ("3.2" or its title).
    kind="paper": target is a paper's title, arXiv id or DOI (look it up first if unsure).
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
class ReadingTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([cite_reading])
