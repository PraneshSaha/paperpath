"""Quality signals for picking papers: top venues, citation rate, and the recent-paper bar.

A recent paper (the last 18 months) has had little time to gather citations, so relevance alone let weak
ones into the frontier slot. Now a recent paper qualifies only with evidence someone vouched for it:
accepted at a top venue, cited quickly for its age, or recommended by the web step. If none qualifies,
the slot stays empty rather than holding a weak paper.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from paperpath.pathbuilder.score import months_since

# Top venues by field, matched against OpenAlex/S2 venue names (full names and common abbreviations).
TOP_VENUES: dict[str, str] = {
    "NeurIPS": r"neural information processing systems|\bneurips\b|\bnips\b",
    "ICML": r"international conference on machine learning|\bicml\b",
    "ICLR": r"international conference on learning representations|\biclr\b",
    "AAAI": r"\baaai\b",
    "IJCAI": r"\bijcai\b|international joint conference on artificial intelligence",
    "JMLR": r"journal of machine learning research|\bjmlr\b",
    "TMLR": r"transactions on machine learning research",
    "CoRL": r"conference on robot learning|\bcorl\b",
    # the acronym only where it names the conference: alone, with a year, or "RSS conference"/"proceedings of RSS"
    "RSS": r"robotics: science and systems|^rss(?:\s*'?\d{2,4})?$|\brss (?:conference|'?\d{2,4})\b|"
    r"proceedings of (?:the )?rss\b",
    "ICRA": r"international conference on robotics and automation|\bicra\b",
    "IROS": r"intelligent robots and systems|\biros\b",
    "Science Robotics": r"science robotics",
    "IJRR": r"international journal of robotics research",
    "T-RO": r"transactions on robotics\b",
    "RA-L": r"robotics and automation letters",
    "CVPR": r"computer vision and pattern recognition|\bcvpr\b",
    "ICCV": r"international conference on computer vision|\biccv\b",
    "ECCV": r"european conference on computer vision|\beccv\b",
    "TPAMI": r"pattern analysis and machine intelligence",
    "ACL": r"association for computational linguistics|\bacl\b",
    "EMNLP": r"empirical methods in natural language processing|\bemnlp\b",
    "NAACL": r"\bnaacl\b",
    "SIGGRAPH": r"\bsiggraph\b|acm transactions on graphics",
    "KDD": r"knowledge discovery and data mining|\bkdd\b",
    "Nature": r"^nature$|nature machine intelligence",
    "Science": r"^science$",
}
_VENUE_RE = {k: re.compile(v, re.I) for k, v in TOP_VENUES.items()}

RECENT_RATE = 24.0  # citations per year: two a month marks a recent paper people are already building on


def top_venue(rec: Any) -> str | None:
    for name in [*(getattr(rec, "venues", None) or []), rec.venue or ""]:
        for short, rx in _VENUE_RE.items():
            if name and rx.search(name.strip()):
                return short
    return None


def cites_per_year(c: Any, today: date | None = None) -> float:
    return (c.rec.citation_count or 0) / (months_since(c, today) / 12)


def recent_evidence(c: Any, today: date | None = None) -> str | None:
    """Why a recent paper deserves a slot, or None if nothing vouches for it."""
    if v := top_venue(c.rec):
        return f"accepted at {v}"
    if "web" in c.origin:
        return "recommended on the web"
    rate = cites_per_year(c, today)
    if rate >= RECENT_RATE:
        return f"{c.rec.citation_count} citations, {rate:.0f}/yr"
    return None
