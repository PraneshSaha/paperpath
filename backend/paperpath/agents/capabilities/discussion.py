"""Tools for research agents in discussions (docs/phases/M10.md §10.2 Tools).

Each group is a capability the learner allows per agent (services/agents.TOOL_GROUPS). They reuse the
reader's code (reader.py) but take a paper id instead of an open paper, limited to the discussion's papers.
Everything they return is wrapped as untrusted by the agent's UntrustedContent. None of them changes the
journal, experiments, runs or the question bank; paper lookups may add paper records to the library and
`read_paper` may download an open-access PDF (said in the UI).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import FunctionToolset

from paperpath.agents.capabilities import reader as rd


def _scope_paper(ctx: RunContext[Any], paper_id: int) -> int:
    allowed = tuple(getattr(ctx.deps.scope, "paper_ids", ()) or ())
    if int(paper_id) not in allowed:
        known = ", ".join(str(p) for p in allowed) or "none"
        raise ModelRetry(f"Paper {paper_id} isn't in this discussion. Its papers: {known} (see list_papers).")
    return int(paper_id)


# ---- papers in this discussion -------------------------------------------------------------------
def list_papers(ctx: RunContext[Any]) -> str:
    """The papers linked to this discussion, with their ids (use the id with the other paper tools)."""
    ids = tuple(getattr(ctx.deps.scope, "paper_ids", ()) or ())
    if not ids:
        return "No papers are linked to this discussion."
    with rd._rt(ctx).db.read() as c:
        rows = c.execute(
            f"SELECT id, title, year FROM papers WHERE id IN ({','.join('?' * len(ids))}) ORDER BY year, title",
            ids,
        ).fetchall()
    return "\n".join(f"- paper {i}: {t} ({y or '?'})" for i, t, y in rows)


def paper_outline(ctx: RunContext[Any], paper_id: int) -> str:
    """One discussion paper's sections in order, with the page each starts on."""
    rt = rd._rt(ctx)
    return rd.outline_text(rt, rd.file_of(rt, _scope_paper(ctx, paper_id)))


def paper_section(ctx: RunContext[Any], paper_id: int, section: str) -> str:
    """The text of one section of a discussion paper, by number ("3.2") or title ("Method")."""
    rt = rd._rt(ctx)
    return rd.section_text_of(rt, rd.file_of(rt, _scope_paper(ctx, paper_id)), section)


def search_paper_text(ctx: RunContext[Any], paper_id: int, query: str) -> str:
    """The passages of a discussion paper most relevant to a query, each with its page and a link to that
    page in the reader. Hyperlink what you use with those links."""
    rt = rd._rt(ctx)
    pid = _scope_paper(ctx, paper_id)
    return rd.passages_text(rt, rd.file_of(rt, pid), pid, query)


def paper_abstract(ctx: RunContext[Any], paper_id: int) -> str:
    """A discussion paper's title, year, authors and abstract."""
    return rd.abstract_text(rd._rt(ctx), _scope_paper(ctx, paper_id))


# ---- library ----------------------------------------------------------------------------------------
def paper_highlights(ctx: RunContext[Any], paper_id: int) -> str:
    """The learner's highlights and notes on a paper in their library (what they marked and wrote)."""
    return rd.annotations_text(rd._rt(ctx), int(paper_id))


# ---- cited papers -----------------------------------------------------------------------------------
async def read_paper(ctx: RunContext[Any], reference: str, question: str) -> str:
    """Read any paper to answer a question from it.

    reference: its title, arXiv id or DOI. question: what you need from it.
    Downloads the paper into the learner's library when it isn't there (this can take up to a minute), then
    returns its most relevant passages, each with its page and a link to that page in the reader.
    """
    return await rd.read_cited_paper(ctx, reference, question)


# ---- journal ----------------------------------------------------------------------------------------
def _entry_line(e: dict[str, Any]) -> str:
    when = e["created_at"][:16].replace("T", " ")
    where = (
        f" · experiment {e['experiment']['id']} “{e['experiment']['title']}”" if e.get("experiment") else ""
    )
    if e["kind"] == "run" and e.get("run"):
        r = e["run"]
        facts = ", ".join(x for x in (r["status"], r.get("runner") or "", f"{r['seconds']:.0f} s" if r.get("seconds") else "",
                                      f"${r['cost']:.2f}" if r.get("cost") else "") if x)  # fmt: skip
        tail = "\n    ".join((r.get("log_tail") or [])[-20:])
        body = (
            f"run {r['id']} ({facts})"
            + (f"\n    {tail}" if tail else "")
            + (f"\n  note: {e['body']}" if e.get("body") else "")
        )
    else:
        src = e.get("source") or {}
        who = (
            f" (saved from {src['agent']} in a discussion)"
            if src.get("agent")
            else (" (a saved summary)" if src else "")
        )
        body = f"note{who}: {e.get('body') or ''}"
    return f"- {when}{where}: {body[:3000]}"


