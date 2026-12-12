"""Source-neutral paper record that S2, OpenAlex and arXiv clients all produce."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any


def title_norm(title: str) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", t)).strip()


def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = (
        doi.strip()
        .lower()
        .removeprefix("https://doi.org/")
        .removeprefix("http://doi.org/")
        .removeprefix("doi:")
    )
    return d or None


def norm_arxiv(aid: str | None) -> str | None:
    """'arXiv:1504.08083v2' / 'http://arxiv.org/abs/1504.08083v2' → '1504.08083'."""
    if not aid:
        return None
    a = aid.strip().split("/abs/")[-1].removeprefix("arXiv:").removeprefix("arxiv:")
    return re.sub(r"v\d+$", "", a) or None


@dataclass
class PaperRecord:
    title: str
    year: int | None = None
    s2_id: str | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    openalex_id: str | None = None
    abstract: str | None = None
    venue: str | None = None
    authors: list[str] = field(default_factory=list)
    citation_count: int | None = None
    influential_citation_count: int | None = None
    tldr: str | None = None
    oa_pdf_url: str | None = None
    fields: list[str] = field(default_factory=list)
    embedding: list[float] | None = None  # SPECTER2 (S2) when requested
    references: list[str] = field(default_factory=list)  # s2 ids this paper cites
    publication_date: str | None = None
    source: str = ""
    work_type: str | None = None  # "review" for surveys (OpenAlex type, S2 publicationTypes)
    pages: int | None = None  # page count, when the source gives a page range
    venues: list[str] = field(default_factory=list)  # every venue it appeared in (preprint + proceedings)

    @property
    def title_norm(self) -> str:
        return title_norm(self.title)

    def ids(self) -> dict[str, Any]:
        return {
            "s2_id": self.s2_id,
            "arxiv_id": self.arxiv_id,
            "doi": self.doi,
            "openalex_id": self.openalex_id,
        }
