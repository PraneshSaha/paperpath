"""Where the path builder gets papers from (docs/phases/M3.md §0).

Two sources behind one interface:

* `S2Scholar`: Semantic Scholar (needs a key in practice): SPECTER2 vectors, references via
  `/paper/batch`, influential-citation counts. Forward citations still come from OpenAlex.
* `OpenAlexScholar`: no key needed. References come with every work (`referenced_works`), vectors
  are computed locally (FastEmbed over title + abstract), and there are no influential-citation counts.

Every record a source returns is *complete*: it has `references` in the pool's key space and an
`embedding`, so the pipeline steps never care which source they run on. Pool keys are S2 paper ids or
OpenAlex work ids (`W…`); the two never mix within one build.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, Literal, Protocol

from paperpath.ingest.embed import Embedder
from paperpath.ingest.openalex import BASE as OA_BASE
from paperpath.ingest.openalex import LEAN_SELECT as OA_LEAN
from paperpath.ingest.openalex import SELECT as OA_SELECT
from paperpath.ingest.openalex import OpenAlex, oa_id_of, short_id
from paperpath.ingest.openalex import to_record as oa_record
from paperpath.ingest.records import PaperRecord
from paperpath.ingest.s2 import S2


def same_title(want: str, got: str) -> bool:
    """`want` names the paper `got`: equal, a prefix up to a subtitle ("Faster R-CNN" → "Faster R-CNN:
    Towards …"), or ≥ 0.9 similar. Both are `title_norm` forms."""
    from difflib import SequenceMatcher

    if not want or not got:
        return False
    if got == want or (got.startswith(want + " ") and len(want) >= 8):
        return True
    return SequenceMatcher(None, want, got).ratio() >= 0.9


class Scholar(Protocol):
    name: str  # "s2" | "openalex": shown in the build log and stored on the path
    has_influence: bool

    async def match(self, title: str) -> PaperRecord | None: ...
    async def search(self, query: str, limit: int) -> list[PaperRecord]: ...
    async def by_arxiv(self, arxiv_ids: Sequence[str]) -> list[PaperRecord]: ...
    async def fetch(self, keys: Sequence[str]) -> list[PaperRecord]: ...
    async def citing_where(
        self,
        recs: Sequence[PaperRecord],
        *,
        search: str | None = None,
        topic: str | None = None,
        sort: str = "cited_by_count:desc",
        fields: Fields = "full",
        limit: int = 50,
        page: int = 1,
        ttl_s: int | None = None,
    ) -> list[PaperRecord]: ...
    async def recent(self, query: str, since_year: int, limit: int) -> list[PaperRecord]: ...
    async def surveys(self, query: str, limit: int) -> list[PaperRecord]: ...
    async def text_vectors(self, texts: Sequence[str]) -> list[list[float]]: ...


# What a citing query returns (M18 §18.4): `full` complete records (references, embedded: the only one that
# embeds), `lean` what the survey rules read (no embedding), `id` just the work id, `meta` the library record
# Find answers reads (with publication date and open-access PDF; it embeds its own text later).
Fields = Literal["full", "lean", "id", "meta"]
CITING_CHUNK = 50  # OpenAlex takes at most 50 ids in one `cites:` filter
_SELECT: dict[str, str] = {
    "lean": OA_LEAN,
    "id": "id",
    "meta": OA_SELECT + ",publication_date,best_oa_location",
}


async def oa_citing(
    oa: OpenAlex,
    ids: Sequence[str],
    *,
    search: str | None,
    topic: str | None,
    sort: str,
    select: str,
    limit: int,
    page: int,
    ttl_s: int | None,
) -> list[dict[str, Any]]:
    """The one OpenAlex citing query: works citing any of `ids` (50 per request), optionally matching a
    full-text `search` (relevance order) or a primary topic, else in `sort` order. Raw works."""
    out: list[dict[str, Any]] = []
    ids = list(dict.fromkeys(i for i in ids if i))
    for i in range(0, len(ids), CITING_CHUNK):
        f = "cites:" + "|".join(ids[i : i + CITING_CHUNK])
        if topic:
            f += f",primary_topic.id:{topic}"
        params: dict[str, Any] = {"filter": f, "per-page": min(limit, 200), "select": select}
        if search:
            params["search"] = search[:300]
        else:
            params["sort"] = sort
        if page > 1:
            params["page"] = page
        kw = {"ttl_s": ttl_s} if ttl_s else {}
        data = await oa.http.get_json(f"{OA_BASE}/works", params, **kw)
        out += [w for w in data.get("results") or [] if w.get("id")]
    return out


async def _oa_ids(oa: OpenAlex, recs: Sequence[PaperRecord]) -> list[str]:
    return [x for r in recs if (x := await oa_id_of(oa, r))]


def _lean(w: dict[str, Any]) -> PaperRecord:
    """A lean or id-only work as a record (no references, no embedding)."""
    if not w.get("title"):
        return PaperRecord(title="", openalex_id=short_id(w.get("id")), source="openalex")
    rec = oa_record(w)
    rec.publication_date = w.get("publication_date") or None
    return rec


def key_of(rec: PaperRecord) -> str | None:
    """The pool key: S2 id when the record came from S2, else the OpenAlex work id."""
    return rec.s2_id or rec.openalex_id


# ---- Semantic Scholar -----------------------------------------------------------------------------
def s2_keys(recs: Sequence[PaperRecord]) -> list[str]:
    """S2 batch keys for records from OpenAlex: by DOI, else arXiv id; records with neither are dropped."""
    out = []
    for r in recs:
        if r.doi:
            out.append(f"DOI:{r.doi}")
        elif r.arxiv_id:
            out.append(f"ARXIV:{r.arxiv_id}")
    return out


class S2Scholar:
    name = "s2"
    has_influence = True

    def __init__(self, s2: S2, oa: OpenAlex, embedder: Embedder | None = None) -> None:
        self.s2, self.oa, self.embedder = s2, oa, embedder

    async def _full(self, ids: Sequence[str]) -> list[PaperRecord]:
        return await self.s2.batch(list(dict.fromkeys(ids)), references=True, embedding=True)

    async def match(self, title: str) -> PaperRecord | None:
        rec = await self.s2.match(title)
        if not rec or not rec.s2_id:
            return None
        full = await self._full([rec.s2_id])
        return full[0] if full else None

    async def search(self, query: str, limit: int) -> list[PaperRecord]:
        return await self._full([r.s2_id for r in await self.s2.search(query, limit=limit) if r.s2_id])

    async def by_arxiv(self, arxiv_ids: Sequence[str]) -> list[PaperRecord]:
        return await self._full([f"ARXIV:{a}" for a in arxiv_ids])

    async def fetch(self, keys: Sequence[str]) -> list[PaperRecord]:
        return await self._full(keys)

    async def citing_where(
        self,
        recs: Sequence[PaperRecord],
        *,
        search: str | None = None,
        topic: str | None = None,
        sort: str = "cited_by_count:desc",
        fields: Fields = "full",
        limit: int = 50,
        page: int = 1,
        ttl_s: int | None = None,
    ) -> list[PaperRecord]:
        """Citing works come from OpenAlex (by the papers' OpenAlex ids); `full` maps them to S2 by DOI or
        arXiv id (works with neither are dropped)."""
        works = await oa_citing(
            self.oa, await _oa_ids(self.oa, recs), search=search, topic=topic, sort=sort,
            select=_SELECT.get(fields, OA_SELECT), limit=limit, page=page, ttl_s=ttl_s,
        )  # fmt: skip
        if fields != "full":
            return [_lean(w) for w in works]
        return await self._full(s2_keys([oa_record(w) for w in works]))

    async def recent(self, query: str, since_year: int, limit: int) -> list[PaperRecord]:
        recs = await self.s2.bulk(query, year=f"{since_year}-", limit=limit)
        return await self._full([r.s2_id for r in recs if r.s2_id])

    async def surveys(self, query: str, limit: int) -> list[PaperRecord]:
        return await self.search(f"survey {query}", limit)

    async def text_vectors(self, texts: Sequence[str]) -> list[list[float]]:
        """Text has no SPECTER2 vector: use the mean vector of the top hits for each text."""
        import numpy as np

        out = []
        for t in texts:
            vecs = [np.asarray(r.embedding) for r in await self.search(t, 5) if r.embedding]
            out.append(np.mean(vecs, axis=0).tolist() if vecs else [])
        return out


# ---- OpenAlex + local vectors ---------------------------------------------------------------------
SCHOLAR_SELECT = OA_SELECT + ",referenced_works,publication_date"


def _oa_full(w: dict[str, Any]) -> PaperRecord:
    rec = oa_record(w)
    rec.references = [x for x in (short_id(r) for r in w.get("referenced_works") or []) if x]
    rec.publication_date = w.get("publication_date") or None
    return rec


class OpenAlexScholar:
    name = "openalex"
    has_influence = False

    def __init__(self, oa: OpenAlex, embedder: Embedder) -> None:
        self.oa, self.http, self.embedder = oa, oa.http, embedder

    async def _works(self, params: dict[str, Any]) -> list[PaperRecord]:
        data = await self.http.get_json(f"{OA_BASE}/works", {**params, "select": SCHOLAR_SELECT})
        recs = [_oa_full(w) for w in data.get("results") or [] if w.get("title")]
        await self._embed(recs)
        return recs

    async def _embed(self, recs: list[PaperRecord]) -> None:
        todo = [r for r in recs if not r.embedding]
        if not todo:
            return
        texts = [f"{r.title}. {r.abstract or ''}"[:2000] for r in todo]
        vecs = await asyncio.to_thread(self.embedder.embed, texts)
        for r, v in zip(todo, vecs, strict=True):
            r.embedding = v

    async def match(self, title: str) -> PaperRecord | None:
        from paperpath.ingest.records import title_norm

        hits = await self._works({"search": title[:300], "per-page": 5})
        want = title_norm(title)
        for r in hits:  # an exact title wins over relevance order
            if r.title_norm == want:
                return r
        # titles can come from a model: accept only the same title (a short form of it, or a near-exact
        # spelling), never just the top search hit
        return next((r for r in hits if same_title(want, r.title_norm)), None)

    async def search(self, query: str, limit: int) -> list[PaperRecord]:
        return await self._works({"search": query[:300], "per-page": min(limit, 200)})

    async def by_arxiv(self, arxiv_ids: Sequence[str]) -> list[PaperRecord]:
        dois = [f"10.48550/arxiv.{a}" for a in arxiv_ids]
        out: list[PaperRecord] = []
        for i in range(0, len(dois), 50):
            out += await self._works({"filter": "doi:" + "|".join(dois[i : i + 50]), "per-page": 50})
        return out

    async def fetch(self, keys: Sequence[str]) -> list[PaperRecord]:
        ids = list(dict.fromkeys(k for k in keys if k))
        out: list[PaperRecord] = []
        for i in range(0, len(ids), 50):
            out += await self._works({"filter": "openalex_id:" + "|".join(ids[i : i + 50]), "per-page": 50})
        return out

    async def citing_where(
        self,
        recs: Sequence[PaperRecord],
        *,
        search: str | None = None,
        topic: str | None = None,
        sort: str = "cited_by_count:desc",
        fields: Fields = "full",
        limit: int = 50,
        page: int = 1,
        ttl_s: int | None = None,
    ) -> list[PaperRecord]:
        works = await oa_citing(
            self.oa, await _oa_ids(self.oa, recs), search=search, topic=topic, sort=sort,
            select=SCHOLAR_SELECT if fields == "full" else _SELECT[fields], limit=limit, page=page, ttl_s=ttl_s,
        )  # fmt: skip
        if fields != "full":
            return [_lean(w) for w in works]
        out = [_oa_full(w) for w in works if w.get("title")]
        await self._embed(out)
        return out

    async def recent(self, query: str, since_year: int, limit: int) -> list[PaperRecord]:
        return await self._works(
            {
                "search": query[:300],
                "filter": f"from_publication_date:{since_year}-01-01",
                "sort": "cited_by_count:desc",
                "per-page": min(limit, 200),
            }
        )

    async def surveys(self, query: str, limit: int) -> list[PaperRecord]:
        return await self._works(
            {"search": f"{query} survey"[:300], "filter": "type:review", "per-page": min(limit, 200)}
        ) or await self.search(f"survey of {query}", limit)

    async def text_vectors(self, texts: Sequence[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embedder.embed, list(texts))


def scholar_for(http: Any, home: Any, embedder: Embedder | None = None) -> Scholar:
    """The source for a build: S2 if a key is set, else OpenAlex with local vectors.

    The path builder always needs vectors, so it uses FastEmbed even when library embeddings are off.
    """
    from paperpath.ingest.embed import FastEmbedder

    emb = embedder or FastEmbedder(home / "cache" / "models")
    return make_scholar(S2(http), OpenAlex(http), emb, s2_key=bool(http.credentials().s2_api_key))


def make_scholar(s2: S2 | None, oa: OpenAlex, embedder: Embedder, *, s2_key: bool) -> Scholar:
    """S2 when a key is set (keyless S2 is rate-limited to the point of being unusable), else OpenAlex."""
    if s2 is not None and s2_key:
        return S2Scholar(s2, oa, embedder)
    return OpenAlexScholar(oa, embedder)


__all__ = ["OpenAlexScholar", "S2Scholar", "Scholar", "key_of", "make_scholar"]
