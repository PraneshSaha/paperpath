"""Question marks on the page (docs/phases/M13.md).

A reader question is pinned to its passage by an annotation of kind `question`; several questions can share
one pin (`research_items.annotation_id`), each still its own item. The reader paints one mark per passage:
pins on the same page and file version that overlap on their per-line boxes merge into one group, keyed by
the oldest pin.

Old reader questions (saved before M13, no pin) are placed best effort when the reader opens their paper: a
unique exact match of the quote on its page (then the pages either side), or a strict fuzzy match for long
quotes. Anything weaker gets no mark: a wrong mark is worse than none. `pin_tried_sha` records the file
version searched, so a new version is tried again.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
from rapidfuzz import fuzz

from paperpath.ingest.pdf_text import PAGES, PageText, clean, cleaned_with_map
from paperpath.services import annotations as ann
from paperpath.services import research_items as items_svc

MAX_LINES = 12  # a chain of overlapping selections is one mark, up to this many lines
FUZZY_MIN = 92
FUZZY_MIN_CHARS = 24


# ---- grouping -------------------------------------------------------------------------------------------
def _overlap(a: list[float], b: list[float]) -> bool:
    """Same line and touching sideways: x-overlap above 0, y-overlap ≥ 50% of the shorter box."""
    ax0, ax1 = sorted((a[0], a[2]))
    ay0, ay1 = sorted((a[1], a[3]))
    bx0, bx1 = sorted((b[0], b[2]))
    by0, by1 = sorted((b[1], b[3]))
    if min(ax1, bx1) - max(ax0, bx0) <= 0:
        return False
    short = min(ay1 - ay0, by1 - by0)
    return short > 0 and min(ay1, by1) - max(ay0, by0) >= 0.5 * short


def rects_overlap(a: list[list[float]], b: list[list[float]]) -> bool:
    return any(_overlap(x, y) for x in a for y in b)


def _lines(rects: list[list[float]]) -> int:
    """How many printed lines a set of per-line boxes covers (boxes on one line count once)."""
    bands: list[tuple[float, float]] = []
    for r in rects:
        y0, y1 = sorted((r[1], r[3]))
        for i, (b0, b1) in enumerate(bands):
            short = min(y1 - y0, b1 - b0)
            if short > 0 and min(y1, b1) - max(y0, b0) >= 0.5 * short:
                bands[i] = (min(b0, y0), max(b1, y1))
                break
        else:
            bands.append((y0, y1))
    return len(bands)


def _group(pins: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Pins (oldest first, one page) → groups of overlapping pins. A pin joins every group it overlaps,
    merging them, unless the result would pass MAX_LINES; then it starts a group of its own."""
    groups: list[list[dict[str, Any]]] = []
    for p in pins:
        hit = [g for g in groups if any(rects_overlap(p["rects"], q["rects"]) for q in g)]
        if hit:
            merged = [q for g in hit for q in g] + [p]
            if _lines([r for q in merged for r in q["rects"]]) <= MAX_LINES:
                groups = [g for g in groups if all(g is not h for h in hit)]
                merged.sort(key=lambda q: (q["created_at"] or "", q["id"]))
                groups.append(merged)
                continue
        groups.append([p])
    groups.sort(key=lambda g: (g[0]["created_at"] or "", g[0]["id"]))
    return groups


