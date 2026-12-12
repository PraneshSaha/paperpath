"""Semantic Scholar Graph API client (https://api.semanticscholar.org/api-docs/graph)."""

from __future__ import annotations

from typing import Any

from paperpath.ingest.http import ScholarlyHttp
from paperpath.ingest.records import PaperRecord, norm_arxiv, norm_doi

BASE = "https://api.semanticscholar.org/graph/v1"
FIELDS = (
    "paperId,externalIds,title,abstract,year,venue,authors,citationCount,influentialCitationCount,"
    "tldr,openAccessPdf,fieldsOfStudy,publicationDate,publicationTypes"
)
BATCH_MAX = 500


def to_record(p: dict[str, Any]) -> PaperRecord:
    ext = p.get("externalIds") or {}
    emb = (p.get("embedding") or {}).get("vector")
    return PaperRecord(
        title=p.get("title") or "",
        year=p.get("year"),
        s2_id=p.get("paperId"),
        arxiv_id=norm_arxiv(ext.get("ArXiv")),
        doi=norm_doi(ext.get("DOI")),
        abstract=p.get("abstract"),
        venue=p.get("venue") or None,
        authors=[a.get("name", "") for a in p.get("authors") or []],
        citation_count=p.get("citationCount"),
        influential_citation_count=p.get("influentialCitationCount"),
        tldr=(p.get("tldr") or {}).get("text"),
        oa_pdf_url=(p.get("openAccessPdf") or {}).get("url") or None,
        fields=list(p.get("fieldsOfStudy") or []),
        embedding=emb,
        references=[r["paperId"] for r in p.get("references") or [] if r.get("paperId")],
        publication_date=p.get("publicationDate"),
        source="s2",
        work_type="review" if "Review" in (p.get("publicationTypes") or []) else None,
    )


class S2:
    def __init__(self, http: ScholarlyHttp) -> None:
        self.http = http

    async def search(self, query: str, limit: int = 50, year: str | None = None) -> list[PaperRecord]:
        params: dict[str, Any] = {"query": query, "limit": limit, "fields": FIELDS}
        if year:
            params["year"] = year
        data = await self.http.get_json(f"{BASE}/paper/search", params)
        return [to_record(p) for p in data.get("data") or []]

    async def match(self, title: str) -> PaperRecord | None:
        from paperpath.ingest.http import HttpError

        try:
            data = await self.http.get_json(f"{BASE}/paper/search/match", {"query": title, "fields": FIELDS})
        except HttpError as e:
            if e.status == 404:
                return None
            raise
        hits = data.get("data") or []
        return to_record(hits[0]) if hits else None

    async def bulk(
        self, query: str, *, sort: str = "citationCount:desc", year: str | None = None, limit: int = 100
    ) -> list[PaperRecord]:
        params: dict[str, Any] = {"query": query, "sort": sort, "fields": FIELDS}
        if year:
            params["year"] = year
        data = await self.http.get_json(f"{BASE}/paper/search/bulk", params)
        return [to_record(p) for p in (data.get("data") or [])[:limit]]

    async def batch(
        self, ids: list[str], *, references: bool = True, embedding: bool = False
    ) -> list[PaperRecord]:
        """ids: S2 ids or prefixed (ARXIV:…, DOI:…). Missing papers are skipped."""
        fields = (
            FIELDS
            + (",references.paperId" if references else "")
            + (",embedding.specter_v2" if embedding else "")
        )
        out: list[PaperRecord] = []
        for i in range(0, len(ids), BATCH_MAX):
            chunk = ids[i : i + BATCH_MAX]
            data = await self.http.request_json(
                "POST", f"{BASE}/paper/batch", params={"fields": fields}, json_body={"ids": chunk}
            )
            out.extend(to_record(p) for p in data if p)
        return out
