"""ProbeTools: paper tools over an in-memory fixture paper (M0 spikes; real PaperTools land in M1/M2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import FunctionToolset


def _fixture(ctx: RunContext[Any]) -> Any:
    fx = getattr(ctx.deps, "fixture", None)
    if fx is None:
        raise ModelRetry("No paper is loaded.")
    return fx


def get_outline(ctx: RunContext[Any]) -> str:
    """List the paper's section titles in order."""
    fx = _fixture(ctx)
    return "\n".join(f"{i + 1}. {s}" for i, s in enumerate(fx.sections))


def get_abstract(ctx: RunContext[Any]) -> str:
    """Return the paper's title, year and abstract."""
    fx = _fixture(ctx)
    return f"{fx.title} ({fx.year})\n\n{fx.abstract}"


def get_page_text(ctx: RunContext[Any], page: int) -> str:
    """Return the full text of one page of the paper (1-based page number)."""
    fx = _fixture(ctx)
    for p in fx.pages:
        if p.page == page:
            return str(p.text)
    raise ModelRetry(f"Page {page} does not exist; the paper has pages 1-{len(fx.pages)}.")


def search_paper(ctx: RunContext[Any], query: str) -> str:
    """Find pages whose text mentions the query words; returns page numbers with a snippet."""
    fx = _fixture(ctx)
    words = [w.lower() for w in query.split() if len(w) > 2]
    hits = []
    for p in fx.pages:
        t = p.text.lower()
        score = sum(t.count(w) for w in words)
        if score:
            hits.append((score, p.page, p.text[:160]))
    hits.sort(reverse=True)
    return "\n".join(f"page {pg}: {snip}…" for _, pg, snip in hits[:3]) or "no matches"


@dataclass
class ProbeTools(AbstractCapability[Any]):
    def get_toolset(self) -> Any:
        return FunctionToolset([get_outline, get_abstract, get_page_text, search_paper])
