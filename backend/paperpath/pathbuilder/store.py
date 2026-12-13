"""Write a built path into the database (draft), with its concepts and the why-not reasons."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

from paperpath.ingest import resolver
from paperpath.pathbuilder.builder import BuildResult
from paperpath.pathbuilder.score import Weights, is_frontier
from paperpath.pathbuilder.whynot import reasons

ROLES = ("introduces", "uses", "improves")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def clear_path_content(c: sqlite3.Connection, path_id: str) -> None:
    for t in ("path_edges", "path_nodes", "candidate_pool"):
        c.execute(f"DELETE FROM {t} WHERE path_id = ?", (path_id,))


def save_draft(
    c: sqlite3.Connection,
    path_id: str,
    res: BuildResult,
    concepts: dict[str, Any],
    plan: dict[str, Any],
    opts: Any,
    today: date | None = None,
    weights: Weights | None = None,
) -> dict[str, str]:
    """Replace the path's content with this build. Returns pool key → node id. Caller owns the transaction."""
    pool, o = res.pool, res.ordered
    for cand in pool.cands.values():
        cand.db_id = resolver.upsert(c, cand.rec)
    for citing, cited in pool.graph.edges:
        resolver.add_citation(c, pool.cands[citing].db_id or 0, pool.cands[cited].db_id or 0)
    clear_path_content(c, path_id)
    w = asdict(weights) if weights else None
    c.execute(
        "UPDATE paths SET title = ?, depth = ?, topic_spec_json = ?, status = 'draft', stages_json = ?, "
        "source = ?, error = NULL, updated_at = ? WHERE id = ?",
        (
            res.spec.title,
            res.spec.depth,
            json.dumps({**res.spec.model_dump(), "weights": w}),
            json.dumps(plan["stages"]),
            res.source,
            _now(),
            path_id,
        ),
    )
    selected = set(o.order)
    why_not = reasons(pool, list(o.order), today)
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
                (cand.reason if k in selected else why_not.get(k)) or None,
                json.dumps(pool.order_meta(k)) if pool.order_meta(k) else None,
            )
            for k, cand in pool.cands.items()
            if cand.db_id
        ],
    )
    node_id = {k: f"pn-{uuid.uuid4().hex[:12]}" for k in o.order}
    st = {k: i for i, s in enumerate(o.stages) for k in s}
    stage_titles = [s.get("title") or f"Stage {i + 1}" for i, s in enumerate(plan["stages"])]
    cp = concepts["papers"]
    for i, k in enumerate(o.order):
        cand = pool.cands[k]
        parent = o.branches.get(k)
        stage = st.get(k, st.get(parent or "", 0))
        note = plan["notes"].get(k, {})
        tags = cp.get(k, {})
        kind = "frontier" if is_frontier(cand, today) else ("anchor" if k in pool.anchors else "paper")
        c.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, stage_title, order_idx, is_on_spine, "
            "is_anchor, branch_of, rationale, focus_json, score_breakdown_json, implementability, is_impl_override, "
            "dataset_spec_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                node_id[k],
                path_id,
                cand.db_id,
                kind,
                stage,
                stage_titles[stage] if stage < len(stage_titles) else f"Stage {stage + 1}",
                i,
                int(parent is None),
                int(k in pool.anchors),
                None,
                note.get("why") or None,
                json.dumps(
                    {
                        "focus": note.get("focus", ""),
                        "skip": note.get("skip", ""),
                        "bridge": plan["bridges"].get(k, ""),
                        "reason": cand.reason,
                    }
                ),
                json.dumps(cand.scores),
                tags.get("implementability"),
                0,
                json.dumps({"dataset": tags.get("dataset", ""), "component": tags.get("component", "")})
                if tags
                else None,
                "locked",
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
        [(path_id, s, d, kd) for s, d, kd in edges],
    )
    by_paper = {pid: cp[k] for k in o.order if k in cp and (pid := pool.cands[k].db_id)}
    save_concepts(c, by_paper, concepts)
    return node_id


def concept_id(c: sqlite3.Connection, name: str, description: str | None) -> int:
    row = c.execute("SELECT id, description FROM concepts WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    if row:
        if description and not row[1]:
            c.execute("UPDATE concepts SET description = ? WHERE id = ?", (description, row[0]))
        return int(row[0])
    cur = c.execute(
        "INSERT INTO concepts(name, aliases_json, description, created_at) VALUES (?,?,?,?)",
        (name, "[]", description, _now()),
    )
    return int(cur.lastrowid or 0)


def save_concepts(
    c: sqlite3.Connection, by_paper: dict[int, dict[str, Any]], concepts: dict[str, Any]
) -> None:
    """paper_concepts for each paper (replacing what an earlier build said), plus concept prerequisite edges
    (a concept a paper uses → a concept it introduces) and merged names as aliases."""
    alias: dict[str, str] = concepts["alias"]
    defs: dict[str, str] = concepts["defs"]
    canon_defs: dict[str, str] = {}
    for n, d in defs.items():
        canon_defs.setdefault(alias.get(n, n), d)
    ids: dict[str, int] = {}

    def cid(name: str) -> int:
        canon = alias.get(name, name).strip()
        if canon not in ids:
            ids[canon] = concept_id(c, canon, canon_defs.get(canon) or defs.get(name))
        return ids[canon]

    for pid, tags in by_paper.items():
        c.execute("DELETE FROM paper_concepts WHERE paper_id = ?", (pid,))
        rows = {(pid, cid(n), role) for role in ROLES for n in tags.get(role, []) if n.strip()}
        c.executemany(
            "INSERT OR IGNORE INTO paper_concepts(paper_id, concept_id, role) VALUES (?,?,?)", sorted(rows)
        )
        intro = {cid(n) for n in tags.get("introduces", []) if n.strip()}
        pre = {cid(n) for n in [*tags.get("uses", []), *tags.get("improves", [])] if n.strip()}
        c.executemany(
            "INSERT OR IGNORE INTO concept_edges(src, dst, kind, weight) VALUES (?,?,?,?)",
            [(u, v, "prereq", 1.0) for u in sorted(pre) for v in sorted(intro) if u != v],
        )
    # merged names become aliases of the canonical concept
    groups: dict[str, set[str]] = {}
    for n, canon in alias.items():
        if n != canon:
            groups.setdefault(canon, set()).add(n)
    for canon, names in groups.items():
        if canon not in ids:
            continue
        row = c.execute("SELECT aliases_json FROM concepts WHERE id = ?", (ids[canon],)).fetchone()
        have = set(json.loads(row[0] or "[]")) if row else set()
        c.execute(
            "UPDATE concepts SET aliases_json = ? WHERE id = ?",
            (json.dumps(sorted(have | names)), ids[canon]),
        )
