"""ScholarSearchTools: the path builder's topic step searches the paper databases before it commits.

Three tools, all through the build's own sources (`ctx.deps.services`, a `ScholarSearch`): the scholarly
search the build will use (OpenAlex, or Semantic Scholar with a key), arXiv search, and an exact title
check. The model sees what the databases actually return, so it can drop names nobody uses and confirm a
landmark exists before the build depends on it. Every query is logged for the build log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import FunctionToolset

HITS = 8
ABSTRACT = 160


@dataclass
class ScholarSearch:
    """What the tools search through (set on PathBuildDeps.services by the path builder)."""

    scholar: Any
    arxiv: Any = None
    searches: list[str] = field(default_factory=list)  # "OpenAlex: query (8)" lines for the build log


def _svc(ctx: RunContext[Any]) -> ScholarSearch:
    s = ctx.deps.services
    if not isinstance(s, ScholarSearch):
        raise ModelRetry("Paper search isn't available in this run; answer from what you know.")
    return s


def _line(r: Any) -> str:
    cites = f", {r.citation_count} citations" if r.citation_count is not None else ""
    arx = f", arXiv {r.arxiv_id}" if r.arxiv_id else ""
    return f"- {r.title} ({r.year or '?'}{cites}{arx}). {(r.abstract or '')[:ABSTRACT]}"


def _src(s: ScholarSearch) -> str:
    return "Semantic Scholar" if getattr(s.scholar, "name", "") == "s2" else "OpenAlex"


async def search_papers(ctx: RunContext[Any], query: str) -> str:
    """Search the scholarly database the path will be built from. Returns the top papers with year and
    citation count. Use it to see which words the field actually uses and which papers come up."""
    s = _svc(ctx)
    q = query.strip()[:200]
    try:
        recs = await s.scholar.search(q, HITS)
    except Exception as e:  # a network failure is an answer, not a crash
        s.searches.append(f"{_src(s)}: {q} (failed)")
        return f"Search failed ({type(e).__name__}); continue without it."
    s.searches.append(f"{_src(s)}: {q} ({len(recs)})")
    return "\n".join(_line(r) for r in recs[:HITS]) or "No papers found."


async def search_arxiv(ctx: RunContext[Any], query: str) -> str:
    """Search arXiv (newest and preprint-heavy fields). Plain words; returns titles, years and ids."""
    s = _svc(ctx)
    if s.arxiv is None:
        return "arXiv search isn't available in this run."
    q = query.strip()[:200]
    try:
        recs = await s.arxiv.search(f'all:"{q}"', max_results=HITS)
    except Exception as e:
        s.searches.append(f"arXiv: {q} (failed)")
        return f"Search failed ({type(e).__name__}); continue without it."
    s.searches.append(f"arXiv: {q} ({len(recs)})")
    return "\n".join(_line(r) for r in recs[:HITS]) or "No papers found."


async def check_title(ctx: RunContext[Any], title: str) -> str:
    """Check that a paper with exactly this title exists. Returns the record, or says it wasn't found."""
    s = _svc(ctx)
    t = title.strip()[:300]
    try:
        rec = await s.scholar.match(t)
    except Exception as e:
        return f"Check failed ({type(e).__name__})."
    s.searches.append(f"check: {t[:60]} ({'found' if rec else 'not found'})")
    return _line(rec) if rec else f"No paper titled {t!r} was found. Don't list it as a landmark."


@dataclass
class ScholarSearchTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        # only when the run brings its sources: an expansion's topic step searches nothing (M18 §18.2.6)
        return FunctionToolset([search_papers, search_arxiv, check_title]).filtered(
            lambda ctx, _tool: isinstance(getattr(ctx.deps, "services", None), ScholarSearch)
        )
