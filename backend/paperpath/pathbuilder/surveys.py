"""Surveys: left out of a path by default, with one exception.

Who decides what is a survey: rules only for the clear cases (the source says it's a review, or the title
plainly calls it one: "A survey of …", "…: a review"). Anything less clear (a title word like "overview",
an abstract that "reviews" something) only flags the paper, and the survey check reads it and says whether
it's a primary paper, a survey that lists papers, or an in-depth one. Wording is a poor judge: "we review
the shortcomings of region proposals and propose …" is a primary paper.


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

# the title plainly says what it is: at the start, after a colon or dash, or "survey of/on"
CLEAR_TITLE = re.compile(
    r"^(?:an? |the )?(?:(?:comprehensive|systematic|brief|short|gentle|critical) )?"
    r"(?:survey|review|tutorial|primer)\b|"
    r"[:–—-]\s*(?:an? |the )?(?:(?:comprehensive|systematic|brief|short|gentle|critical) )?"
    r"(?:survey|review|tutorial|primer)\b|\b(?:survey|review) (?:of|on)\b",
    re.I,
)
# looser: any of these words in a title only flags the paper for the check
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
CANDIDATES = 4  # clear surveys sent to the check (for in-depth companions)
UNCLEAR = 8  # flagged papers the check decides about
CAP = {"overview": 1, "standard": 1, "deep": 2}


THESIS_TITLE = re.compile(r"\b(?:ph\.?\s?d\.?|master'?s|doctoral)?\s*(?:thesis|dissertation)\b", re.I)


def is_thesis(rec: Any) -> bool:
    """Theses rarely belong on a reading path: the paper version is the one people cite and read."""
    return getattr(rec, "work_type", None) in ("dissertation", "thesis") or bool(
        THESIS_TITLE.search(rec.title or "")
    )


def is_survey(rec: Any) -> bool:
    """A survey by the rules alone: the source's type, or a title that plainly says so."""
    return getattr(rec, "work_type", None) == "review" or bool(CLEAR_TITLE.search(rec.title or ""))


def flagged(rec: Any) -> str | None:
    """Why a paper that isn't clearly a survey might be one (for the check to decide), or None."""
    if is_survey(rec):
        return None
    if m := SURVEY_TITLE.search(rec.title or ""):
        return f'title says "{m.group(0).strip(" :-–—").lower()}"'
    if m := SURVEY_ABSTRACT.search((rec.abstract or "")[:400]):
        return f'abstract opens "{m.group(0).lower()}"'
    return None


def why_survey(rec: Any) -> str:
    if getattr(rec, "work_type", None) == "review":
        return "the source lists it as a review"
    return "the title says it's a survey"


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
