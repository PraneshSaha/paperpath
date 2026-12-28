"""Draft edits (docs/phases/M3.md outcome 4): load a saved path into a pool, change the selection,
re-run ordering and write it back, keeping each paper's notes and tags.

Pool keys here are `p<paper_id>`: the saved candidate pool is the universe; papers added from the
library or by id join it.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import networkx as nx

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.order import Ordered, order
from paperpath.pathbuilder.pipeline import concept_prereq_edges
from paperpath.pathbuilder.pool import Candidate, Pool
from paperpath.pathbuilder.score import is_frontier
from paperpath.pathbuilder.topicspec import TopicSpec
from paperpath.pathbuilder.whynot import reasons


class EditError(Exception):
    """An edit that would break the path, with the reason in a sentence."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def key(pid: int) -> str:
    return f"p{pid}"


def pid_of(k: str) -> int:
    return int(k[1:])


@dataclass
class Draft:
    path_id: str
    status: str
    spec: TopicSpec
    pool: Pool
    selected: list[str]  # current reading order
    nodes: dict[str, dict[str, Any]]  # key → saved node fields (notes, tags, pins)
    concepts: dict[str, Any]
    stages: list[dict[str, Any]]
    ordered: Ordered | None = None
    stage_of: dict[str, int] = field(default_factory=dict)


def load(c: sqlite3.Connection, path_id: str) -> Draft:
    p = c.execute(
        "SELECT pa.status, pa.topic_spec_json, pa.stages_json, pa.source, pa.input_kind, par.title "
        "FROM paths pa LEFT JOIN paths par ON par.id = pa.parent_path_id WHERE pa.id = ?",
        (path_id,),
    ).fetchone()
    if p is None:
        raise EditError("That path doesn't exist.")
    spec = TopicSpec.model_validate({k: v for k, v in json.loads(p[1]).items() if k != "weights"})
    pool = Pool()
    pool.calibrate = p[3] != "s2"
    if p[4] == "expand":  # edits and stage regeneration keep the expansion's rules (M18 §18.2.6)
        pool.mode = "expand"
        pool.skip.parent_title = p[5] or ""
    rows = c.execute(
        "SELECT cp.paper_id, cp.score, cp.score_breakdown_json, cp.reason, pa.title, pa.year, pa.citation_count, "
        "cp.order_json FROM candidate_pool cp JOIN papers pa ON pa.id = cp.paper_id WHERE cp.path_id = ?",
        (path_id,),
    ).fetchall()
    snapshot: dict[int, list[int]] = {}  # the build's own citations (paths built before it: none)
    for pid, score, sb, reason, title, year, cites, meta in rows:
        _add(pool, pid, title, year, cites, score, json.loads(sb) if sb else {}, reason or "")
        if meta:  # family, story focus, survey verdict: so an edit orders the path as the build did
            m = json.loads(meta)
            pool.restore_meta(key(pid), m)
            if isinstance(m.get("cites"), list):
                snapshot[pid] = [int(x) for x in m["cites"]]
    nodes: dict[str, dict[str, Any]] = {}
    sel: list[str] = []
    for r in c.execute(
        "SELECT n.paper_id, n.is_anchor, n.rationale, n.focus_json, n.implementability, n.is_impl_override, "
        "n.dataset_spec_json, n.stage_idx, n.status, pa.title, pa.year, pa.citation_count, n.score_breakdown_json, n.id "
        "FROM path_nodes n JOIN papers pa ON pa.id = n.paper_id WHERE n.path_id = ? ORDER BY n.order_idx",
        (path_id,),
    ):
        k = key(r[0])
        if k not in pool.cands:  # added from the library or by id
            _add(pool, r[0], r[9], r[10], r[11], 0.0, json.loads(r[12]) if r[12] else {}, "added by you")
        if r[1]:
            pool.anchors.append(k)
        nodes[k] = {
            "why": r[2],
            "focus": json.loads(r[3]) if r[3] else {},
            "impl": r[4],
            "impl_override": r[5],
            "dataset": r[6],
            "stage": r[7],
            "status": r[8],
            "id": r[13],
        }
        sel.append(k)
    keys = list(pool.cands)
    ids = [pid_of(k) for k in keys]
    q = ",".join("?" * len(ids)) or "NULL"
    g = nx.DiGraph()
    g.add_nodes_from(keys)
    stored = c.execute(
        f"SELECT citing_id, cited_id FROM citations WHERE citing_id IN ({q}) AND cited_id IN ({q})",
        [*ids, *ids],
    ).fetchall()
    if snapshot:  # order with the links the build had, not every link any build has stored since
        edges: list[tuple[int, int]] = [
            (a, b) for a, bs in snapshot.items() for b in bs if key(b) in pool.cands
        ]
        # papers the build never saw (added by you later) have no snapshot: their links come from the table
        edges += [(a, b) for a, b in stored if a not in snapshot or b not in snapshot]
    else:
        edges = list(stored)
    for a, b in edges:
        g.add_edge(key(a), key(b))
    pool.graph = g
    cp: dict[str, dict[str, list[str]]] = {}
    for pid, name, role in c.execute(
        f"SELECT pc.paper_id, k.name, pc.role FROM paper_concepts pc JOIN concepts k ON k.id = pc.concept_id "
        f"WHERE pc.paper_id IN ({q})",
        ids,
    ):
        cp.setdefault(key(pid), {"introduces": [], "uses": [], "improves": []}).setdefault(role, []).append(
            name
        )
    stages = json.loads(p[2]) if p[2] else []
    return Draft(path_id, p[0], spec, pool, sel, nodes, {"papers": cp, "alias": {}}, stages)


