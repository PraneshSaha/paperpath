"""Why a candidate wasn't selected, in one plain sentence (the path page's "Why weren't these included?")."""

from __future__ import annotations

from datetime import date

from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.pool import Candidate, Pool
from paperpath.pathbuilder.score import is_frontier
from paperpath.pathbuilder.select import relevance_cut

NEAR_DUPLICATE = 0.92
KNOWN = "You've read this already: the path builds on it instead of repeating it."


def reason(c: Candidate, pool: Pool, selected: list[str], today: date | None = None) -> str:
    if pool.is_known(c.key):
        return KNOWN
    rel = c.scores.get("relevance", 0.0)
    cut = relevance_cut(pool)
    if rel < cut:
        return f"Less related to this topic: relevance {rel:.2f}, below the {cut:.2f} cut-off."
    if is_frontier(c, today):
        return (
            "A recent paper; the frontier slots went to papers with higher relevance and citation velocity."
        )
    near, nk = max(
        (
            (cos(c.vec, pool.cands[k].vec), k)
            for k in selected
            if c.vec is not None and pool.cands[k].vec is not None
        ),
        default=(0.0, None),
    )
    if nk is not None and near >= NEAR_DUPLICATE:
        return f"Covers much the same ground as “{pool.cands[nk].rec.title}”, which is on the path."
    low = min((pool.cands[k].score for k in selected), default=0.0)
    cov = c.scores.get("coverage", 0.0)
    extra = f"; it would add little new coverage (+{cov:.2f})" if cov < 0.05 else ""
    return (
        f"The depth budget was full: it scored {c.score:.2f}, below the last paper picked ({low:.2f}){extra}."
    )


def reasons(pool: Pool, selected: list[str], today: date | None = None) -> dict[str, str]:
    sel = set(selected)
    return {k: reason(c, pool, selected, today) for k, c in pool.cands.items() if k not in sel}
