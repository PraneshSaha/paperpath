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
KNOWN_EXPAND = 12  # read papers the pool grows from (M8)
KNOWN_REFS = 40
KNOWN_CITING = 25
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
        got = await scholar.citing_where([pool.cands[k].rec], limit=25)
        if not got:
            pool.log.append(f"no citing papers found for {pool.cands[k].rec.title!r}")
        for rec in got:
            pool.add(rec, "forward")
    # papers the learner has read (M8): the new path goes onward from them, so what they cite and what cites
    # them join the pool whatever the ≥2-seeds rule says (they aren't seeds: seeds would centre the cap on
    # the old topic). At most KNOWN_EXPAND of them, in the order given (closest to the question first).
    known = [k for k, c in pool.cands.items() if "known" in c.origin][:KNOWN_EXPAND]
    if known:
        refs = [pool.canon(r) for k in known for r in pool.cands[k].rec.references[:KNOWN_REFS]]
        for rec in await scholar.fetch(list(dict.fromkeys(r for r in refs if r not in pool.cands))):
            pool.add(rec, "backward1")
        for k in known:
            for rec in await scholar.citing_where([pool.cands[k].rec], limit=KNOWN_CITING):
                pool.add(rec, "forward")
        pool.log.append(f"onward from {len(known)} papers you've read")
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


def cap(pool: Pool, limit: int = POOL_CAP, *, centre: np.ndarray | None = None) -> None:
    """Keep anchors + seeds (and an expansion's seed paper), then the papers closest to `centre` (the seeds'
    centroid when not given) up to the cap. Papers the learner has read, and papers an expansion skips (on
    the parent path), stay (why-not lists them) but don't count against the cap, nor pull its centre."""
    exempt = {k for k in pool.cands if (pool.is_known(k) or pool.is_skipped(k)) and k not in pool.anchors}
    if len(pool.cands) - len(exempt) <= limit:
        return
    keep = (set(pool.anchors) | set(pool.seeds) | ({pool.seed_key} if pool.seed_key else set())) - exempt
    if centre is None:
        vecs = [v for s in pool.seeds if s not in exempt and (v := pool.cands[s].vec) is not None]
        centre = np.mean(vecs, axis=0) if vecs else None

    def sim(k: str) -> float:
        v = pool.cands[k].vec
        return cos(v, centre) if v is not None and centre is not None else 0.0

    rest = sorted((k for k in pool.cands if k not in keep and k not in exempt), key=sim, reverse=True)
    for k in rest[max(0, limit - len(keep)) :]:
        del pool.cands[k]
