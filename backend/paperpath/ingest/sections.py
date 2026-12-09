"""Sections from the PDF outline, else a heading heuristic (PLAN §4.3, docs/phases/M1.md W4).

Offsets are into the canonical full text (`Extracted.full_text`). The References section is always
found when present: by its heading, or by where the last run of numbered entries starts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from paperpath.ingest.pdf_text import Extracted, Line, OutlineItem

NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+\S")
UNNUMBERED = re.compile(
    r"^(abstract|introduction|related work|background|method(s|ology)?|approach|experiments?|results|"
    r"discussion|conclusions?|acknowledge?ments?|references|bibliography|appendix\b.*)$",
    re.I,
)
REFS = re.compile(r"^(references|bibliography|literature cited)$", re.I)


@dataclass
class Section:
    idx: int
    title: str
    level: int
    page_start: int
    page_end: int
    char_start: int
    char_end: int

    @property
    def is_references(self) -> bool:
        return bool(REFS.match(re.sub(r"^\d+(\.\d+)*\.?\s+", "", self.title).strip()))


def _body_size(ex: Extracted) -> float:
    sizes = [ln.size for p in ex.pages for ln in p.lines if ln.size > 0]
    if not sizes:
        return 10.0
    vals, counts = np.unique(np.round(sizes, 1), return_counts=True)
    return float(vals[int(np.argmax(counts))])


def _find_heading_line(ex: Extracted, item: OutlineItem) -> tuple[int, Line] | None:
    """The line on the outline's page whose text matches the outline title (closest to its y)."""
    if item.page is None or not 0 <= item.page < len(ex.pages):
        return None
    want = re.sub(r"\s+", " ", item.title).strip().lower()
    best: tuple[float, Line] | None = None
    for ln in ex.pages[item.page].lines:
        got = re.sub(r"\s+", " ", ln.text).strip().lower()
        if got == want or (len(want) > 6 and got.startswith(want[: max(6, len(want) - 3)])):
            dy = abs((ln.bbox[3]) - item.y) if item.y is not None else 0.0
            if best is None or dy < best[0]:
                best = (dy, ln)
    return (item.page, best[1]) if best else None


def _from_outline(ex: Extracted) -> list[tuple[str, int, int]]:
    """[(title, level, doc offset)] from the outline, skipping entries we can't place in the text."""
    offs = ex.page_offsets
    out = []
    for it in ex.outline:
        hit = _find_heading_line(ex, it)
        if hit is None:
            if it.page is not None and 0 <= it.page < len(ex.pages):
                out.append((it.title, it.level + 1, offs[it.page]))  # page start is the best we know
            continue
        page, ln = hit
        out.append((it.title, it.level + 1, offs[page] + ln.start))
    return out


def _from_heuristic(ex: Extracted) -> list[tuple[str, int, int]]:
    body = _body_size(ex)
    offs = ex.page_offsets
    out: list[tuple[str, int, int]] = []
    for p in ex.pages:
        for ln in p.lines:
            text = ln.text.strip()
            if not text or len(text) > 90 or (text.endswith((".", ",", ";")) and not NUMBERED.match(text)):
                continue
            bigger = ln.size >= body * 1.12
            styled = bigger or ln.bold
            m = NUMBERED.match(text)
            if m and styled and len(text.split()) <= 12 and not re.match(r"^\d+(\.\d+)*\s+\d", text):
                level = m.group(1).count(".") + 1
                out.append((text, level, offs[p.index] + ln.start))
            elif UNNUMBERED.match(text) and styled:
                out.append((text, 1, offs[p.index] + ln.start))
    return out


def detect(ex: Extracted) -> list[Section]:
    heads = _from_outline(ex) if ex.outline else []
    if len(heads) < 2:
        heads = sorted(_from_heuristic(ex), key=lambda h: h[2])
    else:
        # The outline's order is authoritative. Text order can disagree on rotated pages, where pdfium
        # reads lines in a different direction; keep offsets monotonic so ranges stay well-formed.
        mono: list[tuple[str, int, int]] = []
        for t, lv, off in heads:
            mono.append((t, lv, max(off, mono[-1][2] if mono else 0)))
        heads = mono
    # de-duplicate headings at the same offset
    uniq: list[tuple[str, int, int]] = []
    for h in heads:
        if not uniq or (h[2], h[0]) != (uniq[-1][2], uniq[-1][0]):
            uniq.append(h)
    text_len = len(ex.full_text)
    secs: list[Section] = []
    for i, (title, level, start) in enumerate(uniq):
        # a section ends where the next heading at the same or a higher level starts
        end = text_len
        for _t2, l2, s2 in uniq[i + 1 :]:
            if l2 <= level:
                end = s2
                break
        p0, _ = ex.locate(start)
        p1, _ = ex.locate(max(start, end - 1))
        secs.append(Section(i, title.strip(), level, p0, p1, start, end))
    if not any(s.is_references for s in secs):
        refs = _references_by_entries(ex)
        if refs is not None:
            p0, _ = ex.locate(refs)
            secs.append(Section(len(secs), "References", 1, p0, len(ex.pages) - 1, refs, text_len))
            # the previous top-level section now ends where References starts
            for s in secs[:-1]:
                if s.char_end > refs:
                    s.char_end = refs
    return secs


_ENTRY = re.compile(r"^\s*\[(\d{1,3})\]\s+\S")


def _references_by_entries(ex: Extracted) -> int | None:
    """Offset of the first line of the last contiguous run of `[n]` entries starting at [1]."""
    offs = ex.page_offsets
    starts: list[tuple[int, int]] = []  # (number, offset)
    for p in ex.pages:
        for ln in p.lines:
            m = _ENTRY.match(ln.text)
            if m:
                starts.append((int(m.group(1)), offs[p.index] + ln.start))
    for i in range(len(starts) - 1, -1, -1):
        if starts[i][0] == 1 and len(starts) - i >= 3:
            return starts[i][1]
    return None
