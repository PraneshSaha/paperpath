"""Step 5: selection — anchors always, foundational ≥1, frontier quota, then greedy MMR with subtopic coverage."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np

from paperpath.pathbuilder.graph import calibrator, cos
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.score import Weights, base_score, is_frontier
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, TopicSpec

REDUNDANCY = 0.20  # MMR penalty × max cosine to an already-selected paper
MIN_RELEVANCE = 0.55  # off-topic guard for non-anchor picks (SPECTER2 cosine)
MIN_RELEVANCE_CALIBRATED = 0.30  # the same guard on the per-pool 0..1 scale used for local vectors


def _coverage_gain(sims: np.ndarray | None, covered: np.ndarray) -> float:
    if sims is None or not len(sims):
        return 0.0
    return float(np.mean(np.maximum(0.0, sims - covered)))


def subtopic_sims(pool: Pool, subs: list[np.ndarray]) -> dict[str, np.ndarray]:
    """Each candidate's similarity to each subtopic (calibrated per pool for local vectors)."""
    raw = {k: np.array([cos(c.vec, s) for s in subs]) for k, c in pool.cands.items() if c.vec is not None}
    if not pool.calibrate or not raw:
        return {k: np.maximum(0.0, v) for k, v in raw.items()}
    cal = calibrator([float(x) for v in raw.values() for x in v])
    return {k: np.array([cal(float(x)) for x in v]) for k, v in raw.items()}


def select(
    pool: Pool, spec: TopicSpec, subtopic_vecs: list[np.ndarray], w: Weights, today: date | None = None
) -> list[str]:
    _spine_max, total = DEPTH_BUDGET[spec.depth]
    min_rel = MIN_RELEVANCE_CALIBRATED if pool.calibrate else MIN_RELEVANCE
    chosen: list[str] = []
    covered = np.zeros(len(subtopic_vecs))
    sims = subtopic_sims(pool, subtopic_vecs) if subtopic_vecs else {}

    def take(k: str, reason: str) -> None:
        nonlocal covered
        c = pool.cands[k]
        c.reason = reason
        chosen.append(k)
        if k in sims:
            covered = np.maximum(covered, sims[k])

    from paperpath.pathbuilder.surveys import left_out

    def survey(c: Any) -> bool:  # surveys and theses never compete for slots (see surveys.py)
        return left_out(c.rec)

    for (
        a
    ) in pool.anchors:  # a paper you chose stays, whatever it is; a named landmark that's a survey doesn't
        if "chosen" in pool.cands[a].origin or not survey(pool.cands[a]):
            take(a, "anchor (landmark paper)")
    # foundational: oldest quartile, highest centrality
    years = sorted(c.rec.year for c in pool.cands.values() if c.rec.year)
    q1 = years[len(years) // 4] if years else 0
    old = [
        c
        for c in pool.cands.values()
        if c.rec.year and c.rec.year <= q1 and not survey(c) and c.scores["relevance"] >= min_rel
    ]  # a foundation must still be on topic
    if not any((pool.cands[k].rec.year or 9999) <= q1 for k in chosen) and old:
        f = max(old, key=lambda c: c.scores["centrality"])
        take(f.key, "foundational quota (most central of the oldest quartile)")
    # web finds count: papers reading lists and syllabi recommend, that the database also finds relevant,
    # go in before the greedy fill (up to a third of the path)
    web = sorted(
        (
            c
            for c in pool.cands.values()
            if "web" in c.origin
            and c.key not in chosen
            and c.scores["relevance"] >= min_rel
            and not survey(c)
            and not is_frontier(c, today)
        ),
        key=lambda c: c.score,
        reverse=True,
    )
    for c in web[: max(2, total // 3)]:
        take(c.key, "recommended on the web (reading lists, syllabi) and relevant here")
    # frontier quota: last 18 months, by relevance + citation velocity, only with evidence (recent.py)
    from paperpath.pathbuilder.recent import recent_evidence

    quota = max(1, total // 6)
    frontier = sorted(
        (
            c
            for c in pool.cands.values()
            if is_frontier(c, today)
            and c.key not in chosen
            and c.scores["relevance"] >= min_rel
            and not survey(c)
            and recent_evidence(c, today)
        ),
        key=lambda c: c.scores["frontier"],
        reverse=True,
    )
    for c in frontier[:quota]:
        take(c.key, f"recent paper ({recent_evidence(c, today)})")
    # greedy MMR for the rest
    while len(chosen) < total:
        best, best_val = None, -1e9
        for c in pool.cands.values():
            if c.key in chosen or c.scores["relevance"] < min_rel or is_frontier(c, today) or survey(c):
                continue
            c.scores["coverage"] = round(_coverage_gain(sims.get(c.key), covered), 4)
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
