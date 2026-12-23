"""Highlights, notes and area crops (PLAN §6.2, docs/phases/M1.md W5).

* Stored per PAPER (not per file), with W3C-style selectors: TextQuote (exact + 32-char prefix and
  suffix) and TextPosition (`text_offset` into the canonical text), plus the rects and the sha of
  the file they were made on (`anchor_sha`).
* The browser sends selection rects in unrotated PDF user space. The backend turns them into text
  with the canonical char boxes, so pdf.js's own text extraction never matters.
* When the paper's current file differs from `anchor_sha` (a new arXiv version, an edited watched
  file), `reanchor` re-places each annotation by its quote: an exact match first, fuzzy second.
  Whatever can't be placed is flagged `is_orphaned` and shown as such. Nothing is ever deleted.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from paperpath.ingest.pdf_text import PAGES, Extracted, PageText, chars_in_rects, clean, cleaned_with_map

KINDS = ("highlight", "note", "area", "thread", "question")
# pins anchor something else to a passage: an Ask thread (M2), reader questions (M13). They aren't the
# learner's highlights, so exports, counts, review cards and the agents' reader all skip them.
PINS = ("thread", "question")
CTX = 32
FUZZY_MIN = 86


class AnnotationError(ValueError):
    pass


def is_pin(kind: str | None) -> bool:
    return kind in PINS


NOT_PIN_SQL = "kind NOT IN ('thread', 'question')"  # the same rule, for direct SQL


@dataclass
class Resolved:
    start: int  # page-local char index
    end: int
    quote: str
    prefix: str
    suffix: str
    rects: list[list[float]]


def resolve_selection(p: PageText, rects: list[list[float]]) -> Resolved | None:
    idx = chars_in_rects(p, rects)
    if not len(idx):
        return None
    start, end = int(idx.min()), int(idx.max()) + 1
    quote = clean(p.text[start:end])
    if not quote:
        return None
    prefix = clean(p.text[max(0, start - 3 * CTX) : start])[-CTX:]
    suffix = clean(p.text[end : end + 3 * CTX])[:CTX]
    return Resolved(start, end, quote, prefix, suffix, p.span_box(start, end) or rects)


def _row(r: sqlite3.Row | tuple[Any, ...], cols: list[str]) -> dict[str, Any]:
    d = dict(zip(cols, r, strict=True))
    return {
        "id": d["id"],
        "paper_id": d["paper_id"],
        "kind": d["kind"],
        "tag": d["tag"],
        "color": d["color"],
        "page": d["page"],
        "rects": json.loads(d["rects_json"] or "[]"),
        "quote": d["quote_exact"],
        "note_md": d["note_md"],
        "has_image": bool(d["image_path"]),
        "is_orphaned": bool(d["is_orphaned"]),
        "anchor_sha": d["anchor_sha"],
        "created_at": d["created_at"],
        "updated_at": d["updated_at"],
    }


def list_for_paper(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """Highlights, notes, crops and thread pins. Question pins (M13) come only from /question-pins."""
    cur = c.execute(
        "SELECT * FROM annotations WHERE paper_id = ? AND kind <> 'question' "
        "ORDER BY is_orphaned, page, text_offset, created_at",
        (paper_id,),
    )
    cols = [d[0] for d in cur.description]
    return [_row(r, cols) for r in cur.fetchall()]


def get(c: sqlite3.Connection, aid: str) -> dict[str, Any] | None:
    cur = c.execute("SELECT * FROM annotations WHERE id = ?", (aid,))
    r = cur.fetchone()
    return _row(r, [d[0] for d in cur.description]) if r else None


def create(
    c: sqlite3.Connection,
    *,
    paper_id: int,
    file: dict[str, Any],
    kind: str,
    page: int,
    rects: list[list[float]],
    tag: str | None,
    color: str | None,
    note_md: str | None,
    now: str,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise AnnotationError(f"unknown kind {kind!r}")
    if not rects or any(len(r) != 4 for r in rects):
        raise AnnotationError("rects must be [[x0, y0, x1, y1], …] in PDF user space")
    if page < 0 or (file.get("page_count") is not None and page >= file["page_count"]):
        raise AnnotationError("page out of range")
    quote = prefix = suffix = None
    offset = None
    if kind != "area":
        p = PAGES.get(Path(file["path"]), page)
        res = resolve_selection(p, rects)
        if res is None and kind != "thread":  # a thread may be pinned to a figure (no text under it)
            raise AnnotationError("no text under that selection (use the area tool for figures)")
        if res is not None:
            offs = json.loads(file["page_offsets_json"] or "[]")
            offset = (offs[page] if page < len(offs) else 0) + res.start
            quote, prefix, suffix, rects = res.quote, res.prefix, res.suffix, res.rects
    aid = f"an-{uuid.uuid4().hex[:12]}"
    c.execute(
        "INSERT INTO annotations(id, paper_id, anchor_sha, kind, color, tag, page, rects_json, quote_exact, "
        "quote_prefix, quote_suffix, text_offset, note_md, is_orphaned, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
        (
            aid,
            paper_id,
            file["sha256"],
            kind,
            color,
            tag,
            page,
            json.dumps(rects),
            quote,
            prefix,
            suffix,
            offset,
            note_md,
            now,
            now,
        ),
    )
    out = get(c, aid)
    assert out is not None
    return out


def create_from_span(
    c: sqlite3.Connection,
    *,
    paper_id: int,
    file: dict[str, Any],
    kind: str,
    page: int,
    start: int,
    end: int,
    now: str,
) -> dict[str, Any]:
    """An annotation over page-local chars [start, end) of `page` (placing an old reader question, M13)."""
    p = PAGES.get(Path(file["path"]), page)
    rects = p.span_box(start, end)
    if not rects:
        raise AnnotationError("no text at that place")
    return create(
        c, paper_id=paper_id, file=file, kind=kind, page=page, rects=rects, tag=None, color=None,
        note_md=None, now=now,
    )  # fmt: skip


def update(c: sqlite3.Connection, aid: str, fields: dict[str, Any], now: str) -> dict[str, Any] | None:
    allowed = {k: v for k, v in fields.items() if k in ("tag", "color", "note_md")}
    if allowed:
        sets = ", ".join(f"{k} = ?" for k in allowed)
        c.execute(
            f"UPDATE annotations SET {sets}, updated_at = ? WHERE id = ?", (*allowed.values(), now, aid)
        )
    return get(c, aid)


# ---- re-anchoring ------------------------------------------------------------------------------------
def _place(
    quote: str, prefix: str, suffix: str, old_offset: int | None, hay: str
) -> tuple[int, int, float] | None:
    """Best (start, end, score) of `quote` in cleaned text `hay`."""
    hits = [m.start() for m in re.finditer(re.escape(quote), hay)]
    if hits:

        def ctx_score(s: int) -> float:
            pre = hay[max(0, s - len(prefix)) : s]
            suf = hay[s + len(quote) : s + len(quote) + len(suffix)]
            return fuzz.ratio(pre, prefix) + fuzz.ratio(suf, suffix)

        best = max(hits, key=lambda s: (ctx_score(s), -abs(s - (old_offset or 0))))
        return best, best + len(quote), 100.0
    if len(quote) < 12:
        return None
    al = fuzz.partial_ratio_alignment(quote, hay, score_cutoff=FUZZY_MIN)
    if al is None:
        return None
    return al.dest_start, al.dest_end, float(al.score)


def reanchor(
    c: sqlite3.Connection, paper_id: int, file: dict[str, Any], ex: Extracted, now: str
) -> dict[str, int]:
    """Re-place annotations made on another copy of this paper onto `file`. Returns counts."""
    rows = c.execute(
        "SELECT id, kind, page, quote_exact, quote_prefix, quote_suffix, text_offset, rects_json FROM annotations "
        "WHERE paper_id = ? AND (anchor_sha IS NULL OR anchor_sha <> ?)",
        (paper_id, file["sha256"]),
    ).fetchall()
    if not rows:
        return {"moved": 0, "orphaned": 0}
    full = ex.full_text
    hay, pos = cleaned_with_map(full)
    moved = orphaned = 0
    for aid, kind, page, quote, prefix, suffix, offset, rects_json in rows:
        if kind == "area" or not quote:
            # a crop has no text to follow; keep it where it was if that page still exists
            ok = page is not None and page < len(ex.pages)
            c.execute(
                "UPDATE annotations SET anchor_sha = ?, is_orphaned = ?, updated_at = ? WHERE id = ?",
                (file["sha256"] if ok else None, 0 if ok else 1, now, aid),
            )
            moved += ok
            orphaned += not ok
            continue
        hit = _place(
            clean(quote), prefix or "", suffix or "", offset, hay
        )  # quotes saved before the \x02 fix still match
        if hit is None:
            c.execute("UPDATE annotations SET is_orphaned = 1, updated_at = ? WHERE id = ?", (now, aid))
            orphaned += 1
            continue
        s, e, _score = hit
        cs, ce = int(pos[s]), int(pos[max(s, e - 1)]) + 1
        pg, local = ex.locate(cs)
        p = ex.pages[pg]
        local_end = min(len(p.text), local + (ce - cs))
        rects = p.span_box(local, local_end) or json.loads(rects_json or "[]")
        c.execute(
            "UPDATE annotations SET anchor_sha = ?, page = ?, rects_json = ?, text_offset = ?, quote_exact = ?, "
            "is_orphaned = 0, updated_at = ? WHERE id = ?",
            (file["sha256"], pg, json.dumps(rects), cs, clean(full[cs:ce]), now, aid),
        )
        moved += 1
    return {"moved": moved, "orphaned": orphaned}
