"""Paths: create a build, read a path for the UI, draft edits, finalise (docs/phases/M3.md W3–W4)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from paperpath.pathbuilder.pipeline import BuildOptions


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class PathError(Exception):
    """A request the path can't take (shown to the learner as is)."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def create_path(c: sqlite3.Connection, opts: BuildOptions, *, title: str | None = None) -> str:
    """A `paths` row in status `queued`; the `path_build` job fills it. Titled from the topic unless given."""
    pid = f"path-{uuid.uuid4().hex[:12]}"
    title = (
        title
        or opts.topic.strip()[:120]
        or (
            f"{len(opts.paper_ids) + len(opts.file_ids)} papers"
            if opts.kind == "papers"
            else opts.folder or "New path"
        )
    )
    c.execute(
        "INSERT INTO paths(id, title, input_kind, input_json, depth, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (pid, title, opts.kind, opts.model_dump_json(), opts.depth, "queued", now(), now()),
    )
    return pid


def set_build_job(c: sqlite3.Connection, path_id: str, job_id: str, model_label: str | None) -> None:
    c.execute(
        "UPDATE paths SET build_job_id = ?, model_label = ?, updated_at = ? WHERE id = ?",
        (job_id, model_label, now(), path_id),
    )


def build_steps(c: sqlite3.Connection, path_id: str) -> list[dict[str, Any]]:
    return [
        {"step": s, "idx": i, "status": st, "detail": d or ""}
        for s, i, st, d in c.execute(
            "SELECT step, idx, status, detail FROM path_build_steps WHERE path_id = ? ORDER BY idx",
            (path_id,),
        )
    ]


def _json(s: str | None, default: Any = None) -> Any:
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default


# ---- reading a path -------------------------------------------------------------------------------
def _path_row(c: sqlite3.Connection, path_id: str) -> sqlite3.Row:
    row = c.execute(
        "SELECT id, title, status, input_kind, input_json, depth, topic_spec_json, source, model_label, error, "
        "stages_json, build_job_id, created_at, updated_at, archived_at, require_pass, parent_path_id, extension_kind, op_status, "
        "seed_paper_id "
        "FROM paths WHERE id = ?",
        (path_id,),
    ).fetchone()
    if row is None:
        raise PathError("That path doesn't exist.", 404)
    assert isinstance(row, sqlite3.Row)
    return row


def built_from(kind: str | None, inp: dict[str, Any]) -> str:
    """Where a path came from, as a whole phrase with its verb ("built from topic “…”")."""
    if kind == "expand":  # M18: the lineage line names the paper and the direction
        return "expanded from a paper"
    if kind == "topic" and inp.get("parents"):  # a combine (M8): a topic build with a goal and parents
        return f"built from {len(inp['parents'])} combined paths"  # the lineage line names them
    if kind == "topic":
        return f"built from topic “{inp.get('topic', '')}”"
    if kind == "folder":
        return f"built from folder {inp.get('folder', '')}"
    n = len(inp.get("paper_ids", [])) + len(inp.get("file_ids", []))
    return f"built from {n} paper{'s' if n != 1 else ''}"


