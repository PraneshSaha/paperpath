"""Surveys: left out of a path by default, with one exception.

Most surveys list papers, and they score well for structural reasons: they are heavily cited, their
abstracts mention every subtopic, and the expand step looks for them. So selection skips them, and
ordering never puts one on the spine. The exception is an in-depth survey that teaches the field
(tutorial-like, long, often book-length, recommended on reading lists). Those can join a path as an
optional companion overview after a short model check: at most one, or two at Deep depth.

Surveys left out stay in the candidate pool, where the open-problems step still reads them.
"""

from __future__ import annotations

import re
from typing import Any

SURVEY_TITLE = re.compile(
    r"\b(survey|review|overview|tutorial|primer)\b|[-–—:]\s*(?:the )?state[- ]of[- ]the[- ]art\b|"
    r"\bthe state of the art$",
    re.I,
)
# what a survey's abstract says about itself, in its opening sentences
SURVEY_ABSTRACT = re.compile(
    r"\b(?:this|the present|our) (?:paper|article|work|chapter|review|survey) (?:reviews|surveys|summari[sz]es|"
    r"provides an? (?:comprehensive |systematic |brief |concise )?(?:review|survey|overview)|"
    r"presents an? (?:comprehensive |systematic |brief |concise )?(?:review|survey|overview))|"
    r"\bin this (?:survey|review)\b|\bwe survey (?:the|recent|existing|state|current)\b|"
    r"\bwe review (?:the )?(?:recent |latest )?(?:advances|progress|developments|literature|state of the art)\b|"
    r"\b(?:comprehensive|systematic) (?:review|survey|overview) of\b",
    re.I,
)
TEACHES = re.compile(
    r"\b(tutorial|primer|from first principles|unified (?:perspective|view|framework)|self-contained|"
    r"pedagogical|textbook|lecture notes|introduction to|derive|derivations?)\b",
    re.I,
)
CATALOGUE = re.compile(
    r"\b(we (?:categori[sz]e|classify|review|summari[sz]e)|taxonomy|more than \d+|over \d+ (?:papers|methods|works))",
    re.I,
)
CANDIDATES = 4  # surveys sent to the in-depth check
CAP = {"overview": 1, "standard": 1, "deep": 2}


THESIS_TITLE = re.compile(r"\b(?:ph\.?\s?d\.?|master'?s|doctoral)?\s*(?:thesis|dissertation)\b", re.I)


def is_thesis(rec: Any) -> bool:
    """Theses rarely belong on a reading path: the paper version is the one people cite and read."""
    return getattr(rec, "work_type", None) in ("dissertation", "thesis") or bool(
        THESIS_TITLE.search(rec.title or "")
    )


def left_out(rec: Any) -> bool:
    """Never picked automatically (still in the pool, and addable by hand)."""
    return is_survey(rec) or is_thesis(rec)


def is_survey(rec: Any) -> bool:
    """From the source's type, the title, or how the abstract's opening describes the paper."""
    if getattr(rec, "work_type", None) == "review" or SURVEY_TITLE.search(rec.title or ""):
        return True
    return bool(SURVEY_ABSTRACT.search((rec.abstract or "")[:400]))


def signals(c: Any) -> list[str]:
    """What hints a survey teaches the field rather than listing it, for the check and the build log."""
    from paperpath.pathbuilder.recent import cites_per_year

    rec, out = c.rec, []
    if rec.citation_count is not None:
        out.append(f"{rec.citation_count} citations ({cites_per_year(c):.0f}/yr)")
    if rec.pages:
        out.append(f"{rec.pages} pages")
    text = f"{rec.title} {rec.abstract or ''}"
    if m := TEACHES.search(text):
        out.append(f'says "{m.group(0).lower()}"')
    if m := CATALOGUE.search(text):
        out.append(f'catalogue wording: "{m.group(0).lower()}"')
    if "web" in c.origin:
        out.append("recommended on the web")
    return out
