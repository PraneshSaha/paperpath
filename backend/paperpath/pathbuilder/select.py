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
AGE_TILT = 0.12  # Classics / Recent: the greedy fill adds up to this for the oldest / newest papers
FOUNDATIONS = {"classics": 2, "balanced": 1, "recent": 1}  # foundational picks (oldest quartile)
STORY_BONUS = 0.15  # a story: papers the method cites, and papers that cite it, rank higher in the fill
EARLIER = 2  # with a From year: at most this many papers from before it (if foundations are kept)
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


def frontier_quota(total: int, recency: str) -> int:
    return {"classics": max(1, total // 8), "recent": max(2, total // 4)}.get(recency, max(1, total // 6))


def relevance_cut(pool: Pool) -> float:
    """The relevance a paper needs to be on topic (local vectors are rescaled per pool, so they have their own cut)."""
    return MIN_RELEVANCE_CALIBRATED if pool.calibrate else MIN_RELEVANCE


def on_topic(pool: Pool, c: Any) -> bool:
    """The one "on topic" rule. An expansion: OpenAlex matched it to the direction in the seed's lineage
    (M18 §18.2.7; embedding relevance still ranks). Otherwise: relevance at or above the cut."""
    if pool.mode == "expand":
        return bool(c.key in pool.direction_hits)
    return bool(c.scores.get("relevance", 0) >= relevance_cut(pool))


def pickable(pool: Pool, c: Any, from_year: int | None = None) -> bool:
    """May be picked for a path automatically: on topic, not a survey or thesis, not before the From year.
    The one rule for the build's selection, the pedagogy pass's swaps and regenerating a stage (each had
    its own copy, and regenerating let surveys and too-old papers in). An expansion adds `lineage.can_pick`:
    never the seed, a paper on the parent path or a paper read anywhere."""
    if pool.mode == "expand":
        from paperpath.pathbuilder.lineage import can_pick

        return (
            on_topic(pool, c)
            and can_pick(c.rec, pool.skip, key=c.key, survey=pool.left_out(c.key))
            and not pool.is_known(c.key)
            and not pool.is_skipped(c.key)
        )
    early = bool(from_year and (c.rec.year or 9999) < from_year)
    return on_topic(pool, c) and not pool.left_out(c.key) and not early and not pool.is_known(c.key)


def frontier_gated(pool: Pool) -> bool:
    """Topic builds keep recent papers to the frontier slots (with evidence) and, under Recent, the oldest
    quartile to the foundations. An expansion has neither cut, so every pickable hit can enter the fill and
    the drawer's count is what the build can pick (M18 §R1 #1)."""
    return pool.mode != "expand"


def select(
    pool: Pool,
    spec: TopicSpec,
    subtopic_vecs: list[np.ndarray],
    w: Weights,
    today: date | None = None,
    *,
    recency: str = "balanced",
    from_year: int | None = None,
    keep_foundations: bool = True,
    around: str | None = None,
) -> list[str]:
    """Recency: Classics takes two foundations, a smaller frontier quota and tilts the fill to older papers;
    Recent the reverse (one foundation, a larger frontier quota, a tilt to newer papers, and no paper from
    the oldest quartile in the fill: those come in only as anchors, the foundation or web picks). A From year
    leaves out everything older, except papers you chose and, if foundations are kept, up to EARLIER of
    the most central earlier ones (named landmarks first). `around` is the method a story is about: what
    it built on and what built on it get STORY_BONUS in the fill."""
    _spine_max, total = DEPTH_BUDGET[spec.depth]
    chosen: list[str] = []
    covered = np.zeros(len(subtopic_vecs))
    sims = subtopic_sims(pool, subtopic_vecs) if subtopic_vecs else {}
    # papers already read (M8): what they cover counts as covered, and a pick close to one is redundant
    known = [k for k in pool.cands if pool.is_known(k)]
    for k in known:
        if k in sims:
            covered = np.maximum(covered, sims[k])

    def take(k: str, reason: str) -> None:
        nonlocal covered
        c = pool.cands[k]
        c.reason = reason
        chosen.append(k)
        if k in sims:
            covered = np.maximum(covered, sims[k])

    def survey(c: Any) -> bool:  # surveys and theses never compete for slots (see surveys.py)
        return pool.left_out(c.key)

    def early(c: Any) -> bool:  # before the From year
        return bool(from_year and (c.rec.year or 9999) < from_year)

    allowed_early = EARLIER if keep_foundations else 0
    # a paper you chose stays, whatever it is; a named landmark that's a survey doesn't; a landmark from
    # before the From year counts against the earlier-papers allowance
    for a in pool.anchors:
        c = pool.cands[a]
        if "chosen" in c.origin:  # a paper you chose wins over one you've read
            take(a, "anchor (a paper you chose)")
        elif pool.is_known(a):
            continue
        elif not survey(c) and not early(c):
            take(a, "anchor (landmark paper)")
    for c in sorted(
        (
            pool.cands[a]
            for a in pool.anchors
            if a not in chosen and early(pool.cands[a]) and not survey(pool.cands[a]) and not pool.is_known(a)
        ),
        key=lambda c: c.scores.get("centrality", 0),
        reverse=True,
    )[:allowed_early]:
        take(c.key, f"anchor (landmark paper, an earlier foundation before {from_year})")
    n_early = sum(1 for k in chosen if early(pool.cands[k]) and "chosen" not in pool.cands[k].origin)
    # foundational: oldest quartile (of the years allowed), highest centrality
    in_range = [c for c in pool.cands.values() if not early(c)]
    years = sorted(c.rec.year for c in (pool.cands.values() if allowed_early else in_range) if c.rec.year)
    q1 = years[len(years) // 4] if years else 0
    old = sorted(
        (
            c
            for c in pool.cands.values()
            if c.rec.year
            and c.rec.year <= q1
            and on_topic(pool, c)
            and not survey(c)
            and not pool.is_known(c.key)
            and not pool.is_skipped(c.key)
            and c.key not in chosen
            and (not early(c) or n_early < allowed_early)
        ),  # a foundation must still be on topic
        key=lambda c: c.scores["centrality"],
        reverse=True,
    )
    want = FOUNDATIONS.get(recency, 1)
    have = sum(1 for k in chosen if (pool.cands[k].rec.year or 9999) <= q1)
    for f in old:
        if have >= want:
            break
        if early(f):
            if n_early >= allowed_early:
                continue
            n_early += 1
        take(f.key, "foundational quota (most central of the oldest quartile)")
        have += 1
    # web finds count: papers reading lists and syllabi recommend, that the database also finds relevant,
    # go in before the greedy fill (up to a third of the path)
    web = sorted(
        (
            c
            for c in pool.cands.values()
            if "web" in c.origin
            and c.key not in chosen
            and pickable(pool, c, from_year)
            and not is_frontier(c, today)
        ),
        key=lambda c: c.score,
        reverse=True,
    )
    for c in web[: max(2, total // 3)]:
        take(c.key, "recommended on the web (reading lists, syllabi) and relevant here")
    # frontier quota: last 18 months, by relevance + citation velocity, only with evidence (recent.py)
    from paperpath.pathbuilder.recent import recent_evidence

    gated = frontier_gated(pool)
    quota = frontier_quota(total, recency) if gated else 0  # an expansion's recent papers go into the fill
    frontier = sorted(
        (
            c
            for c in pool.cands.values()
            if is_frontier(c, today)
            and c.key not in chosen
            and pickable(pool, c, from_year)
            and recent_evidence(c, today)
        ),
        key=lambda c: c.scores["frontier"],
        reverse=True,
    )
    for c in frontier[:quota]:
        take(c.key, f"recent paper ({recent_evidence(c, today)})")
    # greedy MMR for the rest, tilted towards older or newer papers by the Recency choice
    ys = [c.rec.year for c in in_range if c.rec.year]
    lo, hi = (min(ys), max(ys)) if ys else (0, 0)

    near = (
        set(pool.graph.successors(around)) | set(pool.graph.predecessors(around))
        if around and around in pool.graph
        else set()
    )  # graph edges run citing → cited: successors are what it cites, predecessors what cites it

    def tilt(c: Any) -> float:
        if recency == "balanced" or not c.rec.year or hi == lo:
            return 0.0
        newness = float(c.rec.year - lo) / (hi - lo)
        return AGE_TILT * (newness if recency == "recent" else 1.0 - newness)

    while len(chosen) < total:
        best, best_val = None, -1e9
        for c in pool.cands.values():
            if (
                c.key in chosen
                or not pickable(pool, c, from_year)
                or (gated and is_frontier(c, today))
                or (
                    gated and recency == "recent" and (c.rec.year or 9999) <= q1
                )  # older ones only as foundations
            ):
                continue
            c.scores["coverage"] = round(_coverage_gain(sims.get(c.key), covered), 4)
            s = base_score(c, w) + tilt(c) + (STORY_BONUS if c.key in near else 0.0)
            red = max(
                (
                    cos(c.vec, pool.cands[k].vec)
                    for k in (*chosen, *known)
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
