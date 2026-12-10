"""Small graph helpers on top of networkx (PageRank via numpy power iteration; scipy isn't a dependency)."""

from __future__ import annotations

from collections.abc import Callable, Hashable

import networkx as nx
import numpy as np


def pagerank(
    g: nx.DiGraph, alpha: float = 0.85, tol: float = 1e-10, max_iter: int = 200
) -> dict[Hashable, float]:
    nodes = list(g.nodes)
    n = len(nodes)
    if n == 0:
        return {}
    idx = {v: i for i, v in enumerate(nodes)}
    out_deg = np.array([g.out_degree(v) for v in nodes], dtype=float)
    src = np.array([idx[u] for u, _ in g.edges], dtype=int)
    dst = np.array([idx[v] for _, v in g.edges], dtype=int)
    r = np.full(n, 1.0 / n)
    for _ in range(max_iter):
        nxt = np.zeros(n)
        if len(src):
            np.add.at(nxt, dst, r[src] / out_deg[src])
        dangling = r[out_deg == 0].sum()
        nxt = alpha * (nxt + dangling / n) + (1 - alpha) / n
        if np.abs(nxt - r).sum() < tol:
            r = nxt
            break
        r = nxt
    return {v: float(r[idx[v]]) for v in nodes}


def minmax(d: dict[Hashable, float]) -> dict[Hashable, float]:
    if not d:
        return {}
    lo, hi = min(d.values()), max(d.values())
    return {k: (v - lo) / (hi - lo) if hi > lo else 0.0 for k, v in d.items()}


def cos(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None:
        return 0.0
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(a @ b / (na * nb)) if na and nb else 0.0


def calibrator(values: list[float], lo_pct: float = 10, hi_pct: float = 99) -> Callable[[float], float]:
    """Map raw cosines onto 0..1 by this pool's own spread (p10 → 0, p99 → 1), clipped."""
    if len(values) < 5:
        return lambda x: max(0.0, x)
    lo, hi = float(np.percentile(values, lo_pct)), float(np.percentile(values, hi_pct))
    if hi - lo < 1e-6:
        return lambda x: max(0.0, x)
    return lambda x: float(min(1.0, max(0.0, (x - lo) / (hi - lo))))
