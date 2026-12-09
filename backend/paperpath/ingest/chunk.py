"""Section-aware chunks of about 400 tokens with 15 % overlap (PLAN §4.3).

Tokens are approximated by words × 1.33 (close enough for English prose and bge-small's 512-token
limit). Chunks never cross a section boundary, and the References section isn't chunked: answers
come from the paper's body, while references are reached through bib entries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from paperpath.ingest.pdf_text import Extracted, clean
from paperpath.ingest.sections import Section

TARGET_WORDS = 300  # ≈ 400 tokens
OVERLAP_WORDS = 45  # 15 %
MIN_WORDS = 25  # a tail shorter than this joins the previous chunk
_WORD = re.compile(r"\S+")


@dataclass
class Chunk:
    section_idx: int | None
    page: int
    text: str  # cleaned text (FTS + embeddings)
    char_start: int  # canonical full-text offsets
    char_end: int


def make_chunks(ex: Extracted, sections: list[Section]) -> list[Chunk]:
    full = ex.full_text
    spans: list[tuple[int | None, int, int]] = []
    body = [s for s in sections if not s.is_references]
    if body:
        # top-level spans only, so nested sections don't produce duplicate chunks
        leaves = _leaf_spans(body)
        first = min(s for _i, s, _e in leaves)
        if first > 0:
            spans.append((None, 0, first))  # title, authors, anything before the first heading
        spans.extend(leaves)
    else:
        refs = next((s for s in sections if s.is_references), None)
        spans.append((None, 0, refs.char_start if refs else len(full)))
    out: list[Chunk] = []
    for sec_idx, a, b in spans:
        words = [(m.start() + a, m.end() + a) for m in _WORD.finditer(full[a:b])]
        if not words:
            continue
        i = 0
        while i < len(words):
            j = min(len(words), i + TARGET_WORDS)
            if len(words) - j < MIN_WORDS:
                j = len(words)
            cs, ce = words[i][0], words[j - 1][1]
            page, _ = ex.locate(cs)
            out.append(Chunk(sec_idx, page, clean(full[cs:ce]), cs, ce))
            if j == len(words):
                break
            i = j - OVERLAP_WORDS
    return out


def _leaf_spans(secs: list[Section]) -> list[tuple[int, int, int]]:
    """Non-overlapping (section idx, start, end): each section owns text up to its first child."""
    secs = sorted(secs, key=lambda s: s.char_start)
    out = []
    for k, s in enumerate(secs):
        end = secs[k + 1].char_start if k + 1 < len(secs) else s.char_end
        end = min(end, s.char_end) if s.char_end > s.char_start else end
        if end > s.char_start:
            out.append((s.idx, s.char_start, end))
    return out