def groups(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """The paper's question marks: pins on its current file, not orphaned, with at least one visible
    (not dropped) question, grouped per page by overlap. Each group lists every question on every pin."""
    from paperpath.services import library as lib

    f = lib.current_file(c, paper_id)
    if f is None:
        return []
    rows = c.execute(
        "SELECT id, page, rects_json, quote_exact, created_at FROM annotations "
        "WHERE paper_id = ? AND kind = 'question' AND anchor_sha = ? AND COALESCE(is_orphaned, 0) = 0 "
        "ORDER BY created_at, id",
        (paper_id, f["sha256"]),
    ).fetchall()
    if not rows:
        return []
    pins = {
        r[0]: {"id": r[0], "page": r[1], "rects": json.loads(r[2] or "[]"), "quote": r[3], "created_at": r[4]}
        for r in rows
    }
    pinned = [
        r[0]
        for r in c.execute(
            f"SELECT id FROM research_items WHERE annotation_id IN ({','.join('?' * len(pins))})", list(pins)
        )
    ]
    by_pin: dict[str, list[dict[str, Any]]] = {}
    for it in items_svc.items(c, item_ids=pinned) if pinned else []:
        if it["stage"] == "dropped":
            continue
        by_pin.setdefault(it["annotation_id"], []).append(
            {
                "id": it["id"],
                "annotation_id": it["annotation_id"],
                "kind": it["kind"],
                "text": it["text"],
                "stage": it["stage"],
                "created_at": it["created_at"],
            }
        )
    live = [p for pid, p in pins.items() if by_pin.get(pid)]
    pages: dict[int, list[dict[str, Any]]] = {}
    for p in live:
        pages.setdefault(int(p["page"]), []).append(p)
    out: list[dict[str, Any]] = []
    for page, ps in sorted(pages.items()):
        for g in _group(ps):
            qs = sorted((q for p in g for q in by_pin[p["id"]]), key=lambda q: (q["created_at"], q["id"]))
            out.append(
                {
                    "group_id": g[0]["id"],
                    "page0": page,
                    "rects": [r for p in g for r in p["rects"]],
                    "quote": g[0]["quote"],
                    "answered": all(q["stage"] == "answered" for q in qs),
                    "items": [{k: v for k, v in q.items() if k != "created_at"} for q in qs],
                }
            )
    return out


def drop_unused_pin(c: sqlite3.Connection, annotation_id: str | None) -> None:
    """Remove a question pin no item points at any more (a pin is never removed while one still does)."""
    if annotation_id is None:
        return
    c.execute(
        "DELETE FROM annotations WHERE id = ? AND kind = 'question' "
        "AND NOT EXISTS (SELECT 1 FROM research_items WHERE annotation_id = ?)",
        (annotation_id, annotation_id),
    )


# ---- placing old questions ----------------------------------------------------------------------------
def _squeezed(text: str) -> tuple[str, np.ndarray]:
    """clean(text) with runs of whitespace as one space, plus each char's index in `text`."""
    hay, pos = cleaned_with_map(text)
    keep = [i for i, ch in enumerate(hay) if not (ch.isspace() and (i == 0 or hay[i - 1].isspace()))]
    out = "".join(" " if hay[i].isspace() else hay[i] for i in keep)
    return out, pos[keep] if len(keep) else np.zeros(0, dtype=np.int64)


def _norm_quote(q: str) -> str:
    return re.sub(r"\s+", " ", clean(q)).strip()


def find_span(pages: dict[int, PageText], page0: int, quote: str) -> tuple[int, int, int] | None:
    """(page, start, end) of `quote` on `page0` or a page either side, or None when it isn't found once:
    a unique exact match on the page, then a unique one across the two neighbours, then a fuzzy match
    ≥ FUZZY_MIN on the page for quotes of FUZZY_MIN_CHARS or more."""
    q = _norm_quote(quote)
    if not q or page0 not in pages:
        return None

    def exact(pg: int) -> list[tuple[int, int, int]]:
        hay, pos = _squeezed(pages[pg].text)
        return [(pg, int(pos[m.start()]), int(pos[m.end() - 1]) + 1) for m in re.finditer(re.escape(q), hay)]

    own = exact(page0)
    if len(own) == 1:
        return own[0]
    if len(own) > 1:
        return None
    near = [h for pg in (page0 - 1, page0 + 1) if pg in pages for h in exact(pg)]
    if len(near) == 1:
        return near[0]
    if near or len(q) < FUZZY_MIN_CHARS:
        return None
    hay, pos = _squeezed(pages[page0].text)
    al = fuzz.partial_ratio_alignment(q, hay, score_cutoff=FUZZY_MIN)
    if al is None or al.dest_end <= al.dest_start:
        return None
    return page0, int(pos[al.dest_start]), int(pos[al.dest_end - 1]) + 1


def unplaced(c: sqlite3.Connection, paper_id: int, sha: str) -> list[tuple[str, str, str]]:
    """(item id, source_key, quote) of the paper's reader questions with no pin, not yet tried on `sha`."""
    return [
        (r[0], r[1], r[2])
        for r in c.execute(
            "SELECT id, source_key, source_quote FROM research_items WHERE source_paper_id = ? "
            "AND source_key LIKE 'rd:%' AND annotation_id IS NULL AND COALESCE(TRIM(source_quote), '') <> '' "
            "AND (pin_tried_sha IS NULL OR pin_tried_sha <> ?)",
            (paper_id, sha),
        )
    ]


def wanted_pages(todo: list[tuple[str, str, str]]) -> set[int]:
    """Each question's page and the pages either side."""
    out: set[int] = set()
    for _iid, key, _q in todo:
        p0 = page_of(key)
        if p0 is not None:
            out |= {p0 - 1, p0, p0 + 1}
    return out


def load_pages(path: Path, count: int, wanted: set[int]) -> dict[int, PageText]:
    """The page texts a placement needs (blocking: call it off the event loop)."""
    return {p: PAGES.get(path, p) for p in sorted(wanted) if 0 <= p < count}


def page_of(key: str) -> int | None:
    """'rd:4' → 3 (0-based)."""
    n = key[3:]
    return int(n) - 1 if n.isdigit() and int(n) > 0 else None


def place(
    c: sqlite3.Connection,
    *,
    paper_id: int,
    file: dict[str, Any],
    todo: list[tuple[str, str, str]],
    pages: dict[int, PageText],
    now: str,
) -> dict[str, int]:
    """Pin each old question whose quote is found once; mark the rest tried on this file version. A second
    caller can't double-pin: the link is set only where none is, and an unused new pin is removed."""
    placed = not_found = 0
    for iid, key, quote in todo:
        p0 = page_of(key)
        hit = find_span(pages, p0, quote) if p0 is not None else None
        if hit is None:
            c.execute(
                "UPDATE research_items SET pin_tried_sha = ? WHERE id = ? AND annotation_id IS NULL",
                (file["sha256"], iid),
            )
            not_found += 1
            continue
        pg, start, end = hit
        try:
            a = ann.create_from_span(
                c, paper_id=paper_id, file=file, kind="question", page=pg, start=start, end=end, now=now
            )
        except ann.AnnotationError:
            c.execute(
                "UPDATE research_items SET pin_tried_sha = ? WHERE id = ? AND annotation_id IS NULL",
                (file["sha256"], iid),
            )
            not_found += 1
            continue
        cur = c.execute(
            "UPDATE research_items SET annotation_id = ?, pin_tried_sha = ? WHERE id = ? AND annotation_id IS NULL",
            (a["id"], file["sha256"], iid),
        )
        if cur.rowcount == 0:  # another call placed it first
            c.execute("DELETE FROM annotations WHERE id = ?", (a["id"],))
            continue
        placed += 1
    return {"placed": placed, "not_found": not_found}
