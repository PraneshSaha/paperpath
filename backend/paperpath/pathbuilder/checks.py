"""Automatic quality checks for a built path (M0 W7)."""

from __future__ import annotations

from datetime import date

import networkx as nx

from paperpath.ingest.records import title_norm
from paperpath.pathbuilder.builder import BuildResult
from paperpath.pathbuilder.score import is_frontier
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET


def run_checks(res: BuildResult, today: date | None = None) -> list[tuple[str, bool, str]]:
    o, pool, spec = res.ordered, res.pool, res.spec
    out: list[tuple[str, bool, str]] = []
    spine_titles = [title_norm(pool.cands[k].rec.title) for k in o.spine]

    def pos(t: str) -> int | None:
        tn = title_norm(t)
        return next((i for i, s in enumerate(spine_titles) if s == tn or s.startswith(tn)), None)

    positions = [(t, pos(t)) for t in spec.must_include]
    missing = [t for t, p in positions if p is None]
    in_order = [p for _, p in positions if p is not None] == sorted(p for _, p in positions if p is not None)
    out.append(
        ("must-include papers on the spine", not missing, f"missing: {missing}" if missing else "all present")
    )
    out.append(("must-include papers in order", in_order, ""))
    from paperpath.pathbuilder.recent import recent_evidence
    from paperpath.pathbuilder.select import MIN_RELEVANCE, MIN_RELEVANCE_CALIBRATED
    from paperpath.pathbuilder.surveys import is_survey

    fr = [k for k in res.selected if is_frontier(pool.cands[k], today)]
    cut = MIN_RELEVANCE_CALIBRATED if pool.calibrate else MIN_RELEVANCE
    eligible = [
        c
        for c in pool.cands.values()
        if is_frontier(c, today)
        and c.scores.get("relevance", 0) >= cut
        and not is_survey(c.rec)
        and recent_evidence(c, today)
    ]
    out.append(
        (
            "≥1 frontier paper (last 18 months) when one qualifies",
            bool(fr) or not eligible,
            f"{len(fr)} frontier" if fr else f"none picked; {len(eligible)} qualified",
        )
    )
    spine_max, _ = DEPTH_BUDGET[spec.depth]
    out.append(("spine within depth budget", len(o.spine) <= spine_max, f"{len(o.spine)}/{spine_max}"))
    idx = {k: i for i, k in enumerate(o.order)}
    bad = [(u, v) for u, v in o.dag.edges if idx[u] > idx[v]]
    out.append(("no node depends on a later node", not bad, f"{len(bad)} violations"))
    out.append(("DAG is acyclic", nx.is_directed_acyclic_graph(o.dag), ""))
    return out
