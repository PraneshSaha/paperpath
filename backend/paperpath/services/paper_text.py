"""Read a paper's canonical text (pypdfium2's, the one annotations and chunks are offset into).

The full text isn't stored: pages are re-extracted on demand through the page cache (~1 ms a page),
and `paper_files.page_offsets_json` maps document offsets to pages (pages are joined with "\\n").
Everything returned here is paper text, so callers must treat it as UNTRUSTED.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from paperpath.ingest.pdf_text import PAGES

PARAGRAPH_MAX = 1200  # chars of context around an anchor
_BREAK = re.compile(r"\n\s*\n|(?<=[.!?])\n(?=[A-Z0-9])")


def _offsets(file: dict[str, Any]) -> list[int]:
    return list(json.loads(file.get("page_offsets_json") or "[]"))


def page_text(file: dict[str, Any], page: int) -> str:
    """Text of one page (0-based index)."""
    return PAGES.get(Path(file["path"]), page).text


def span(file: dict[str, Any], start: int, end: int) -> str:
    """Canonical text in [start, end), assembled from the pages it covers."""
    offs = _offsets(file)
    if not offs or end <= start:
        return ""
    out: list[str] = []
    for i, off in enumerate(offs):
        text = page_text(file, i)
        lo, hi = off, off + len(text) + 1  # + the "\n" joining pages
        if hi <= start:
            continue
        if lo >= end:
            break
        piece = (text + "\n")[max(0, start - lo) : min(len(text) + 1, end - lo)]
        out.append(piece)
    return "".join(out)


def anchor_context(file: dict[str, Any], offset: int | None, quote: str, page: int | None) -> str:
    """The paragraph around an anchor, capped at PARAGRAPH_MAX chars.

    Falls back to the anchor's page when the offset is unknown (e.g. an area anchor).
    """
    if offset is None:
        if page is None:
            return ""
        return page_text(file, page)[:PARAGRAPH_MAX]
    lo = max(0, offset - PARAGRAPH_MAX)
    window = span(file, lo, offset + len(quote) + PARAGRAPH_MAX)
    at = offset - lo
    starts = [m.end() for m in _BREAK.finditer(window, 0, at)]
    begin = starts[-1] if starts else 0
    nxt = _BREAK.search(window, at + len(quote))
    finish = nxt.start() if nxt else len(window)
    para = window[begin:finish].strip()
    if len(para) > PARAGRAPH_MAX:  # a page with no paragraph breaks: centre on the quote
        mid = at - begin + len(quote) // 2
        a = max(0, mid - PARAGRAPH_MAX // 2)
        para = para[a : a + PARAGRAPH_MAX]
    return para


def sections(c: sqlite3.Connection, file_id: int) -> list[dict[str, Any]]:
    rows = c.execute(
        "SELECT id, idx, title, level, page_start, page_end, char_start, char_end FROM sections "
        "WHERE paper_file_id = ? ORDER BY idx",
        (file_id,),
    ).fetchall()
    keys = ("id", "idx", "title", "level", "page_start", "page_end", "char_start", "char_end")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def section_for_offset(
    secs: list[dict[str, Any]], offset: int | None, page: int | None
) -> dict[str, Any] | None:
    """The innermost section containing an offset (or, failing that, starting on/before a page)."""
    best = None
    for s in secs:
        if offset is not None and s["char_start"] is not None and s["char_start"] <= offset:
            if s["char_end"] is None or offset < s["char_end"]:
                best = s
        elif offset is None and page is not None and s["page_start"] is not None and s["page_start"] <= page:
            best = s
    return best


def find_section(secs: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """Match a section by number ("3", "3.2"), exact title, or title substring (case-insensitive)."""
    q = name.strip().lower().removeprefix("section").removeprefix("§").strip()
    if not q:
        return None
    for s in secs:
        t = (s["title"] or "").lower()
        if t == q or t.split(" ", 1)[0].rstrip(".") == q:
            return s
    for s in secs:
        if q in (s["title"] or "").lower():
            return s
    return None


def section_text(file: dict[str, Any], sec: dict[str, Any], secs: list[dict[str, Any]]) -> str:
    """A section's own text plus its subsections (until the next section at the same or higher level)."""
    start = sec["char_start"] or 0
    end = None
    after = False
    for s in secs:
        if s["id"] == sec["id"]:
            after = True
            continue
        if after and (s["level"] or 1) <= (sec["level"] or 1):
            end = s["char_start"]
            break
    if end is None:
        offs = _offsets(file)
        end = (offs[-1] + len(page_text(file, len(offs) - 1)) + 1) if offs else start
    return span(file, start, end)
