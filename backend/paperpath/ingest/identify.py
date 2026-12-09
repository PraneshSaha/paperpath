"""Which paper is this PDF? (PLAN §4.2, docs/phases/M1.md W3)

Order: arXiv id (filename, then first-page text) → DOI (first two pages) → title from the largest
text on page 1, searched on S2 (`/paper/search/match`, only with an API key) or OpenAlex.

An id found in the text is only trusted if the paper it names has a title that appears on page 1:
papers cite other arXiv ids and DOIs, and the first one on the page isn't always the paper's own.

Score → status: ≥ 0.92 confirmed · 0.60–0.92 needs_confirm (with candidates) · below: unidentified.
Network failures never fail an import: the file is kept `unidentified` and can be identified later.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from paperpath.ingest.http import unreachable_message
from paperpath.ingest.pdf_text import Extracted, clean
from paperpath.ingest.records import PaperRecord, norm_doi, title_norm

log = logging.getLogger(__name__)

CONFIRM = 0.92
ASK = 0.60

_NEW_ID = re.compile(r"(?<![\d.])(\d{2}(?:0[1-9]|1[0-2])\.\d{4,5})(v\d+)?(?![\d])")
_OLD_ID = re.compile(
    r"\b((?:astro-ph|cond-mat|gr-qc|hep-ex|hep-lat|hep-ph|hep-th|math-ph|nlin|nucl-ex|"
    r"nucl-th|physics|quant-ph|math|cs|q-bio|q-fin|stat)(?:\.[A-Z]{2})?/\d{7})(v\d+)?"
)
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>,;]+)", re.I)
_NOISE = re.compile(r"arxiv|preprint|proceedings|conference|journal|vol\.|issn|copyright|©|http", re.I)


@dataclass
class Candidate:
    record: PaperRecord
    score: float
    via: str  # arxiv-id | doi | s2-match | openalex-search

    def as_json(self) -> dict[str, Any]:
        r = self.record
        return {
            "title": r.title,
            "year": r.year,
            "authors": r.authors[:4],
            "ids": {k: v for k, v in r.ids().items() if v},
            "score": round(self.score, 3),
            "via": self.via,
        }


@dataclass
class Identity:
    status: str  # confirmed | needs_confirm | unidentified
    title_guess: str
    best: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)
    note: str | None = None
    arxiv_version: int | None = None


def find_arxiv_id(filename: str, text: str) -> tuple[str, int | None] | None:
    for src in (Path(filename).stem.replace("_", "/"), text[:4000]):
        for rx in (_NEW_ID, _OLD_ID):
            m = rx.search(src)
            if m:
                ver = int(m.group(2)[1:]) if m.group(2) else None
                return m.group(1), ver
    return None


def find_doi(text: str) -> str | None:
    m = _DOI.search(text[:8000])
    return norm_doi(m.group(1).rstrip(".)]")) if m else None


def guess_title(ex: Extracted) -> str:
    """The run of consecutive largest-font lines in the top 60 % of page 1, skipping header noise."""
    if not ex.pages:
        return ""
    p = ex.pages[0]
    lines = [ln for ln in p.lines if ln.bbox[1] > p.height * 0.4 and len(ln.text.strip()) > 2]
    lines = [ln for ln in lines if not _NOISE.search(ln.text)]
    if not lines:
        return ""
    biggest = max(ln.size for ln in lines)
    picked: list[str] = []
    started = False
    for ln in lines:
        if abs(ln.size - biggest) < 0.6:
            picked.append(ln.text.strip())
            started = True
        elif started:
            break
    return clean(" ".join(picked))[:300]


def title_score(rec: PaperRecord, ex: Extracted, guess: str) -> float:
    """How sure are we that `rec` is the paper in `ex`? Title similarity, nudged by author and year."""
    head = title_norm(clean(ex.pages[0].text if ex.pages else ""))
    t = title_norm(rec.title)
    if not t:
        return 0.0
    vs_guess = fuzz.ratio(t, title_norm(guess)) / 100 if guess else 0.0
    vs_page = fuzz.partial_ratio(t, head[:1500]) / 100 if len(t) >= 12 else 0.0
    score = max(vs_guess, vs_page * 0.97)
    if rec.authors:
        surname = rec.authors[0].split()[-1].lower() if rec.authors[0].split() else ""
        if surname and len(surname) > 2 and surname in head[:2000]:
            score = min(1.0, score + 0.04)
    return score


async def identify(ex: Extracted, filename: str, *, arxiv: Any, openalex: Any, s2: Any | None) -> Identity:
    """`s2` is None when there's no S2 key: keyless S2 is mostly 429s (M0 F3), so OpenAlex goes first."""
    text = "\n".join(p.text for p in ex.pages[:2])
    guess = guess_title(ex)
    found: list[Candidate] = []
    note = None
    version = None
    try:
        hit = find_arxiv_id(filename, text)
        if hit:
            aid, version = hit
            rec = await arxiv.by_id(aid)
            if rec is not None:
                found.append(Candidate(rec, title_score(rec, ex, guess), "arxiv-id"))
        doi = find_doi(text)
        if doi and not any(c.score >= CONFIRM for c in found):
            rec = await openalex.by_doi(doi)
            if rec is not None:
                found.append(Candidate(rec, title_score(rec, ex, guess), "doi"))
        if guess and not any(c.score >= CONFIRM for c in found):
            if s2 is not None:
                rec = await s2.match(guess)
                if rec is not None:
                    found.append(Candidate(rec, title_score(rec, ex, guess), "s2-match"))
            if not any(c.score >= CONFIRM for c in found):
                for rec in await openalex.search_title(guess, limit=5):
                    found.append(Candidate(rec, title_score(rec, ex, guess), "openalex-search"))
    except Exception as e:
        log.info("identification lookup failed: %s", e)
        note = f"{unreachable_message('The paper databases', e)} You can use Identify later."
    found.sort(key=lambda c: c.score, reverse=True)
    uniq: list[Candidate] = []
    for c in found:
        if not any(title_norm(c.record.title) == title_norm(u.record.title) for u in uniq):
            uniq.append(c)
    best = uniq[0] if uniq else None
    if best and best.score >= CONFIRM:
        status = "confirmed"
    elif best and best.score >= ASK:
        status = "needs_confirm"
    else:
        status = "unidentified"
    return Identity(status, guess, best, uniq[:5], note, version)
