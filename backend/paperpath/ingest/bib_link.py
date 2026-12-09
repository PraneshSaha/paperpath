"""Bibliography entries and clickable citation markers (PLAN §4.3, docs/phases/M1.md W4).

Three sources of "this marker points at that entry", strongest first:
  (a) internal PDF link annotations whose destination lands in the References section;
  (b) numeric markers in the body text: [12], [3, 7], [4–6];
  (c) author-year markers, "(Girshick et al., 2014)", matched by surname + year (best effort).
Entries are then matched to known papers by fuzzy title (`resolve_titles`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from paperpath.ingest.pdf_text import Extracted, Line
from paperpath.ingest.records import title_norm
from paperpath.ingest.sections import Section

_NUM_ENTRY = re.compile(r"^\s*\[(\d{1,3})\]\s*")
_AUTHOR_START = re.compile(r"^([A-Z]\.\s?)+(-[A-Z]\.\s?)?[A-Z][\w'’-]+|^[A-Z][\w'’-]+,\s([A-Z]\.\s?)+")
_NUM_MARKER = re.compile(r"\[(\d{1,3}(?:\s*[,–-]\s*\d{1,3})*)\]")
_AY_MARKER = re.compile(
    r"\(?([A-Z][A-Za-z'’-]+)(?:\s+et al\.|\s+(?:and|&)\s+[A-Z][A-Za-z'’-]+)?,?\s+((?:19|20)\d{2})[a-z]?\)?"
)


@dataclass
class Entry:
    idx: int
    marker: str | None  # "12" for numbered styles, None for author-year
    raw: str
    page: int
    rects: list[list[float]]
    char_start: int
    title_guess: str = ""
    year: int | None = None
    surnames: list[str] = field(default_factory=list)


@dataclass
class Hit:
    page: int
    rect: list[float]
    entries: list[int]  # Entry.idx values
    source: str  # link | numeric | authoryear


def parse_entries(ex: Extracted, refs: Section) -> list[Entry]:
    offs = ex.page_offsets
    lines = [
        (p.index, ln)
        for p in ex.pages[refs.page_start : refs.page_end + 1]
        for ln in p.lines
        if refs.char_start <= offs[p.index] + ln.start < refs.char_end
    ]
    if lines and re.match(r"^\s*(\d+(\.\d+)*\.?\s+)?(references|bibliography)\s*$", lines[0][1].text, re.I):
        lines = lines[1:]
    numbered = sum(1 for _, ln in lines if _NUM_ENTRY.match(ln.text)) >= 2
    groups: list[list[tuple[int, Line]]] = []
    for page, ln in lines:
        text = ln.text.strip()
        if not text:
            continue
        starts = (
            bool(_NUM_ENTRY.match(text))
            if numbered
            else (not groups or (_AUTHOR_START.match(text) and _ends_entry(groups[-1])))
        )
        if starts or not groups:
            groups.append([])
        groups[-1].append((page, ln))
    out: list[Entry] = []
    for i, g in enumerate(groups):
        raw = _join([ln.text for _, ln in g])
        m = _NUM_ENTRY.match(raw)
        marker = m.group(1) if (numbered and m) else None
        body = raw[m.end() :] if m else raw
        first_page, first_ln = g[0]
        rects = [list(ln.bbox) for _, ln in g]
        e = Entry(i, marker, raw, first_page, rects, offs[first_page] + first_ln.start)
        e.title_guess = guess_title(body)
        years = re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", body)
        e.year = int(years[-1]) if years else None
        e.surnames = _surnames(body)
        out.append(e)
    return out


def _ends_entry(group: list[tuple[int, Line]]) -> bool:
    last = group[-1][1].text.strip()
    return last.endswith((".", ")")) or bool(re.search(r"\b(19|20)\d{2}[a-z]?\.?$", last))


def _join(parts: list[str]) -> str:
    s = ""
    for p in parts:
        p = p.strip()
        joined = s[:-1] + p if s.endswith("-") and p[:1].islower() else None
        s = joined if joined is not None else (f"{s} {p}" if s else p)
    return s


_AUTHORS_END = re.compile(r"(?<=[a-z\u00e0-\u024f'’]{2})\.\s+|(?<=\bal)\.\s+|(?<=\))\.\s+")


def split_authors(body: str) -> tuple[str, str]:
    """'R. Girshick, J. Donahue. Rich feature… CVPR, 2014.' → ('R. Girshick, J. Donahue', 'Rich feature… CVPR, 2014.')."""
    b = re.sub(r"\s+", " ", body).strip()
    m = _AUTHORS_END.search(b)
    return (b[: m.start()], b[m.end() :]) if m else (b, "")


def _surnames(body: str) -> list[str]:
    authors, _ = split_authors(body)
    names = re.findall(
        r"(?:[A-Z]\.\s?(?:-[A-Z]\.\s?)?)+([A-Z][\w'’-]+)|([A-Z][\w'’-]+),\s(?:[A-Z]\.)", authors
    )
    return [a or b for a, b in names][:8]


def guess_title(body: str) -> str:
    """'R. Girshick, J. Donahue. Rich feature hierarchies for X. CVPR, 2014.' → 'Rich feature hierarchies for X'."""
    b = re.sub(r"\s+", " ", body).strip()
    quoted = re.search(r"[“\"]([^”\"]{10,})[”\"]", b)
    if quoted:
        return quoted.group(1).strip().rstrip(",.")
    _authors, rest = split_authors(b)
    if not rest:
        return b[:200]
    # some styles put the year after the authors: "Girshick, R. (2014). Title."
    rest = re.sub(r"^\(?(19|20)\d{2}[a-z]?\)?\.?\s*", "", rest)
    return re.split(r"\.\s+", rest, maxsplit=1)[0].strip().rstrip(",.")


def _expand(spec: str) -> list[int]:
    nums: list[int] = []
    for part in re.split(r"\s*,\s*", spec):
        rng = re.split(r"\s*[–-]\s*", part)
        if len(rng) == 2 and rng[0].isdigit() and rng[1].isdigit():
            a, b = int(rng[0]), int(rng[1])
            if 0 < b - a < 50:
                nums.extend(range(a, b + 1))
                continue
        if part.isdigit():
            nums.append(int(part))
    return nums


def find_hits(ex: Extracted, refs: Section | None, entries: list[Entry]) -> list[Hit]:
    hits: list[Hit] = []
    by_marker = {e.marker: e.idx for e in entries if e.marker}
    covered: dict[int, list[list[float]]] = {}
    # (a) link annotations into the references section
    if refs is not None:
        for lk in ex.links:
            if lk.dest_page is None or not refs.page_start <= lk.dest_page <= refs.page_end:
                continue
            if lk.page >= refs.page_start and refs.char_start <= ex.page_offsets[lk.page]:
                continue  # links inside the bibliography itself
            e = _entry_at(entries, lk.dest_page, lk.dest_y)
            if e is not None:
                hits.append(Hit(lk.page, list(lk.rect), [e.idx], "link"))
                covered.setdefault(lk.page, []).append(list(lk.rect))
    body_end = refs.char_start if refs is not None else len(ex.full_text)
    offs = ex.page_offsets
    for p in ex.pages:
        if offs[p.index] >= body_end:
            break
        limit = body_end - offs[p.index]
        # (b) numeric
        if by_marker:
            for m in _NUM_MARKER.finditer(p.text[:limit]):
                ids = [by_marker[str(n)] for n in _expand(m.group(1)) if str(n) in by_marker]
                if not ids:
                    continue
                for r in p.span_box(m.start(), m.end()):
                    if not _overlaps_any(r, covered.get(p.index, [])):
                        hits.append(Hit(p.index, r, ids, "numeric"))
        # (c) author-year
        elif entries:
            for m in _AY_MARKER.finditer(p.text[:limit]):
                name, year = m.group(1), int(m.group(2))
                ids = [e.idx for e in entries if e.year == year and name in e.surnames]
                if len(ids) > 1:  # several papers that year: the first author decides
                    ids = [i for i in ids if entries[i].surnames[:1] == [name]]
                if len(ids) == 1:
                    for r in p.span_box(m.start(), m.end()):
                        hits.append(Hit(p.index, r, ids, "authoryear"))
    return hits


def _entry_at(entries: list[Entry], page: int, y: float | None) -> Entry | None:
    on_page = [e for e in entries if e.rects and e.page == page]
    if not on_page:
        # an entry that started on the previous page and continues
        return None
    if y is None:
        return on_page[0]
    # the entry whose first line top is closest to the destination y (destinations point at its top)
    return min(on_page, key=lambda e: abs(e.rects[0][3] - y))


def _overlaps_any(r: list[float], others: list[list[float]]) -> bool:
    return any(not (r[2] < o[0] or o[2] < r[0] or r[3] < o[1] or o[3] < r[1]) for o in others)


def resolve_titles(
    entries: list[Entry], known: list[tuple[int, str, int | None]]
) -> dict[int, tuple[int, float]]:
    """Match entries to known papers [(paper_id, title, year)] → {entry idx: (paper_id, confidence)}."""
    pool = [(pid, title_norm(t), y) for pid, t, y in known if t]
    out: dict[int, tuple[int, float]] = {}
    for e in entries:
        q = title_norm(e.title_guess)
        if len(q) < 8:
            continue
        best: tuple[float, int] | None = None
        for pid, t, y in pool:
            score = fuzz.token_set_ratio(q, t) / 100
            if y is not None and e.year is not None and abs(y - e.year) > 1:
                score -= 0.15
            if best is None or score > best[0]:
                best = (score, pid)
        if best and best[0] >= 0.88:
            out[e.idx] = (best[1], round(best[0], 3))
    return out
