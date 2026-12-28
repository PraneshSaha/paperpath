"""Step 4: scoring (PLAN §5.1). Coverage is filled in during selection."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime

import numpy as np

from paperpath.pathbuilder.graph import calibrator, cos, minmax, pagerank
from paperpath.pathbuilder.pool import Candidate, Pool

FRONTIER_MONTHS = 18


@dataclass(frozen=True)
class Weights:
    relevance: float = 0.35
    citations: float = 0.20
    influence: float = 0.15
    centrality: float = 0.15
    coverage: float = 0.15

    def without_influence(self) -> Weights:
        """Sources without influential-citation counts: spread that weight over the others, in proportion."""
        rest = self.relevance + self.citations + self.centrality + self.coverage
        if rest <= 0:
            return self
        f = (rest + self.influence) / rest
        return Weights(self.relevance * f, self.citations * f, 0.0, self.centrality * f, self.coverage * f)

    @classmethod
    def from_pref(cls, d: dict[str, float] | None) -> Weights:
        return cls(**{k: float(v) for k, v in (d or {}).items() if k in cls.__dataclass_fields__})


def months_since(c: Candidate, today: date | None = None) -> float:
    today = today or datetime.now(UTC).date()
    pd = c.rec.publication_date
    try:
        d = date.fromisoformat(pd[:10]) if pd else date(c.rec.year or today.year, 7, 1)
    except ValueError:
        d = date(c.rec.year or today.year, 7, 1)
    return max(1.0, (today - d).days / 30.44)


def is_frontier(c: Candidate, today: date | None = None) -> bool:
    return months_since(c, today) <= FRONTIER_MONTHS


def _bucket(year: int | None) -> int:
    return (year or 0) // 3  # 3-year buckets: compare a paper with its contemporaries


def _p90(values: list[float]) -> float:
    return float(np.percentile(values, 90)) if values else 0.0


def seed_centroid(pool: Pool) -> np.ndarray | None:
    vecs = [v for s in pool.seeds if (v := pool.cands[s].vec) is not None]
    return np.mean(vecs, axis=0) if vecs else None


def score_pool(
    pool: Pool, w: Weights, today: date | None = None, *, centre: np.ndarray | None = None
) -> None:
    """Relevance is the cosine to `centre`: an expansion's direction (M18 §18.2.7), else the seeds' centroid."""
    centroid = centre if centre is not None else seed_centroid(pool)
    cands = list(pool.cands.values())
    by_bucket: dict[int, list[Candidate]] = {}
    for c in cands:
        by_bucket.setdefault(_bucket(c.rec.year), []).append(c)
    p90c = {b: _p90([math.log1p(x.rec.citation_count or 0) for x in xs]) for b, xs in by_bucket.items()}
    p90i = {
        b: _p90([math.log1p(x.rec.influential_citation_count or 0) for x in xs])
        for b, xs in by_bucket.items()
    }
    central = minmax(pagerank(pool.graph))
    vel = {c.key: (c.rec.citation_count or 0) / months_since(c, today) for c in cands}
    vmax = max(vel.values(), default=0.0) or 1.0
    raw = {c.key: cos(c.vec, centroid) for c in cands if c.vec is not None and centroid is not None}
    cal = calibrator(list(raw.values())) if pool.calibrate else (lambda x: max(0.0, x))
    for c in cands:
        b = _bucket(c.rec.year)
        rel = cal(raw[c.key]) if c.key in raw else 0.0
        cit = min(1.0, math.log1p(c.rec.citation_count or 0) / p90c[b]) if p90c[b] > 0 else 0.0
        inf = min(1.0, math.log1p(c.rec.influential_citation_count or 0) / p90i[b]) if p90i[b] > 0 else 0.0
        c.scores = {
            "relevance": round(rel, 4),
            "citations": round(cit, 4),
            "influence": round(inf, 4),
            "centrality": round(central.get(c.key, 0.0), 4),
            "coverage": 0.0,
            "velocity": round(vel[c.key] / vmax, 4),
        }
        c.scores["frontier"] = round(0.6 * rel + 0.4 * c.scores["velocity"], 4)
        c.score = base_score(c, w)


def base_score(c: Candidate, w: Weights) -> float:
    s = c.scores
    return round(
        w.relevance * s["relevance"]
        + w.citations * s["citations"]
        + w.influence * s["influence"]
        + w.centrality * s["centrality"]
        + w.coverage * s["coverage"],
        4,
    )
