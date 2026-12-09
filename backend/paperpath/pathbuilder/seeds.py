"""Step 2: seed resolution. Landmarks via S2 search/match, plus top S2 + arXiv hits for the query/aliases."""

from __future__ import annotations

from paperpath.ingest.arxiv import Arxiv
from paperpath.ingest.s2 import S2
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.topicspec import TopicSpec


async def resolve_seeds(spec: TopicSpec, s2: S2, arxiv: Arxiv, pool: Pool, *, per_query: int = 8) -> None:
    ids: list[str] = []
    for title in spec.landmarks:
        rec = await s2.match(title)
        if rec and rec.s2_id:
            ids.append(rec.s2_id)
            pool.anchors.append(rec.s2_id)
        else:
            pool.log.append(f"landmark not found on S2: {title!r}")
    for q in [spec.core_query, *spec.aliases]:
        for rec in await s2.search(q, limit=per_query):
            if rec.s2_id:
                ids.append(rec.s2_id)
    arx = await arxiv.search(f'all:"{spec.core_query}"', max_results=per_query)
    ids.extend(f"ARXIV:{r.arxiv_id}" for r in arx if r.arxiv_id)
    # one batch call: full records with references + SPECTER2 for every seed
    seen: set[str] = set()
    for rec in await s2.batch(list(dict.fromkeys(ids)), references=True, embedding=True):
        if rec.s2_id and rec.s2_id not in seen:
            seen.add(rec.s2_id)
            pool.add(rec, "landmark" if rec.s2_id in pool.anchors else "seed")
            pool.seeds.append(rec.s2_id)
    pool.anchors = [a for a in dict.fromkeys(pool.anchors) if a in pool.cands]
    pool.log.append(f"seeds: {len(pool.seeds)} ({len(pool.anchors)} landmarks)")
