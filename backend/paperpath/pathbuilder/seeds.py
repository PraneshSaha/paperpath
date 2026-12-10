"""Step 2: seed resolution. Landmarks by title match, plus the top hits for the query, aliases and arXiv."""

from __future__ import annotations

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
        if key_of(rec) and (c := pool.add(rec, "landmark")) is not None:
            pool.anchors.append(c.key)
            pool.seeds.append(c.key)
    pool.anchors = list(dict.fromkeys(pool.anchors))
    pool.seeds = list(dict.fromkeys(pool.seeds))
