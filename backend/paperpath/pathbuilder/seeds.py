"""Seed resolution. Landmarks by title match, the top hits for the query, aliases and arXiv, and the papers
the web step found (each matched to a real record, or left out)."""

from __future__ import annotations

from typing import Any

from paperpath.ingest.arxiv import Arxiv
from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.source import Scholar, key_of
from paperpath.pathbuilder.topicspec import TopicSpec


async def resolve_seeds(
    spec: TopicSpec, scholar: Scholar, arxiv: Arxiv | None, pool: Pool, *, per_query: int = 8
) -> None:
    for title in spec.landmarks:
        rec = await scholar.match(title)
        c = pool.add(rec, "landmark") if rec else None
        if c is not None:
            pool.anchors.append(c.key)
            pool.seeds.append(c.key)
        else:
            pool.log.append(f"landmark not found: {title!r}")
    for q in [spec.core_query, *spec.aliases]:
        for rec in await scholar.search(q, limit=per_query):
            if (c := pool.add(rec, "seed")) is not None:
                pool.seeds.append(c.key)
    if arxiv is not None:
        arx = await arxiv.search(f'all:"{spec.core_query}"', max_results=per_query)
        for rec in await scholar.by_arxiv([r.arxiv_id for r in arx if r.arxiv_id]):
            if (c := pool.add(rec, "seed")) is not None:
                pool.seeds.append(c.key)
    pool.anchors = list(dict.fromkeys(pool.anchors))
    pool.seeds = list(dict.fromkeys(pool.seeds))
    pool.log.append(f"seeds: {len(pool.seeds)} ({len(pool.anchors)} landmarks)")


def add_anchor_records(pool: Pool, recs: list[PaperRecord]) -> None:
    """Papers the user chose (papers / folder input) are anchors and seeds."""
    for rec in recs:
        if key_of(rec) and (c := pool.add(rec, "chosen")) is not None:  # "chosen": always kept
            pool.anchors.append(c.key)
            pool.seeds.append(c.key)
    pool.anchors = list(dict.fromkeys(pool.anchors))
    pool.seeds = list(dict.fromkeys(pool.seeds))


async def resolve_web_papers(
    papers: list[dict[str, Any]], scholar: Scholar, pool: Pool
) -> tuple[list[str], list[str]]:
    """Match each web-recommended paper to a real record (arXiv id first, then exact title). Matched papers
    become seeds, never anchors: the web suggests, the citation graph decides. Returns (found, missing)."""
    from paperpath.ingest.records import norm_arxiv

    found: list[str] = []
    missing: list[str] = []
    for p in papers:
        rec: PaperRecord | None = None
        if aid := norm_arxiv(str(p.get("arxiv_id") or "")):
            got = await scholar.by_arxiv([aid])
            rec = got[0] if got else None
        if rec is None and str(p.get("title") or "").strip():
            rec = await scholar.match(str(p["title"]))
        c = pool.add(rec, "web") if rec else None
        if c is None:
            missing.append(str(p.get("title") or "?"))
            continue
        pool.seeds.append(c.key)
        found.append(c.rec.title)
    pool.seeds = list(dict.fromkeys(pool.seeds))
    pool.log.append(f"web: {len(found)} matched, {len(missing)} not found")
    return found, missing
