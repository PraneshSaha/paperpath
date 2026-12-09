"""arXiv Atom API (export.arxiv.org): search, lookup by id, and the PDF URL. 1 request / 3 s (http.py)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from paperpath.ingest.http import ScholarlyHttp
from paperpath.ingest.records import PaperRecord, norm_arxiv, norm_doi

BASE = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def parse_feed(xml: str) -> list[PaperRecord]:
    root = ET.fromstring(xml)
    out = []
    for e in root.findall("a:entry", NS):

        def t(tag: str, e: ET.Element = e) -> str:
            el = e.find(tag, NS)
            return " ".join((el.text or "").split()) if el is not None else ""

        published = t("a:published")
        pdf = next((link.get("href") for link in e.findall("a:link", NS) if link.get("title") == "pdf"), None)
        out.append(
            PaperRecord(
                title=t("a:title"),
                year=int(published[:4]) if published[:4].isdigit() else None,
                arxiv_id=norm_arxiv(t("a:id")),
                doi=norm_doi(t("arxiv:doi")) or None,
                abstract=t("a:summary") or None,
                authors=[" ".join((a.findtext("a:name", "", NS)).split()) for a in e.findall("a:author", NS)],
                oa_pdf_url=pdf,
                publication_date=published[:10] or None,
                source="arxiv",
            )
        )
    return out


class Arxiv:
    def __init__(self, http: ScholarlyHttp) -> None:
        self.http = http

    async def search(self, query: str, max_results: int = 25) -> list[PaperRecord]:
        xml = await self.http.get_text(
            BASE, {"search_query": query, "start": 0, "max_results": max_results, "sortBy": "relevance"}
        )
        return parse_feed(xml)

    async def search_page(self, query: str, start: int = 0, max_results: int = 20) -> list[PaperRecord]:
        """Library search: arXiv's own query syntax is passed through (all:, ti:, au:, cat:)."""
        q = query if re.search(r"\b(all|ti|au|abs|cat|id):", query) else f"all:{query}"
        xml = await self.http.get_text(
            BASE,
            {"search_query": q, "start": start, "max_results": max_results, "sortBy": "relevance"},
            ttl_s=86400,
        )
        return parse_feed(xml)

    async def by_id(self, arxiv_id: str) -> PaperRecord | None:
        xml = await self.http.get_text(BASE, {"id_list": arxiv_id, "max_results": 1})
        recs = [r for r in parse_feed(xml) if r.title and r.title.lower() != "error"]
        return recs[0] if recs else None


def pdf_url(arxiv_id: str) -> str:
    return f"https://export.arxiv.org/pdf/{arxiv_id}"