def progress(c: sqlite3.Connection, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Each path's node counts (total, done, stages) and its spine statuses in order: two grouped queries
    for any number of paths (the paths list, and a parent's expansions)."""
    out: dict[str, dict[str, Any]] = {i: {"total": 0, "done": 0, "stages": 0, "spine": []} for i in ids}
    if not ids:
        return out
    q = ",".join("?" * len(ids))
    for pid, total, done, stages in c.execute(
        f"SELECT path_id, count(*), coalesce(sum(status = 'done'), 0), count(DISTINCT stage_idx) FROM path_nodes "
        f"WHERE path_id IN ({q}) GROUP BY path_id",
        ids,
    ):
        out[pid].update(total=total, done=done, stages=stages)
    for pid, st in c.execute(
        f"SELECT path_id, status FROM path_nodes WHERE path_id IN ({q}) AND is_on_spine = 1 ORDER BY path_id, order_idx",
        ids,
    ):
        out[pid]["spine"].append(st)
    return out


def expansions(c: sqlite3.Connection, parent_id: str) -> list[dict[str, Any]]:
    """The paths expanded from this path's papers (M18 §18.2.10), oldest first, with their progress."""
    rows = c.execute(
        "SELECT id, title, status, seed_paper_id, json_extract(input_json, '$.direction') FROM paths "
        "WHERE parent_path_id = ? AND extension_kind = 'expand' ORDER BY created_at",
        (parent_id,),
    ).fetchall()
    prog = progress(c, [r[0] for r in rows])
    return [
        {
            "id": r[0],
            "title": r[1],
            "status": r[2],
            "seed_paper_id": r[3],
            "direction": r[4] or "",
            "done": prog[r[0]]["done"],
            "total": prog[r[0]]["total"],
        }
        for r in rows
    ]


NODE_SQL = """
SELECT n.id, n.paper_id, n.kind, n.stage_idx, n.stage_title, n.order_idx, n.is_on_spine, n.is_anchor, n.branch_of,
       n.rationale, n.focus_json, n.score_breakdown_json, n.implementability, n.is_impl_override,
       n.dataset_spec_json, n.status,
       p.title, p.year, p.venue, p.authors_json, p.citation_count, p.arxiv_id, p.doi, p.openalex_id, p.s2_id,
       p.is_in_library, p.abstract
FROM path_nodes n JOIN papers p ON p.id = n.paper_id
WHERE n.path_id = ? ORDER BY n.order_idx
"""


def _authors(s: str | None) -> list[str]:
    a = _json(s, [])
    return [x.get("name", "") if isinstance(x, dict) else str(x) for x in a][:12]


def _source_label(r: sqlite3.Row) -> str:
    if r["arxiv_id"]:
        return f"arXiv:{r['arxiv_id']}"
    if r["doi"]:
        return f"doi:{r['doi']}"
    return f"OpenAlex {r['openalex_id']}" if r["openalex_id"] else ""


def get_path(c: sqlite3.Connection, path_id: str, why_not_n: int = 8) -> dict[str, Any]:
    p = _path_row(c, path_id)
    spec = _json(p["topic_spec_json"], {}) or {}
    nodes = []
    for r in c.execute(NODE_SQL, (path_id,)):
        f = _json(r["focus_json"], {}) or {}
        ds = _json(r["dataset_spec_json"], {}) or {}
        nodes.append(
            {
                "id": r["id"],
                "paper_id": r["paper_id"],
                "kind": r["kind"],
                "stage": r["stage_idx"],
                "stage_title": r["stage_title"],
                "order": r["order_idx"],
                "spine": bool(r["is_on_spine"]),
                "anchor": bool(r["is_anchor"]),
                "branch_of": r["branch_of"],
                "why": r["rationale"] or "",
                "focus": f.get("focus", ""),
                "skip": f.get("skip", ""),
                "bridge": f.get("bridge", ""),
                "reason": f.get("reason", ""),
                "stage_pinned": f.get("stage") is not None,
                "scores": _json(r["score_breakdown_json"], {}) or {},
                "impl": r["implementability"],
                "impl_override": bool(r["is_impl_override"]),
                "dataset": ds.get("dataset", ""),
                "component": ds.get("component", ""),
                "status": r["status"],
                "title": r["title"],
                "year": r["year"],
                "venue": r["venue"],
                "authors": _authors(r["authors_json"]),
                "citations": r["citation_count"],
                "source": _source_label(r),
                "arxiv_id": r["arxiv_id"],
                "in_library": bool(r["is_in_library"]),
            }
        )
    by_paper = {n["paper_id"]: n["id"] for n in nodes}
    pids = list(by_paper)
    grown = expansions(c, path_id)  # M18: the paths expanded from each paper, failed ones listed too
    for n in nodes:
        n["expanded"] = [
            {k: x[k] for k in ("id", "title", "status", "done", "total", "direction")}
            for x in grown
            if x["seed_paper_id"] == n["paper_id"]
        ]
    from paperpath.services import passes  # M7: PaperPath suggests primary papers, the learner decides

    primary = passes.primary_states(c, path_id)
    from paperpath.services import reproduce  # M16: the optional Reproduce goal, counted on its own

    goals = reproduce.statuses(c, pids)
    for n in nodes:
        n["primary"] = primary.get(n["paper_id"], "none")
        n["passes"] = passes.pass_strip(c, n["paper_id"]) if n["primary"] == "primary" else None
        n["reproduce"] = {"status": goals[n["paper_id"]]} if n["paper_id"] in goals else None
    q = ",".join("?" * len(pids)) or "NULL"
    edges = [
        {"src": s, "dst": d, "kind": k}
        for s, d, k in c.execute("SELECT src, dst, kind FROM path_edges WHERE path_id = ?", (path_id,))
    ]
    cites = [
        {"src": by_paper[a], "dst": by_paper[b]}  # citing → cited
        for a, b in c.execute(
            f"SELECT citing_id, cited_id FROM citations WHERE citing_id IN ({q}) AND cited_id IN ({q})",
            [*pids, *pids],
        )
    ]
    concepts: dict[int, dict[str, Any]] = {}
    for cid, name, desc, pid, role in c.execute(
        f"SELECT k.id, k.name, k.description, pc.paper_id, pc.role FROM paper_concepts pc "
        f"JOIN concepts k ON k.id = pc.concept_id WHERE pc.paper_id IN ({q}) ORDER BY k.name",
        pids,
    ):
        e = concepts.setdefault(
            cid, {"id": cid, "name": name, "description": desc or "", "introduced_by": [], "used_by": []}
        )
        (e["introduced_by"] if role == "introduces" else e["used_by"]).append(by_paper[pid])
    cids = list(concepts)
    qc = ",".join("?" * len(cids)) or "NULL"
    concept_edges = [
        {"src": a, "dst": b}
        for a, b in c.execute(
            f"SELECT src, dst FROM concept_edges WHERE kind = 'prereq' AND src IN ({qc}) AND dst IN ({qc})",
            [*cids, *cids],
        )
    ]
    from paperpath.services import mastery as mastery_svc
    from paperpath.services import quiz as quiz_svc

    m = mastery_svc.for_concepts(c, list(concepts))
    for k in concepts.values():
        k["mastery"] = round(m[k["id"]], 3) if k["id"] in m else None
        k["level"] = mastery_svc.level(m.get(k["id"]))
    hints = quiz_svc.unlock_hint(nodes)
    quizzes = {
        r[0]: {"id": r[1], "status": r[2], "score": r[3]}
        for r in c.execute(
            "SELECT z.path_node_id, z.id, z.status, z.score FROM quizzes z JOIN path_nodes n ON n.id = z.path_node_id "
            "WHERE n.path_id = ? ORDER BY z.created_at",
            (path_id,),
        )
    }  # later rows win: each node's latest quiz
    from paperpath.services.carry import best as quiz_best
    from paperpath.services.carry import carried_note

    carried = quiz_best(c, [n["paper_id"] for n in nodes])
    for n in nodes:
        n["unlock_hint"] = hints.get(n["id"])
        n["quiz"] = quizzes.get(n["id"])
        # M8: a quiz taken on another path (or before a rebuild) and not yet retaken here
        n["carried"] = carried_note(carried.get(n["paper_id"])) if n["quiz"] is None else None
    for n in nodes:
        n["introduces"] = [k["id"] for k in concepts.values() if n["id"] in k["introduced_by"]]
        n["builds_on"] = [k["id"] for k in concepts.values() if n["id"] in k["used_by"]]
    why_not = [
        {
            "paper_id": r[0],
            "title": r[1],
            "year": r[2],
            "score": r[3],
            "scores": _json(r[4], {}) or {},
            "reason": r[5] or "",
        }
        for r in c.execute(
            "SELECT cp.paper_id, p.title, p.year, cp.score, cp.score_breakdown_json, cp.reason FROM candidate_pool cp "
            "JOIN papers p ON p.id = cp.paper_id WHERE cp.path_id = ? AND cp.is_selected = 0 "
            "AND coalesce(json_extract(cp.order_json, '$.known'), 0) = 0 "  # read ones are listed apart (M8)
            "ORDER BY cp.score DESC LIMIT ?",
            (path_id, why_not_n),
        )
    ]
    inp = _json(p["input_json"], {}) or {}
    stages = _json(p["stages_json"], []) or []
    n_stages = max([n["stage"] for n in nodes], default=-1) + 1
    stages = [
        stages[i] if i < len(stages) else {"title": f"Stage {i + 1}", "summary": ""} for i in range(n_stages)
    ]
    return {
        "id": p["id"],
        "title": p["title"],
        "status": p["status"],
        "archived": p["archived_at"] is not None,
        "require_pass": None if p["require_pass"] is None else bool(p["require_pass"]),
        "require_pass_effective": quiz_svc.require_pass(c, p["require_pass"]),
        "input_kind": p["input_kind"],
        "built_from": built_from(p["input_kind"], inp),
        "options": inp,
        "depth": p["depth"],
        "source": p["source"],
        "model": p["model_label"],
        "error": p["error"],
        "job_id": p["build_job_id"],
        "created_at": p["created_at"],
        "updated_at": p["updated_at"],
        "topic": {k: spec.get(k) for k in ("core_query", "aliases", "subtopics", "landmarks")},
        "weights": spec.get("weights"),
        "steps": build_steps(c, path_id),
        "stages": stages,
        "nodes": nodes,
        "edges": edges,
        "citations": cites,
        "concepts": list(concepts.values()),
        "concept_edges": concept_edges,
        "why_not": why_not,
        # Extend (M6): where this path came from and the paths built from it
        "parent": _link(c, p["parent_path_id"]),
        "extension_kind": p["extension_kind"],
        "children": [
            {
                "id": r[0],
                "title": r[1],
                "status": r[2],
                "extension_kind": r[3],
                "seed_paper_id": r[4],
                "direction": r[5] or "",
            }
            for r in c.execute(
                "SELECT id, title, status, extension_kind, seed_paper_id, json_extract(input_json, '$.direction') "
                "FROM paths WHERE parent_path_id = ? ORDER BY created_at",
                (path_id,),
            )
        ],
        "expansion": _expansion(c, p, inp),
        "op_status": p["op_status"],
        "regen": regen_status(c, path_id),
        **lineage_m8(c, path_id, inp, {n["paper_id"] for n in nodes}),
    }


def _expansion(c: sqlite3.Connection, p: sqlite3.Row, inp: dict[str, Any]) -> dict[str, Any] | None:
    """An expansion's seed paper (null once removed), direction and topic, and the seed's node on the parent
    (null when the parent or the node is gone): the lineage line links there."""
    if p["input_kind"] != "expand":
        return None
    seed = None
    if p["seed_paper_id"] is not None:
        r = c.execute("SELECT id, title, year FROM papers WHERE id = ?", (p["seed_paper_id"],)).fetchone()
        seed = {"paper_id": r[0], "title": r[1], "year": r[2]} if r else None
    node = (
        c.execute(
            "SELECT id FROM path_nodes WHERE path_id = ? AND paper_id = ?",
            (p["parent_path_id"], p["seed_paper_id"]),
        ).fetchone()
        if p["parent_path_id"] and p["seed_paper_id"] is not None
        else None
    )
    return {
        "seed": seed,
        "direction": inp.get("direction", ""),
        "topic": inp.get("direction_topic") or None,
        "parent_node_id": node[0] if node else None,
    }


def lineage_m8(c: sqlite3.Connection, path_id: str, inp: dict[str, Any], on_path: set[int]) -> dict[str, Any]:
    """M8: the papers you'd read that this path builds on, a combine's parents (a deleted one keeps its
    name, unlinked), the paths this one was combined into, and the question it was built toward."""
    from paperpath.services.carry import known_papers

    ids = [int(x) for x in inp.get("known_ids") or []]
    if inp.get("kind") == "expand":  # M18: only the read papers this path's own lineage holds
        held = {r[0] for r in c.execute("SELECT paper_id FROM candidate_pool WHERE path_id = ?", (path_id,))}
        ids = [i for i in ids if i in held]
    linked = [
        r[0]
        for r in c.execute(
            "SELECT rp.paper_id FROM research_item_papers rp JOIN research_items i ON i.id = rp.item_id "
            "WHERE i.child_path_id = ?",
            (path_id,),
        )
    ]
    # the same reasons the build drawer showed ("linked to the question", "finished · quiz 86%", …)
    if inp.get("kind") == "expand":
        from paperpath.pathbuilder.lineage import read_papers

        why = {k["paper_id"]: k for k in read_papers(c)}
    else:
        why = {k["paper_id"]: k for k in known_papers(c, lineage_parents(c, path_id), linked=linked)}
    rows = {
        r[0]: r
        for r in c.execute(
            f"SELECT id, title, year FROM papers WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids
        )
    }
    known = [
        {
            "paper_id": i,
            "title": rows[i][1],
            "year": rows[i][2],
            "why": why[i]["why"] if i in why else "read",
            "on_path": i in on_path,
        }
        for i in ids
        if i in rows
    ]
    live = {r[0]: r[1] for r in c.execute(
        "SELECT pp.parent_id, pa.title FROM path_parents pp JOIN paths pa ON pa.id = pp.parent_id WHERE pp.path_id = ?",
        (path_id,))}  # fmt: skip
    parents = [
        {
            "id": x.get("id") if x.get("id") in live else None,
            "title": live.get(x.get("id"), x.get("title", "")),
        }
        for x in inp.get("parents") or []
    ]
    combined_into = [
        {"id": r[0], "title": r[1], "status": r[2]}
        for r in c.execute(
            "SELECT pa.id, pa.title, pa.status FROM path_parents pp JOIN paths pa ON pa.id = pp.path_id "
            "WHERE pp.parent_id = ? ORDER BY pa.created_at",
            (path_id,),
        )
    ]
    q = c.execute(
        "SELECT id, text, status FROM research_items WHERE child_path_id = ?", (path_id,)
    ).fetchone()
    return {
        "known": known,
        "parents": parents,
        "combined_into": combined_into,
        "question": {"id": q[0], "text": q[1], "status": q[2]} if q else None,
    }


# what a queued job waits behind, in words (one worker runs one job at a time)
_JOB_WORDS = {
    "path_build": "a path build",
    "path_regenerate_stage": "another stage regeneration",
    "paper_fetch": "a PDF download",
    "quiz_gen": "a quiz",
}
REGEN_SHOWN_FOR = timedelta(minutes=30)  # a finished regeneration's outcome stays on the page this long


def regen_status(c: sqlite3.Connection, path_id: str) -> dict[str, Any] | None:
    """The path's latest stage regeneration, for the page: queued (and what it waits behind), running (and
    its step), or how it ended (the papers it added, or why it failed) within the last half hour. Before
    this a regeneration showed only a toast and then nothing (seen live: it sat queued behind a path build
    and the page gave no sign of it)."""
    r = c.execute(
        "SELECT id, status, stage, payload_json, result_json, error, ended_at FROM jobs "
        "WHERE kind = 'path_regenerate_stage' AND json_extract(payload_json, '$.path_id') = ? "
        "ORDER BY created_at DESC LIMIT 1",
        (path_id,),
    ).fetchone()
    if r is None:
        return None
    jid, status, step, payload, result, error, ended = r
    if status not in ("queued", "running"):
        try:
            if not ended or datetime.now(UTC) - datetime.fromisoformat(ended) > REGEN_SHOWN_FOR:
                return None
        except ValueError:
            return None
    out: dict[str, Any] = {
        "job_id": jid,
        "stage": int((_json(payload, {}) or {}).get("stage", 0)),
        "status": status,
        "step": step or "",
        "error": error or "",
        "added": list((_json(result, {}) or {}).get("added") or []),
        "waiting_for": "",
    }
    if status == "queued":
        busy = c.execute(
            "SELECT kind FROM jobs WHERE status = 'running' ORDER BY started_at LIMIT 1"
        ).fetchone()
        if busy:
            out["waiting_for"] = _JOB_WORDS.get(busy[0], "another task")
    return out


def _link(c: sqlite3.Connection, pid: str | None) -> dict[str, Any] | None:
    if not pid:
        return None
    r = c.execute("SELECT id, title, status FROM paths WHERE id = ?", (pid,)).fetchone()
    return {"id": r[0], "title": r[1], "status": r[2]} if r else None


def list_paths(c: sqlite3.Connection, status: str = "all") -> list[dict[str, Any]]:
    where = {
        "all": "archived_at IS NULL",
        "active": "archived_at IS NULL AND status = 'active'",
        "draft": "archived_at IS NULL AND status IN ('draft', 'building', 'queued', 'failed')",
        "archived": "archived_at IS NOT NULL",
    }.get(status, "archived_at IS NULL")
    out = []
    rows = c.execute(
        f"SELECT id, title, status, input_kind, input_json, created_at, updated_at, archived_at, source "
        f"FROM paths WHERE {where} ORDER BY updated_at DESC LIMIT 200"
    ).fetchall()
    prog = progress(c, [r[0] for r in rows])
    for r in rows:
        g = prog[r[0]]
        out.append(
            {
                "id": r[0],
                "title": r[1],
                "status": r[2],
                "built_from": built_from(r[3], _json(r[4], {}) or {}),
                "created_at": r[5],
                "updated_at": r[6],
                "archived": r[7] is not None,
                "source": r[8],
                "spine": g["spine"],
                "total": g["total"],
                "done": g["done"],
                "stages": g["stages"],
            }
        )
    return out


def counts(c: sqlite3.Connection) -> dict[str, int]:
    r = c.execute(
        "SELECT coalesce(sum(archived_at IS NULL), 0), coalesce(sum(archived_at IS NULL AND status = 'active'), 0), "
        "coalesce(sum(archived_at IS NULL AND status IN ('draft','building','queued','failed')), 0), "
        "coalesce(sum(archived_at IS NOT NULL), 0) FROM paths"
    ).fetchone()
    return {"all": r[0], "active": r[1], "draft": r[2], "archived": r[3]}


def get_concept(c: sqlite3.Connection, concept_id: int) -> dict[str, Any]:
    r = c.execute(
        "SELECT id, name, aliases_json, description FROM concepts WHERE id = ?", (concept_id,)
    ).fetchone()
    if r is None:
        raise PathError("That concept doesn't exist.", 404)
    papers: dict[str, list[dict[str, Any]]] = {"introduces": [], "uses": [], "improves": []}
    for pid, title, year, role in c.execute(
        "SELECT p.id, p.title, p.year, pc.role FROM paper_concepts pc JOIN papers p ON p.id = pc.paper_id "
        "WHERE pc.concept_id = ? ORDER BY p.year, p.title",
        (concept_id,),
    ):
        papers.setdefault(role, []).append({"paper_id": pid, "title": title, "year": year})
    pre = [
        {"id": i, "name": n}
        for i, n in c.execute(
            "SELECT k.id, k.name FROM concept_edges e JOIN concepts k ON k.id = e.src "
            "WHERE e.dst = ? AND e.kind = 'prereq' ORDER BY k.name LIMIT 12",
            (concept_id,),
        )
    ]
    leads = [
        {"id": i, "name": n}
        for i, n in c.execute(
            "SELECT k.id, k.name FROM concept_edges e JOIN concepts k ON k.id = e.dst "
            "WHERE e.src = ? AND e.kind = 'prereq' ORDER BY k.name LIMIT 12",
            (concept_id,),
        )
    ]
    paths = [
        {"id": i, "title": t}
        for i, t in c.execute(
            "SELECT DISTINCT pa.id, pa.title FROM path_nodes n JOIN paths pa ON pa.id = n.path_id "
            "JOIN paper_concepts pc ON pc.paper_id = n.paper_id WHERE pc.concept_id = ? AND pa.archived_at IS NULL",
            (concept_id,),
        )
    ]
    return {
        "id": r[0],
        "name": r[1],
        "aliases": _json(r[2], []) or [],
        "description": r[3] or "",
        "papers": papers,
        "prerequisites": pre,
        "leads_to": leads,
        "paths": paths,
        "mastery": _mastery(c, concept_id),
    }


def _mastery(c: sqlite3.Connection, concept_id: int) -> dict[str, Any] | None:
    from paperpath.services import mastery as mastery_svc

    return mastery_svc.get(c, concept_id)


def find_concept(c: sqlite3.Connection, name: str) -> int | None:
    r = c.execute("SELECT id FROM concepts WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()
    if r:
        return int(r[0])
    for cid, aliases in c.execute(
        "SELECT id, aliases_json FROM concepts WHERE aliases_json LIKE ?", (f"%{name.strip()}%",)
    ):
        if name.strip().lower() in (a.lower() for a in _json(aliases, []) or []):
            return int(cid)
    return None


# ---- draft edits ----------------------------------------------------------------------------------
IMPL = ("full", "partial", "theory")


def _node_key(c: sqlite3.Connection, path_id: str, node_id: str) -> str:
    from paperpath.pathbuilder.draft import key

    r = c.execute(
        "SELECT paper_id FROM path_nodes WHERE id = ? AND path_id = ?", (node_id, path_id)
    ).fetchone()
    if r is None:
        raise PathError("That paper isn't on this path any more.", 404)
    return key(int(r[0]))


def _edit(fn: Any) -> Any:
    """Run a draft edit, turning EditError into a PathError the API shows as is."""
    from paperpath.pathbuilder.draft import EditError

    try:
        return fn()
    except EditError as e:
        raise PathError(str(e)) from None


def remove_node(c: sqlite3.Connection, path_id: str, node_id: str) -> None:
    from paperpath.pathbuilder import draft

    def go() -> None:
        d = draft.load(c, path_id)
        draft.require_draft(d)
        k = _node_key(c, path_id, node_id)
        d.pool.cands[k].reason = "removed by you"
        draft.reorder(d, [x for x in d.selected if x != k])
        draft.save(c, d)
        c.execute(
            "UPDATE candidate_pool SET reason = 'You removed it from the path.' WHERE path_id = ? AND paper_id = ?",
            (path_id, draft.pid_of(k)),
        )

    _edit(go)


def add_paper(c: sqlite3.Connection, path_id: str, paper_id: int) -> str:
    """Add a paper (from the candidate pool, the library, or just resolved by id). Returns its node id."""
    from paperpath.pathbuilder import draft

    def go() -> str:
        d = draft.load(c, path_id)
        draft.require_draft(d)
        k = draft.key(paper_id)
        if k in d.selected:
            raise draft.EditError("That paper is already on the path.")
        unknow(c, path_id, paper_id)  # M8 "Add back": a paper you'd read, put on the path on purpose
        d.pool.known_keys.discard(k)
        d.pool.skip.parent.keys.discard(k)  # M18: a paper an expansion skipped, added back by hand
        if k not in d.pool.cands:
            r = c.execute(
                "SELECT title, year, citation_count FROM papers WHERE id = ?", (paper_id,)
            ).fetchone()
            if r is None:
                raise draft.EditError("That paper isn't in the library or the candidate pool.")
            draft._add(d.pool, paper_id, r[0], r[1], r[2], 0.0, {}, "added by you")
            c.execute(
                "INSERT OR IGNORE INTO candidate_pool(path_id, paper_id, score, score_breakdown_json, is_selected, reason) "
                "VALUES (?,?,?,?,?,?)",
                (path_id, paper_id, 0.0, "{}", 1, "added by you"),
            )
            _link_citations(c, d, paper_id)
        else:
            d.pool.cands[k].reason = "added by you"
        draft.reorder(d, [*d.selected, k])
        draft.save(c, d, notes={k: {"why": "You added this paper.", "focus": {"reason": "added by you"}}})
        return str(
            c.execute(
                "SELECT id FROM path_nodes WHERE path_id = ? AND paper_id = ?", (path_id, paper_id)
            ).fetchone()[0]
        )

    return str(_edit(go))


def _link_citations(c: sqlite3.Connection, d: Any, paper_id: int) -> None:
    from paperpath.pathbuilder.draft import key

    for a, b in c.execute(
        "SELECT citing_id, cited_id FROM citations WHERE citing_id = ? OR cited_id = ?", (paper_id, paper_id)
    ):
        if key(a) in d.pool.cands and key(b) in d.pool.cands:
            d.pool.graph.add_edge(key(a), key(b))


def _can_sit_in(d: Any, k: str, stage: int) -> bool:
    """`k` (on the reordered draft) is in `stage`, or is a side paper that may be moved there."""
    from paperpath.pathbuilder import draft

    if d.stage_of.get(k) == stage:
        return True
    return k not in d.ordered.spine and draft.check_move(d, k, stage) is None


def move_node(c: sqlite3.Connection, path_id: str, node_id: str, stage: int) -> None:
    from paperpath.pathbuilder import draft

    def go() -> None:
        d = draft.load(c, path_id)
        draft.require_draft(d)
        k = _node_key(c, path_id, node_id)
        draft.reorder(d, d.selected)
        why = draft.check_move(d, k, stage)
        if why:
            raise draft.EditError(why)
        d.nodes[k]["focus"] = {**(d.nodes[k].get("focus") or {}), "stage": stage}
        d.stage_of[k] = stage
        draft.save(c, d)

    _edit(go)


def set_impl(c: sqlite3.Connection, path_id: str, node_id: str, impl: str) -> None:
    if impl not in IMPL:
        raise PathError(f"implementability must be one of {', '.join(IMPL)}", 422)
    cur = c.execute(
        "UPDATE path_nodes SET implementability = ?, is_impl_override = 1 WHERE id = ? AND path_id = ?",
        (impl, node_id, path_id),
    )
    if cur.rowcount == 0:
        raise PathError("That paper isn't on this path any more.", 404)
    c.execute("UPDATE paths SET updated_at = ? WHERE id = ?", (now(), path_id))


def finalise(c: sqlite3.Connection, path_id: str) -> list[int]:
    """Draft → active. Stage 1 opens; returns its papers that need their PDF downloaded."""
    p = _path_row(c, path_id)
    if p["status"] != "draft":
        raise PathError("Only a draft can be finalised.")
    c.execute("UPDATE paths SET status = 'active', updated_at = ? WHERE id = ?", (now(), path_id))
    c.execute("UPDATE path_nodes SET status = 'available' WHERE path_id = ? AND stage_idx = 0", (path_id,))
    # M8: a paper whose quiz you passed on any path starts done here (failed: a retest), and what those
    # open up opens too
    from paperpath.services.carry import apply_carry_over
    from paperpath.services.quiz import refresh_unlocks

    later = refresh_unlocks(c, path_id) if apply_carry_over(c, path_id) else []
    from paperpath.services import steps

    steps.reopen_on_path(c, path_id)  # finished papers it makes primary on an active path (M10a)
    from paperpath.services import focus

    focus.reattribute_path(c, path_id)  # their earlier slots get their passes (M15)
    return list(
        dict.fromkeys(
            [
                *later,
                *(
                    r[0]
                    for r in c.execute(
                        "SELECT DISTINCT n.paper_id FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
                        "WHERE n.path_id = ? AND n.stage_idx = 0 AND p.is_in_library = 0 "
                        "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.kind = 'paper_fetch' AND j.status IN ('queued','running') "
                        "AND json_extract(j.payload_json, '$.paper_id') = n.paper_id)",
                        (path_id,),
                    )
                ),
            ]
        )
    )


def unknow(c: sqlite3.Connection, path_id: str, paper_id: int) -> None:
    """Stop treating a paper as already read on this path, so a rebuild or a swap keeps it."""
    row = c.execute("SELECT input_json FROM paths WHERE id = ?", (path_id,)).fetchone()
    inp = _json(row[0] if row else None, {}) or {}
    if paper_id in (inp.get("known_ids") or []):
        inp["known_ids"] = [x for x in inp["known_ids"] if x != paper_id]
        inp["kept_ids"] = list(dict.fromkeys([*(inp.get("kept_ids") or []), paper_id]))[:500]
        c.execute("UPDATE paths SET input_json = ? WHERE id = ?", (json.dumps(inp), path_id))
    c.execute(
        "UPDATE candidate_pool SET order_json = json_remove(order_json, '$.known', '$.skip') "
        "WHERE path_id = ? AND paper_id = ? AND order_json IS NOT NULL",
        (path_id, paper_id),
    )


def update_path(c: sqlite3.Connection, path_id: str, *, title: str | None, archived: bool | None) -> None:
    _path_row(c, path_id)
    if title is not None:
        if not title.strip():
            raise PathError("A path needs a title.", 422)
        c.execute(
            "UPDATE paths SET title = ?, updated_at = ? WHERE id = ?", (title.strip()[:200], now(), path_id)
        )
    if archived is not None:
        c.execute(
            "UPDATE paths SET archived_at = ?, updated_at = ? WHERE id = ?",
            (now() if archived else None, now(), path_id),
        )
        if not archived:
            from paperpath.services import steps

            steps.reopen_on_path(c, path_id)  # its primary papers are gated again (M10a)
            from paperpath.services import focus

            focus.reattribute_path(c, path_id)  # beats while archived stored no pass (M15)


def delete_path(c: sqlite3.Connection, path_id: str) -> None:
    p = _path_row(c, path_id)
    if p["status"] in ("queued", "building"):
        raise PathError("This path is still building. Stop the build first.")
    c.execute("DELETE FROM paths WHERE id = ?", (path_id,))


def retry_path(c: sqlite3.Connection, path_id: str) -> None:
    p = _path_row(c, path_id)
    if p["status"] in ("queued", "building"):
        raise PathError("This path is already building.")
    c.execute(
        "UPDATE paths SET status = 'queued', error = NULL, updated_at = ? WHERE id = ?", (now(), path_id)
    )


def rebuild_fresh(c: sqlite3.Connection, path_id: str) -> None:
    """Rebuild from scratch: forget the saved model results too, and look again at what you've read."""
    retry_path(c, path_id)
    c.execute("DELETE FROM path_build_steps WHERE path_id = ?", (path_id,))
    refresh_known(c, path_id)


def lineage_parents(c: sqlite3.Connection, path_id: str) -> list[str]:
    """The paths this one builds on: a combine's parents, or an extension's one parent."""
    ids = [r[0] for r in c.execute("SELECT parent_id FROM path_parents WHERE path_id = ?", (path_id,))]
    if not ids:
        r = c.execute("SELECT parent_path_id FROM paths WHERE id = ?", (path_id,)).fetchone()
        ids = [r[0]] if r and r[0] else []
    return ids


def refresh_known(c: sqlite3.Connection, path_id: str) -> None:
    """Recompute the papers you've read for a path built onward from others (M8): a fresh rebuild sees
    what you've read since. Paths with no known papers stay as they are."""
    from paperpath.services.carry import known_papers

    p = _path_row(c, path_id)
    inp = _json(p["input_json"], {}) or {}
    if p["input_kind"] == "expand":  # M18: read anywhere, even when nothing was read at the first build
        from paperpath.pathbuilder.lineage import read_papers

        keep = set(inp.get("kept_ids") or [])
        inp["known_ids"] = [k["paper_id"] for k in read_papers(c) if k["paper_id"] not in keep]
        c.execute("UPDATE paths SET input_json = ? WHERE id = ?", (json.dumps(inp), path_id))
        return
    if not inp.get("known_ids"):
        return
    linked = [
        r[0]
        for r in c.execute(
            "SELECT rp.paper_id FROM research_item_papers rp JOIN research_items i ON i.id = rp.item_id "
            "WHERE i.child_path_id = ?",
            (path_id,),
        )
    ]
    anchors = set(inp.get("anchor_ids") or []) | set(inp.get("kept_ids") or [])
    inp["known_ids"] = [k["paper_id"] for k in known_papers(c, lineage_parents(c, path_id), linked=linked)
                        if k["paper_id"] not in anchors][:500]  # fmt: skip
    c.execute("UPDATE paths SET input_json = ? WHERE id = ?", (json.dumps(inp), path_id))


# ---- regenerate a stage (a job: it calls the concept and pedagogy agents) ---------------------------
async def regenerate_stage(db: Any, path_id: str, stage: int, run_agent: Any, n_new: int = 3) -> list[str]:
    from paperpath.agents.deps import Input, PathBuildDeps, TopicCtx
    from paperpath.pathbuilder import draft
    from paperpath.pathbuilder.score import is_frontier
    from paperpath.pathbuilder.select import frontier_gated, pickable
    from paperpath.pathbuilder.store import save_concepts

    with db.read() as c:
        d = draft.load(c, path_id)
        draft.require_draft(d)
        o = draft.reorder(d, d.selected)
        if not 0 <= stage < len(o.stages):
            raise draft.EditError(f"There is no stage {stage + 1}.")
        in_stage = [k for k in o.order if d.stage_of[k] == stage]
        years = [d.pool.cands[k].rec.year or 0 for k in in_stage if d.pool.cands[k].rec.year]
        lo, hi = (min(years) - 1, max(years) + 1) if years else (0, 9999)
        last = stage == len(o.stages) - 1
        inp = (
            _json(c.execute("SELECT input_json FROM paths WHERE id = ?", (path_id,)).fetchone()[0], {}) or {}
        )
        from_year = inp.get("from_year")  # the path's own From year, as in the build
        pool = [
            cand
            for k, cand in d.pool.cands.items()
            if k not in d.selected
            and pickable(d.pool, cand, from_year)  # the build's rule: on topic, no surveys, not too old
            and lo <= (cand.rec.year or 0) <= hi
            and (last or not frontier_gated(d.pool) or not is_frontier(cand))
            and cand.reason not in ("removed by you",)
        ]
        removed = {
            draft.key(r[0])
            for r in c.execute(
                "SELECT paper_id FROM candidate_pool WHERE path_id = ? AND reason = 'You removed it from the path.'",
                (path_id,),
            )
        }
        ranked = [x.key for x in sorted(pool, key=lambda x: x.score, reverse=True) if x.key not in removed]
        # only papers that can be read in this stage: in it already once added, or movable there (the same
        # rule as Move to stage). Picking by the stage's years alone added papers that later stages build on,
        # and they landed in earlier stages (seen in the browser scenario: 1 of 3 reached the stage)
        new: list[str] = []
        for k in ranked[: n_new * 6]:
            if len(new) >= n_new:
                break
            draft.reorder(d, [*d.selected, *new, k])
            if _can_sit_in(d, k, stage):
                new.append(k)
        draft.reorder(d, d.selected)  # back to the path as it is; the papers are added below
        if not new:
            raise draft.EditError(
                f"No more papers in the candidate pool fit stage {stage + 1}. Add one by hand, or rebuild with Deep depth."
            )
        abstracts = {
            draft.key(r[0]): r[1] or ""
            for r in c.execute(
                f"SELECT id, abstract FROM papers WHERE id IN ({','.join('?' * len(new))})",
                [draft.pid_of(k) for k in new],
            )
        }
    topic = TopicCtx(core_query=d.spec.core_query, subtopics=d.spec.subtopics)
    listed = [
        {
            "n": i + 1,
            "title": d.pool.cands[k].rec.title,
            "year": d.pool.cands[k].rec.year,
            "abstract": abstracts.get(k, "")[:900],
        }
        for i, k in enumerate(new)
    ]
    batch = await run_agent(
        "path_concepts", PathBuildDeps(topic=topic, input=Input.model_validate({"papers": listed}))
    )
    tags: dict[str, dict[str, Any]] = {}
    for pc in batch.papers:
        if 1 <= pc.paper <= len(new):
            tags[new[pc.paper - 1]] = pc.model_dump(exclude={"paper"})
    defs = {x.name: x.description for x in batch.concepts}
    d.concepts["papers"].update(
        {k: {r: v[r] for r in ("introduces", "uses", "improves")} for k, v in tags.items()}
    )
    for k in new:
        d.pool.cands[k].reason = f"added when you regenerated stage {stage + 1}"
    o = draft.reorder(d, [*d.selected, *new])
    pinned: set[str] = set()
    moved = True
    while moved:  # side papers go to the stage you asked for, when what they build on allows it. Repeat
        moved = False  # until none moves: one can only follow once another it leads to has (R-FCN after SSD)
        for k in new:
            if d.stage_of[k] != stage and _can_sit_in(d, k, stage):
                d.stage_of[k] = stage
                pinned.add(k)
                moved = True
    in_stage = [k for k in o.order if d.stage_of[k] == stage or k in new]
    cp = d.concepts["papers"]
    listed = [
        {
            "n": i + 1,
            "stage": stage + 1,
            "place": "spine" if k in o.spine else "branch",
            "title": d.pool.cands[k].rec.title,
            "year": d.pool.cands[k].rec.year,
            "introduces": "; ".join(cp.get(k, {}).get("introduces", [])) or "—",
            "uses": "; ".join(cp.get(k, {}).get("uses", [])) or "—",
            "abstract": abstracts.get(k, "")[:500],
        }
        for i, k in enumerate(in_stage)
    ]
    plan = await run_agent(
        "path_pedagogy", PathBuildDeps(topic=topic, input=Input.model_validate({"papers": listed}))
    )
    notes: dict[str, dict[str, Any]] = {}
    for nd in plan.nodes:
        if 1 <= nd.paper <= len(in_stage):
            k = in_stage[nd.paper - 1]
            old = d.nodes.get(k, {}).get("focus") or {}
            notes[k] = {
                "why": nd.why.strip(),
                "focus": {
                    **old,
                    "focus": nd.focus.strip(),
                    "skip": nd.skip.strip(),
                    "reason": d.pool.cands[k].reason,
                    **({"stage": stage} if k in pinned else {}),
                },
            }
    for k, t in tags.items():
        notes.setdefault(k, {})
        notes[k]["impl"] = t["implementability"]
        notes[k]["dataset"] = json.dumps(
            {"dataset": t.get("dataset", ""), "component": t.get("component", "")}
        )
    for st in plan.stages:
        if st.stage == stage + 1 and st.title.strip():
            while len(d.stages) <= stage:
                d.stages.append({"title": f"Stage {len(d.stages) + 1}", "summary": ""})
            d.stages[stage] = {"title": st.title.strip(), "summary": st.summary.strip()}
    async with db.write() as c:
        cur = draft.load(c, path_id)
        if cur.status != "draft" or set(cur.selected) != set(d.selected):
            raise draft.EditError("The path changed while the stage was regenerating. Try again.")
        draft.save(c, d, notes=notes)
        save_concepts(c, {draft.pid_of(k): v for k, v in tags.items()}, {"alias": {}, "defs": defs})
    return [d.pool.cands[k].rec.title for k in new]
