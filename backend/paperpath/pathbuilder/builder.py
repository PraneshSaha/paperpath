"""Path builder pipeline (M0: steps 2–5 and 7; steps 1, 6, 8 need LLMs and arrive in M3)."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import numpy as np

from paperpath.ingest import resolver
from paperpath.ingest.arxiv import Arxiv
from paperpath.pathbuilder.expand import expand
from paperpath.pathbuilder.order import Ordered, order
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.score import Weights, is_frontier, score_pool
from paperpath.pathbuilder.seeds import resolve_seeds
from paperpath.pathbuilder.select import select
from paperpath.pathbuilder.source import Scholar
from paperpath.pathbuilder.topicspec import TopicSpec


@dataclass
class BuildResult:
    spec: TopicSpec
    pool: Pool
    selected: list[str]
    ordered: Ordered
    timings: dict[str, float] = field(default_factory=dict)
    source: str = "s2"
    path_id: str | None = None

    def summary(self) -> dict[str, Any]:
        """Stable, comparable shape for golden fixtures (keys are S2 or OpenAlex ids)."""
        c = self.pool.cands

        def item(k: str) -> dict[str, Any]:
            r = c[k].rec
            return {"id": k, "title": r.title, "year": r.year}

        return {
            "topic": self.spec.slug,
            "spine": [item(k) for k in self.ordered.spine],
            "branches": [{**item(k), "branch_of": p} for k, p in sorted(self.ordered.branches.items())],
            "stages": [[k for k in st] for st in self.ordered.stages],
            "pool_size": len(c),
        }


async def subtopic_vectors(spec: TopicSpec, scholar: Scholar) -> list[np.ndarray]:
    texts = [f"{sub} {spec.core_query}" for sub in spec.subtopics]
    return [np.asarray(v, dtype=float) for v in await scholar.text_vectors(texts) if len(v)]


async def build(
    spec: TopicSpec,
    scholar: Scholar,
    arxiv: Arxiv | None = None,
    *,
    weights: Weights | None = None,
    today: date | None = None,
    progress: Any = None,
    frontier_months: int = 24,
    pool: Pool | None = None,
) -> BuildResult:
    """Steps 2–5 and 7. `pool` may come pre-seeded with the user's papers (papers / folder input)."""
    w = weights or Weights()
    if not scholar.has_influence:
        w = w.without_influence()
    pool = pool or Pool()
    pool.calibrate = scholar.name != "s2"  # SPECTER2 cosines are already well spread
    t: dict[str, float] = {}

    def step(name: str, t0: float) -> None:
        t[name] = round(time.perf_counter() - t0, 2)
        if progress:
            progress(f"{name}: {t[name]} s — {pool.log[-1] if pool.log else ''}")

    def announce(msg: str) -> None:
        if progress:
            progress(msg)

    t0 = time.perf_counter()
    announce(
        f'finding {len(spec.landmarks)} landmark papers and searching "{spec.core_query}" ({scholar.name})…'
    )
    await resolve_seeds(spec, scholar, arxiv, pool)
    step("seeds", t0)
    t0 = time.perf_counter()
    announce("expanding the citation graph (references and citing papers)…")
    await expand(spec, scholar, pool, frontier_months=frontier_months, today=today)
    step("expand", t0)
    t0 = time.perf_counter()
    announce("scoring and selecting papers…")
    subs = await subtopic_vectors(spec, scholar)
    score_pool(pool, w, today)
    chosen = select(pool, spec, subs, w, today)
    pool.log.append(f"selected {len(chosen)}")
    step("score+select", t0)
    t0 = time.perf_counter()
    ordered = order(pool, spec, chosen)
    pool.log.append(
        f"spine {len(ordered.spine)}, branches {len(ordered.branches)}, stages {len(ordered.stages)}"
    )
    step("order", t0)
    return BuildResult(spec, pool, chosen, ordered, t, source=scholar.name)


def persist(c: sqlite3.Connection, res: BuildResult, *, today: date | None = None) -> str:
    """Write papers, citations, path (draft), candidate_pool, nodes and edges. Caller owns the transaction."""
    pool, o = res.pool, res.ordered
    for cand in pool.cands.values():
        cand.db_id = resolver.upsert(c, cand.rec)
    for citing, cited in pool.graph.edges:
        resolver.add_citation(c, pool.cands[citing].db_id or 0, pool.cands[cited].db_id or 0)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    path_id = f"path-{uuid.uuid4().hex[:12]}"
    c.execute(
        "INSERT INTO paths(id, title, input_kind, input_json, depth, topic_spec_json, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            path_id,
            res.spec.title,
            "topic",
            json.dumps({"topic": res.spec.title}),
            res.spec.depth,
            res.spec.model_dump_json(),
            "draft",
            now,
            now,
        ),
    )
    selected = set(res.selected)
    c.executemany(
        "INSERT INTO candidate_pool(path_id, paper_id, score, score_breakdown_json, is_selected, reason, "
        "order_json) VALUES (?,?,?,?,?,?,?)",
        [
            (
                path_id,
                cand.db_id,
                cand.score,
                json.dumps(cand.scores),
                int(k in selected),
                cand.reason or None,
                json.dumps(pool.order_meta(k)) if pool.order_meta(k) else None,
            )
            for k, cand in pool.cands.items()
        ],
    )
    node_id = {k: f"pn-{uuid.uuid4().hex[:12]}" for k in o.order}
    stage_of = {k: i for i, st in enumerate(o.stages) for k in st}
    for i, k in enumerate(o.order):
        cand = pool.cands[k]
        parent = o.branches.get(k)
        stage = stage_of.get(k, stage_of.get(parent or "", 0))
        kind = "frontier" if is_frontier(cand, today) else ("anchor" if k in pool.anchors else "paper")
        c.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, stage_title, order_idx, is_on_spine, "
            "is_anchor, branch_of, rationale, score_breakdown_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                node_id[k],
                path_id,
                cand.db_id,
                kind,
                stage,
                f"Stage {stage + 1}",
                i,
                int(parent is None),
                int(k in pool.anchors),
                None,
                cand.reason or None,
                json.dumps(cand.scores),
                "locked",
            ),
        )
    # second pass: prelude nodes point at a spine node that comes later in reading order
    c.executemany(
        "UPDATE path_nodes SET branch_of = ? WHERE id = ?",
        [(node_id[p], node_id[k]) for k, p in o.branches.items()],
    )
    edges = [(node_id[a], node_id[b], "spine") for a, b in zip(o.spine, o.spine[1:], strict=False)]
    edges += [(node_id[p], node_id[k], "branch") for k, p in o.branches.items()]
    c.executemany(
        "INSERT INTO path_edges(path_id, src, dst, kind) VALUES (?,?,?,?)",
        [(path_id, s, d, kd) for s, d, kd in edges],
    )
    res.path_id = path_id
    return path_id