def journal_entries(ctx: RunContext[Any], since: str, until: str) -> str:
    """The learner's journal entries between two dates (YYYY-MM-DD, both inclusive), oldest first: notes,
    and runs with their status, cost and last log lines. At most 60."""
    from paperpath.services import experiments as ex

    rt = rd._rt(ctx)
    with rt.db.read() as c:
        es = ex.entries(c, rt.settings.home, since=since[:10], until=until[:10], limit=60)
    if not es:
        return f"No journal entries between {since} and {until}."
    return "\n".join(_entry_line(e) for e in reversed(es))


def experiment(ctx: RunContext[Any], experiment_id: str) -> str:
    """One experiment: hypothesis, status, command, papers, files, and its recent runs and notes."""
    from paperpath.services import experiments as ex

    rt = rd._rt(ctx)
    try:
        with rt.db.read() as c:
            e = ex.get(c, rt.settings.home, experiment_id)
            es = ex.entries(c, rt.settings.home, experiment_id=experiment_id, limit=20)
    except ex.ExperimentError:
        raise ModelRetry(f"No experiment {experiment_id!r}.") from None
    folder = ex.folder(rt.settings.home, experiment_id)
    files = sorted(
        str(p.relative_to(folder))
        for p in folder.rglob("*")
        if p.is_file() and "runs" not in p.relative_to(folder).parts
    )[:40]
    papers = "; ".join(f"{p['title']} ({p['year'] or '?'})" for p in e["papers"]) or "none"
    head = (f"Experiment {e['id']}: {e['title']}\nStatus: {e['status']} · command: {e['command']}\n"
            f"Hypothesis: {e['hypothesis'] or '(none)'}\nPapers: {papers}\nFiles: {', '.join(files) or 'none'}")  # fmt: skip
    return (
        head
        + "\n\nRecent journal (oldest first):\n"
        + ("\n".join(_entry_line(x) for x in reversed(es)) or "(none)")
    )


def read_experiment_file(ctx: RunContext[Any], experiment_id: str, path: str) -> str:
    """The text of one file of an experiment (its code, requirements, configs), up to 20,000 characters."""
    from paperpath.services import experiments as ex

    rt = rd._rt(ctx)
    folder = ex.folder(rt.settings.home, experiment_id).resolve()
    target = (folder / path).resolve()
    if folder not in target.parents or not target.is_file() or "runs" in target.relative_to(folder).parts:
        raise ModelRetry(f"No file {path!r} in experiment {experiment_id}.")
    data = target.read_bytes()[:20_000]
    if b"\0" in data:
        return f"{path} is a binary file."
    return data.decode("utf-8", errors="replace")


def question(ctx: RunContext[Any], question_id: str) -> str:
    """One question or experiment idea from the learner's question bank: text, status, notes, papers."""
    rt = rd._rt(ctx)
    with rt.db.read() as c:
        r = c.execute(
            "SELECT id, kind, text, status, notes, source_quote FROM research_items WHERE id = ?",
            (question_id,),
        ).fetchone()
        if r is None:
            raise ModelRetry(f"No question {question_id!r}.")
        papers = c.execute(
            "SELECT p.title, p.year FROM research_item_papers x JOIN papers p ON p.id = x.paper_id WHERE x.item_id = ?",
            (question_id,),
        ).fetchall()
    out = {"id": r[0], "kind": r[1], "text": r[2], "status": r[3], "notes": r[4] or "", "quote": r[5] or "",
           "papers": [f"{t} ({y or '?'})" for t, y in papers]}  # fmt: skip
    return json.dumps(out, ensure_ascii=False, indent=1)


# ---- capabilities -------------------------------------------------------------------------------------
@dataclass
class JournalTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([journal_entries, experiment, read_experiment_file, question])


@dataclass
class DiscussionPaperTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([list_papers, paper_outline, paper_section, search_paper_text, paper_abstract])


@dataclass
class DiscussionLibraryTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        ts: FunctionToolset[Any] = FunctionToolset()
        ts.add_function(rd.library_search, name="library_search")
        ts.add_function(paper_highlights, name="paper_highlights")
        return ts


@dataclass
class LookupTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        ts: FunctionToolset[Any] = FunctionToolset()
        ts.add_function(rd.get_paper, name="get_paper")
        ts.add_function(rd.graph_search, name="search_papers_online")
        return ts


@dataclass
class CitedPaperTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([read_paper])


@dataclass
class WebSearchTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([rd.web_search])


# tool name → (group, sends a query out of this machine); the engine shows network calls on the turn
TOOL_INFO: dict[str, tuple[str, bool]] = {
    "journal_entries": ("journal", False), "experiment": ("journal", False),
    "read_experiment_file": ("journal", False), "question": ("journal", False),
    "list_papers": ("papers", False), "paper_outline": ("papers", False), "paper_section": ("papers", False),
    "search_paper_text": ("papers", False), "paper_abstract": ("papers", False),
    "library_search": ("library", False), "paper_highlights": ("library", False),
    "get_paper": ("lookup", True), "search_papers_online": ("lookup", True),
    "read_paper": ("cited", True), "web_search": ("web", True),
}  # fmt: skip
