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

SURVEY_TITLE = re.compile(r"\b(survey|review|overview|tutorial|primer)\b", re.I)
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


def is_survey(rec: Any) -> bool:
    return getattr(rec, "work_type", None) == "review" or bool(SURVEY_TITLE.search(rec.title or ""))


def signals(c: Any) -> list[str]:
    """What hints a survey teaches the field rather than listing it, for the check and the build log."""
    rec, out = c.rec, []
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
