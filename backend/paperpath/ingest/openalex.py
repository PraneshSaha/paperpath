"""OpenAlex works API: forward citations sorted by count and ID mapping (https://docs.openalex.org)."""

from __future__ import annotations

from typing import Any

from paperpath.ingest.http import ScholarlyHttp
from paperpath.ingest.records import PaperRecord, norm_doi

BASE = "https://api.openalex.org"
SELECT = (
    "id,doi,title,publication_year,cited_by_count,ids,primary_location,authorships,abstract_inverted_index,"
    "type,biblio,locations"
)


def _abstract(inv: dict[str, list[int]] | None) -> str | None:
    if not inv:
        return None
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def short_id(oa: str | None) -> str | None:
    return oa.rsplit("/", 1)[-1] if oa else None


def _pages(biblio: dict[str, Any] | None) -> int | None:
    b = biblio or {}
    try:
        n = int(str(b.get("last_page"))) - int(str(b.get("first_page"))) + 1
    except (TypeError, ValueError):
        return None
    return n if 0 < n < 2000 else None


def to_record(w: dict[str, Any]) -> PaperRecord:
    ids = w.get("ids") or {}
    loc = w.get("primary_location") or {}
    arxiv = None
    for key in ("arxiv",):
        if ids.get(key):
            arxiv = str(ids[key]).rsplit("/", 1)[-1]
    landing = str(loc.get("landing_page_url") or "")
    if not arxiv and "arxiv.org/abs/" in landing:
        arxiv = landing.split("/abs/")[-1]
    from paperpath.ingest.records import norm_arxiv

    return PaperRecord(
        title=w.get("title") or "",
        year=w.get("publication_year"),
        openalex_id=short_id(w.get("id")),
        doi=norm_doi(w.get("doi")),
        arxiv_id=norm_arxiv(arxiv),
        abstract=_abstract(w.get("abstract_inverted_index")),
        venue=((loc.get("source") or {}).get("display_name")) or None,
        authors=[(a.get("author") or {}).get("display_name", "") for a in w.get("authorships") or []],
        citation_count=w.get("cited_by_count"),
        oa_pdf_url=loc.get("pdf_url") or (w.get("best_oa_location") or {}).get("pdf_url") or None,
        source="openalex",
        work_type=w.get("type") or None,
        pages=_pages(w.get("biblio")),
        venues=list(
            dict.fromkeys(
                n
                for loc_ in [loc, *(w.get("locations") or [])]
                if (n := ((loc_ or {}).get("source") or {}).get("display_name"))
            )
        ),
    )


class OpenAlex:
    def __init__(self, http: ScholarlyHttp) -> None:
        self.http = http

    async def work(self, ident: str) -> PaperRecord | None:
        """ident: W-id, 'doi:10.…', or 'arxiv:…' isn't supported by OpenAlex (use DOI 10.48550/arXiv.<id>)."""
        from paperpath.ingest.http import HttpError

        try:
            return to_record(await self.http.get_json(f"{BASE}/works/{ident}", {"select": SELECT}))
        except HttpError as e:
            if e.status == 404:
                return None
            raise

    async def citing(self, openalex_id: str, limit: int = 50) -> list[PaperRecord]:
        """Forward citations, most-cited first."""
        data = await self.http.get_json(
            f"{BASE}/works",
            {
                "filter": f"cites:{openalex_id}",
                "sort": "cited_by_count:desc",
                "per-page": min(limit, 200),
                "select": SELECT,
            },
        )
        return [to_record(w) for w in data.get("results") or []]

    async def search_title(self, title: str, limit: int = 5) -> list[PaperRecord]:
        data = await self.http.get_json(
            f"{BASE}/works",
            {"search": title[:300], "per-page": limit, "select": SELECT},
            ttl_s=7 * 86400,
        )
        return [to_record(w) for w in data.get("results") or [] if w.get("title")]

    async def by_doi(self, doi: str) -> PaperRecord | None:
        return await self.work(f"doi:{doi}")

    async def references(self, openalex_id: str, limit: int = 200) -> list[PaperRecord]:
        """The works this paper cites (OpenAlex `referenced_works`), with metadata, in batches of 50."""
        w = await self.http.get_json(f"{BASE}/works/{openalex_id}", {"select": "id,referenced_works"})
        ids = [short_id(x) for x in (w.get("referenced_works") or [])][:limit]
        out: list[PaperRecord] = []
        for i in range(0, len(ids), 50):
            part = "|".join(x for x in ids[i : i + 50] if x)
            if not part:
                continue
            data = await self.http.get_json(
                f"{BASE}/works", {"filter": f"openalex_id:{part}", "per-page": 50, "select": SELECT}
            )
            out.extend(to_record(x) for x in data.get("results") or [] if x.get("title"))
        return out
