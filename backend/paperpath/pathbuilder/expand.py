"""Step 3: graph expansion — backward 2 hops, forward by citation count, recent bulk, surveys. Cap ~300."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

import numpy as np

from paperpath.ingest.openalex import OpenAlex
from paperpath.ingest.s2 import S2
from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.topicspec import TopicSpec

POOL_CAP = 300
HOP2_TOP = 40


def _keep_refs(ref_lists: list[list[str]], known: set[str], min_count: int) -> list[str]:
    counts = Counter(r for refs in ref_lists for r in set(refs))
    return [r for r, n in counts.most_common() if n >= min_count and r not in known]


async def expand(spec: TopicSpec, s2: S2, oa: OpenAlex, pool: Pool) -> None:
    seeds = [pool.cands[s] for s in pool.seeds]
    # backward hop 1: all refs of anchors; refs of other seeds when cited by ≥2 seeds
    anchor_refs = {r for a in pool.anchors for r in pool.cands[a].rec.references}
    hop1 = list(anchor_refs - set(pool.cands)) + _keep_refs(
        [c.rec.references for c in seeds], set(pool.cands), 2
    )
    for rec in await s2.batch(list(dict.fromkeys(hop1)), references=True, embedding=True):
        pool.add(rec, "backward1")
    # backward hop 2: refs of the top-cited hop-1 papers, kept when cited by ≥2 of them
    hop1_c = sorted(
        (c for c in pool.cands.values() if "backward1" in c.origin),
        key=lambda c: c.rec.citation_count or 0,
        reverse=True,
    )[:HOP2_TOP]
    hop2 = _keep_refs([c.rec.references for c in hop1_c], set(pool.cands), 2)[:120]
    for rec in await s2.batch(hop2, references=True, embedding=True):
        pool.add(rec, "backward2")
    # forward: OpenAlex `cites:` sorted by cited_by_count, for anchors (or top seeds when no anchors)
    fwd_from = pool.anchors or sorted(pool.seeds, key=lambda k: pool.cands[k].rec.citation_count or 0)[-5:]
    fwd_ids: list[str] = []
    for k in fwd_from:
        rec = pool.cands[k].rec
        ident = (
            f"doi:{rec.doi}" if rec.doi else (f"doi:10.48550/arxiv.{rec.arxiv_id}" if rec.arxiv_id else None)
        )
        work = await oa.work(ident) if ident else None
        if work is None or not work.openalex_id:
            pool.log.append(f"no OpenAlex id for {rec.title!r}; forward citations skipped")
            continue
        for w in await oa.citing(work.openalex_id, limit=25):
            if w.doi:
                fwd_ids.append(f"DOI:{w.doi}")
            elif w.arxiv_id:
                fwd_ids.append(f"ARXIV:{w.arxiv_id}")
    # recent: last 24 months, by citation count
    year = datetime.now(UTC).year
    recent = await s2.bulk(spec.core_query, year=f"{year - 2}-", limit=40)
    surveys = await s2.search(f"survey {spec.core_query}", limit=10)
    extra = list(dict.fromkeys(fwd_ids + [r.s2_id for r in recent + surveys if r.s2_id]))
    origin_of = {r.s2_id: "recent" for r in recent} | {r.s2_id: "survey" for r in surveys}
    for rec in await s2.batch(extra, references=True, embedding=True):
        pool.add(rec, origin_of.get(rec.s2_id, "forward"))
    cap(pool)
    pool.build_graph()
    pool.log.append(f"pool: {len(pool.cands)} papers, {pool.graph.number_of_edges()} citation edges")


def cap(pool: Pool, limit: int = POOL_CAP) -> None:
    """Keep anchors + seeds, then the most seed-similar papers up to the cap."""
    if len(pool.cands) <= limit:
        return
    keep = set(pool.anchors) | set(pool.seeds)
    vecs = [v for s in pool.seeds if (v := pool.cands[s].vec) is not None]
    centroid = np.mean(vecs, axis=0) if vecs else None

    def sim(k: str) -> float:
        v = pool.cands[k].vec
        return cos(v, centroid) if v is not None and centroid is not None else 0.0

    rest = sorted((k for k in pool.cands if k not in keep), key=sim, reverse=True)
    for k in rest[max(0, limit - len(keep)) :]:
        del pool.cands[k]
