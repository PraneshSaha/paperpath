"""Step 5: selection — anchors always, foundational ≥1, frontier quota, then greedy MMR with subtopic coverage."""

from __future__ import annotations

from datetime import date

import numpy as np

from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.pool import Candidate, Pool
from paperpath.pathbuilder.score import Weights, base_score, is_frontier
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, TopicSpec

REDUNDANCY = 0.20  # MMR penalty × max cosine to an already-selected paper
MIN_RELEVANCE = 0.55  # off-topic guard for non-anchor picks


def _coverage_gain(c: Candidate, covered: np.ndarray, subs: list[np.ndarray]) -> float:
    if c.vec is None or not subs:
        return 0.0
    sims = np.array([max(0.0, cos(c.vec, s)) for s in subs])
    return float(np.mean(np.maximum(0.0, sims - covered)))


def select(
    pool: Pool, spec: TopicSpec, subtopic_vecs: list[np.ndarray], w: Weights, today: date | None = None
) -> list[str]:
    _spine_max, total = DEPTH_BUDGET[spec.depth]
    chosen: list[str] = []
    covered = np.zeros(len(subtopic_vecs))

    def take(k: str, reason: str) -> None:
        nonlocal covered
        c = pool.cands[k]
        c.reason = reason
        chosen.append(k)
        if c.vec is not None and subtopic_vecs:
            covered = np.maximum(covered, [max(0.0, cos(c.vec, s)) for s in subtopic_vecs])

    for a in pool.anchors:
        take(a, "anchor (landmark paper)")
    # foundational: oldest quartile, highest centrality
    years = sorted(c.rec.year for c in pool.cands.values() if c.rec.year)
    q1 = years[len(years) // 4] if years else 0
    old = [c for c in pool.cands.values() if c.rec.year and c.rec.year <= q1]
    if not any((pool.cands[k].rec.year or 9999) <= q1 for k in chosen) and old:
        f = max(old, key=lambda c: c.scores["centrality"])
        take(f.key, "foundational quota (most central of the oldest quartile)")
    # frontier quota: last 18 months, by relevance + citation velocity
    quota = max(1, total // 6)
    frontier = sorted(
        (
            c
            for c in pool.cands.values()
            if is_frontier(c, today) and c.key not in chosen and c.scores["relevance"] >= MIN_RELEVANCE
        ),
        key=lambda c: c.scores["frontier"],
        reverse=True,
    )
    for c in frontier[:quota]:
        take(c.key, "frontier quota (recent: relevance + citation velocity)")
    # greedy MMR for the rest
    while len(chosen) < total:
        best, best_val = None, -1e9
        for c in pool.cands.values():
            if c.key in chosen or c.scores["relevance"] < MIN_RELEVANCE or is_frontier(c, today):
                continue
            c.scores["coverage"] = round(_coverage_gain(c, covered, subtopic_vecs), 4)
            s = base_score(c, w)
            red = max(
                (
                    cos(c.vec, pool.cands[k].vec)
                    for k in chosen
                    if c.vec is not None and pool.cands[k].vec is not None
                ),
                default=0.0,
            )
            val = s - REDUNDANCY * red
            if val > best_val:
                best, best_val = c, val
        if best is None:
            break
        best.score = base_score(best, w)
        take(best.key, f"MMR pick (score {best.score:.2f}, coverage +{best.scores['coverage']:.2f})")
    for c in pool.cands.values():  # final score incl. coverage for display
        c.score = base_score(c, w)
    return chosen
