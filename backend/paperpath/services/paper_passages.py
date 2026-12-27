"""The paper's passages for an agent that cites them (M14 pass scores, M16 mechanism suggestions).

- `readable()`: the paper's current file when its text can be searched, else `Unreadable(reason)`; each
  caller wraps the reason in its own error.
- `retrieve()`: the top passages per query, deduplicated, numbered from 1 and capped by count and characters.
- `quote_span()`: a model's quote checked against the passage it names (a made-up quote has no span).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger(__name__)

PER_QUERY = 3
MAX_PASSAGES = 12
MAX_CHARS = 16_000
PASSAGE_CHARS = 1_600


class Unreadable(Exception):
    """Why the paper's text can't be used (no PDF, scanned, still being read, unreadable)."""


def readable(c: Any, paper_id: int) -> dict[str, Any]:
    """The paper's current file, if its text can be searched; else Unreadable with the reason."""
    from paperpath.services import library

    f = library.current_file(c, paper_id)
    st = (f or {}).get("parse_status")
    if f is None or st == "missing":
        raise Unreadable("This paper has no PDF, so answers can't be checked against it.")
    if st in ("parsed", "partial"):
        return f
    if st == "no_text":
        raise Unreadable("This PDF has no text layer (scanned), so answers can't be checked against it.")
    if st in ("queued", "parsing", "confirmed"):
        raise Unreadable("The PDF is still being read. Try again in a minute.")
    raise Unreadable("This PDF couldn't be read, so answers can't be checked against it.")


async def retrieve(
    rt: Any,
    f: dict[str, Any],
    queries: list[str],
    *,
    per_query: int = PER_QUERY,
    max_passages: int = MAX_PASSAGES,
    max_chars: int = MAX_CHARS,
) -> list[dict[str, Any]]:
    """Top passages per query, in query order: [{n, page0, section, text}], deduplicated and capped."""
    from paperpath.agents.capabilities.reader import _passages as search

    seen: set[tuple[int, str]] = set()
    out: list[dict[str, Any]] = []
    chars = 0
    for query in queries:
        query = query.strip()
        if not query:
            continue
        try:
            found = await asyncio.to_thread(search, rt, f, query, per_query)
        except Exception:
            log.debug("passage search failed", exc_info=True)
            found = []
        for page0, section, text in found:
            k = (page0, text[:80])
            if k in seen:
                continue
            text = text[:PASSAGE_CHARS]
            if len(out) >= max_passages or chars + len(text) > max_chars:
                return out
            seen.add(k)
            chars += len(text)
            out.append({"n": len(out) + 1, "page0": int(page0), "section": section or "", "text": text})
    return out


def quote_span(quote: str, passage: dict[str, Any] | None) -> Any:
    """The quote's verified span in the passage it names, or None (no passage, no quote, or made up)."""
    from paperpath.services.answers import verified_span

    if not passage or not quote:
        return None
    return verified_span(quote, passage["text"])
