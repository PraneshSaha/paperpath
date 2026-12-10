"""Step 3: graph expansion: backward 2 hops, forward by citation count, recent, surveys. Cap ~300."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime

import numpy as np

from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.source import Scholar
from paperpath.pathbuilder.topicspec import TopicSpec

POOL_CAP = 300
HOP2_TOP = 40


def _keep_refs(ref_lists: list[list[str]], known: set[str], min_count: int) -> list[str]:
    # deterministic across processes (set order isn't): most-cited first, ties by id
    counts = Counter(r for refs in ref_lists for r in dict.fromkeys(refs))
    ranked = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
    return [r for r, n in ranked if n >= min_count and r not in known]


async def expand(
    spec: TopicSpec, scholar: Scholar, pool: Pool, *, frontier_months: int = 24, today: date | None = None
) -> None:
    seeds = [pool.cands[s] for s in pool.seeds if s in pool.cands]
    # backward hop 1: all refs of anchors; refs of other seeds when cited by ≥2 seeds
    anchor_refs = {pool.canon(r) for a in pool.anchors for r in pool.cands[a].rec.references}
    hop1 = sorted(anchor_refs - set(pool.cands)) + _keep_refs(
        [[pool.canon(r) for r in c.rec.references] for c in seeds], set(pool.cands), 2
    )
    for rec in await scholar.fetch(list(dict.fromkeys(hop1))):
        pool.add(rec, "backward1")
    # backward hop 2: refs of the top-cited hop-1 papers, kept when cited by ≥2 of them
    hop1_c = sorted(
        (c for c in pool.cands.values() if "backward1" in c.origin),
        key=lambda c: c.rec.citation_count or 0,
        reverse=True,
    )[:HOP2_TOP]
    hop2 = _keep_refs([[pool.canon(r) for r in c.rec.references] for c in hop1_c], set(pool.cands), 2)[:120]
    for rec in await scholar.fetch(hop2):
        pool.add(rec, "backward2")
    # forward: citing papers, most cited first, for anchors (or the top seeds when there are none)
    fwd_from = (
        pool.anchors
        or sorted(
            (s for s in pool.seeds if s in pool.cands), key=lambda k: pool.cands[k].rec.citation_count or 0
        )[-5:]
    )
    for k in fwd_from:
        got = await scholar.citing(pool.cands[k].rec, 25)
        if not got:
            pool.log.append(f"no citing papers found for {pool.cands[k].rec.title!r}")
        for rec in got:
            pool.add(rec, "forward")
    # recent (the frontier window) by citation count, and surveys
    year = (today or datetime.now(UTC).date()).year  # `today` pins the query for golden replays
    for rec in await scholar.recent(spec.core_query, year - max(1, frontier_months // 12), 40):
        pool.add(rec, "recent")
    for rec in await scholar.surveys(spec.core_query, 10):
        pool.add(rec, "survey")
    n = Counter(o for c in pool.cands.values() for o in set(c.origin))
    pool.log.append(
        f"backward 2 hops: {len(set(hop1))} refs, {n['backward1'] + n['backward2']} kept "
        f"(all anchor refs, or cited by ≥2 seeds)"
    )
    pool.log.append(f"forward: {n['forward']} citing papers · recent: {n['recent']} · surveys: {n['survey']}")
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