def _add(
    pool: Pool,
    pid: int,
    title: str,
    year: int | None,
    cites: int | None,
    score: float,
    scores: dict[str, Any],
    reason: str,
) -> None:
    k = key(pid)
    c = Candidate(PaperRecord(title=title, year=year, citation_count=cites), fixed_key=k, db_id=pid)
    c.score, c.scores, c.reason = (
        float(score or 0.0),
        {kk: float(v) for kk, v in scores.items() if isinstance(v, int | float)},
        reason,
    )
    pool.cands[k] = c


def require_draft(d: Draft) -> None:
    if d.status != "draft":
        raise EditError("Only a draft can be edited. Rebuild the path to change it.")


def reorder(d: Draft, selected: list[str]) -> Ordered:
    selected = list(dict.fromkeys(k for k in selected if k in d.pool.cands))
    if len(selected) < 2:
        raise EditError("A path needs at least two papers.")
    d.pool.anchors = [a for a in d.pool.anchors if a in selected]
    o = order(d.pool, d.spec, selected, concept_prereq_edges(d.pool, selected, d.concepts))
    d.ordered = o
    st = {k: i for i, s in enumerate(o.stages) for k in s}
    d.stage_of = {k: st.get(k, st.get(o.branches.get(k, ""), 0)) for k in o.order}
    for k in o.order:  # a branch paper the learner moved keeps its stage while it stays valid
        pin = (d.nodes.get(k) or {}).get("focus", {}).get("stage")
        if pin is not None and k not in o.spine and check_move(d, k, int(pin)) is None:
            d.stage_of[k] = int(pin)
    return o


def check_move(d: Draft, k: str, stage: int) -> str | None:
    """Why `k` can't go to `stage` (None if it can)."""
    o = d.ordered
    assert o is not None
    if stage < 0 or stage >= len(o.stages):
        return f"There is no stage {stage + 1}."
    if k in o.spine:
        return "Papers on the spine are placed by what they build on. Move a side paper, or remove this one."
    title = d.pool.cands
    for pre in nx.ancestors(o.dag, k):
        if d.stage_of.get(pre, 0) > stage:
            return (
                f"“{title[k].rec.title}” builds on “{title[pre].rec.title}”, which is in stage "
                f"{d.stage_of[pre] + 1}, so it can't come earlier than that."
            )
    for dep in nx.descendants(o.dag, k):
        if d.stage_of.get(dep, 0) < stage:
            return (
                f"“{title[dep].rec.title}” in stage {d.stage_of[dep] + 1} builds on “{title[k].rec.title}”, "
                "so it can't move later than that."
            )
    return None


def save(
    c: sqlite3.Connection,
    d: Draft,
    today: date | None = None,
    *,
    notes: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Rewrite nodes, edges and the pool's selection flags from `d.ordered`."""
    o = d.ordered
    assert o is not None
    notes = notes or {}
    c.execute("DELETE FROM path_edges WHERE path_id = ?", (d.path_id,))
    c.execute("DELETE FROM path_nodes WHERE path_id = ?", (d.path_id,))
    while len(d.stages) < len(o.stages):
        d.stages.append({"title": f"Stage {len(d.stages) + 1}", "summary": ""})
    d.stages = d.stages[: len(o.stages)]
    # a paper keeps its node id across edits, so the UI's selection survives
    node_id = {k: (d.nodes.get(k) or {}).get("id") or f"pn-{uuid.uuid4().hex[:12]}" for k in o.order}
    for i, k in enumerate(o.order):
        cand = d.pool.cands[k]
        old = {**(d.nodes.get(k) or {}), **notes.get(k, {})}
        stage = d.stage_of.get(k, 0)
        kind = "frontier" if is_frontier(cand) else ("anchor" if k in d.pool.anchors else "paper")
        c.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, stage_title, order_idx, is_on_spine, "
            "is_anchor, branch_of, rationale, focus_json, score_breakdown_json, implementability, is_impl_override, "
            "dataset_spec_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                node_id[k],
                d.path_id,
                pid_of(k),
                kind,
                stage,
                d.stages[stage]["title"] if stage < len(d.stages) else f"Stage {stage + 1}",
                i,
                int(k in o.spine),
                int(k in d.pool.anchors),
                None,
                old.get("why"),
                json.dumps(old.get("focus") or {"reason": cand.reason}),
                json.dumps(cand.scores),
                old.get("impl"),
                int(old.get("impl_override") or 0),
                old.get("dataset"),
                old.get("status") or "locked",
            ),
        )
    c.executemany(
        "UPDATE path_nodes SET branch_of = ? WHERE id = ?",
        [(node_id[p], node_id[k]) for k, p in o.branches.items() if k in node_id and p in node_id],
    )
    edges = [(node_id[a], node_id[b], "spine") for a, b in zip(o.spine, o.spine[1:], strict=False)]
    edges += [
        (node_id[p], node_id[k], "branch") for k, p in o.branches.items() if k in node_id and p in node_id
    ]
    c.executemany(
        "INSERT OR IGNORE INTO path_edges(path_id, src, dst, kind) VALUES (?,?,?,?)",
        [(d.path_id, s, t, kd) for s, t, kd in edges],
    )
    sel = set(o.order)
    why = reasons(d.pool, list(o.order), today)
    c.executemany(
        "UPDATE candidate_pool SET is_selected = ?, reason = ? WHERE path_id = ? AND paper_id = ?",
        [
            (int(k in sel), (cand.reason if k in sel else why.get(k)) or None, d.path_id, pid_of(k))
            for k, cand in d.pool.cands.items()
        ],
    )
    c.execute(
        "UPDATE paths SET stages_json = ?, updated_at = ? WHERE id = ?",
        (json.dumps(d.stages), _now(), d.path_id),
    )
