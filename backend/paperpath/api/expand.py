"""Expand a path from one of its papers toward a direction (docs/phases/M18.md §18.2, §18.4).

The drawer reads `context` (database only, at once) and `suggestions` (one OpenAlex `group_by` request), and
asks `preview` as the learner types. `POST /expand` checks the lineage before any path row exists, then
creates the child through `create_child`, which re-runs the checks inside the write.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from paperpath.api.deps import RT
from paperpath.ingest.http import HttpError
from paperpath.pathbuilder import lineage
from paperpath.pathbuilder.pool import Skip
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET

router = APIRouter(tags=["paths"])

UNREACHABLE = (HttpError, httpx.HTTPError, TimeoutError, OSError)


class ExpandIn(BaseModel):
    paper_id: int
    direction: str = Field(min_length=3, max_length=200)
    topic_id: str | None = Field(default=None, pattern=r"^T\d+$")

    @field_validator("direction", mode="before")
    @classmethod
    def _strip(cls, v: Any) -> Any:
        return " ".join(v.split()) if isinstance(v, str) else v


def _norm(direction: str) -> str:
    return " ".join(direction.split()).casefold()


# ---- the checks, shared by the routes and the recheck inside the write -----------------------------
def _parent(c: sqlite3.Connection, path_id: str) -> sqlite3.Row:
    p = c.execute(
        "SELECT id, title, status, depth, source, input_json FROM paths WHERE id = ?", (path_id,)
    ).fetchone()
    if p is None:
        raise HTTPException(404, "That path doesn't exist.")
    if p["status"] != "active":
        raise HTTPException(409, "Finalise the path first.")
    assert isinstance(p, sqlite3.Row)
    return p


def _node(c: sqlite3.Connection, path_id: str, paper_id: int) -> None:
    if not c.execute(
        "SELECT 1 FROM path_nodes WHERE path_id = ? AND paper_id = ?", (path_id, paper_id)
    ).fetchone():
        raise HTTPException(404, "That paper isn't on this path.")


def _duplicate(c: sqlite3.Connection, path_id: str, paper_id: int, direction: str) -> None:
    """The same seed toward the same direction while that child exists and hasn't failed: refused."""
    for title, d in c.execute(
        "SELECT title, json_extract(input_json, '$.direction') FROM paths WHERE parent_path_id = ? "
        "AND extension_kind = 'expand' AND seed_paper_id = ? AND status != 'failed'",
        (path_id, paper_id),
    ):
        if _norm(d or "") == _norm(direction):
            raise HTTPException(409, f"There's already a path from this paper toward that: {title}.")


def _check(c: sqlite3.Connection, path_id: str, paper_id: int, direction: str | None = None) -> sqlite3.Row:
    p = _parent(c, path_id)
    _node(c, path_id, paper_id)
    if direction is not None:
        _duplicate(c, path_id, paper_id, direction)
    return p


def _available(rt: Any) -> None:
    from paperpath.api.paths import _availability

    av = _availability(rt)
    if not av["ok"]:
        raise HTTPException(409, f"The path builder needs an AI model. {av['reason']}")


def _inputs(rt: Any, path_id: str, body: ExpandIn, *, duplicate: bool) -> tuple[sqlite3.Row, Any, Skip]:
    with rt.db.read() as c:
        p = _check(c, path_id, body.paper_id, body.direction if duplicate else None)
        seed = lineage.seed_record(c, body.paper_id)
        if seed is None:
            raise HTTPException(404, "That paper doesn't exist.")
        skip = lineage.skip_sets(c, path_id, body.paper_id)
    return p, seed, skip


async def _walk(
    rt: Any, seed: Any, body: ExpandIn, skip: Skip, budget: lineage.Budget
) -> lineage.LineageHits | None:
    """The walk for a person waiting: always OpenAlex, few retries, the 10 s deadline. None: unreachable."""
    from paperpath.jobs.handlers import answer_sources

    http, scholar, _emb = answer_sources(rt)
    try:
        return await lineage.lineage_hits(
            scholar, seed, body.direction, body.topic_id, skip, budget, deadline=lineage.DEADLINE_S
        )
    except UNREACHABLE:
        return None
    finally:
        await http.aclose()


# ---- routes ---------------------------------------------------------------------------------------
@router.get("/paths/{path_id}/expand/context")
async def context(path_id: str, paper_id: int, rt: RT) -> dict[str, Any]:
    """What the drawer says at once: how many read papers and parent papers are skipped, and the new path's
    title before the direction (database only)."""
    with rt.db.read() as c:
        p = _check(c, path_id, paper_id)
        read = lineage.read_papers(c)
        parent = c.execute(
            "SELECT count(DISTINCT paper_id) FROM path_nodes WHERE path_id = ? AND paper_id != ?",
            (path_id, paper_id),
        ).fetchone()[0]
        seed = lineage.seed_record(c, paper_id)
    return {
        "read_total": len(read),
        "parent_total": parent,
        "depth": p["depth"],
        "parent_title": p["title"],
        "seed_short": lineage.seed_short(seed.title, seed.abstract) if seed else "",
    }


@router.get("/paths/{path_id}/expand/suggestions")
async def suggestions(path_id: str, paper_id: int, rt: RT) -> dict[str, Any]:
    """The most common OpenAlex topics among the papers citing this one (one request, no AI). Always 200."""
    from paperpath.ingest.openalex import oa_id_of
    from paperpath.jobs.handlers import answer_sources

    with rt.db.read() as c:
        p = _check(c, path_id, paper_id)
        seed = lineage.seed_record(c, paper_id)
    out: dict[str, Any] = {"state": "ok", "citing_total": 0, "topics": []}
    if p["source"] == "s2" or seed is None:  # S2's fields are too broad to suggest from
        return {**out, "state": "s2" if p["source"] == "s2" else "unknown"}
    http, scholar, _emb = answer_sources(rt)
    try:
        oa_id = await oa_id_of(scholar.oa, seed)
        if not oa_id:
            return {**out, "state": "unknown"}
        total, topics = await scholar.oa.group_topics(oa_id, 6)
    except UNREACHABLE:
        return {**out, "state": "unreachable"}
    finally:
        await http.aclose()
    if not total:
        return {**out, "state": "none"}
    return {"state": "ok", "citing_total": total, "topics": topics}


@router.post("/paths/{path_id}/expand/preview")
async def preview(path_id: str, body: ExpandIn, rt: RT) -> dict[str, Any]:
    """How many new papers the lineage has toward the direction, up to the depth's budget."""
    p, seed, skip = _inputs(rt, path_id, body, duplicate=False)
    total = DEPTH_BUDGET.get(p["depth"] or "standard", DEPTH_BUDGET["standard"])[1]
    hits = await _walk(rt, seed, body, skip, lineage.preview_budget(total))
    if hits is None:
        return {"checked": False, "new": 0, "read": 0, "on_parent": 0, "complete": False, "short": False}
    return {
        "checked": True,
        "new": hits.new,
        "read": hits.read,
        "on_parent": hits.on_parent,
        "complete": hits.complete,
        "short": hits.complete and hits.new < total,
    }


Reason = Literal["none", "all_skipped", "one"]

REFUSED: dict[Reason, str] = {
    "none": "No new papers citing this one (2 steps) match that direction. Try a broader one, or a suggestion.",
    "all_skipped": "Every paper citing this one (2 steps) that matches that direction is one you've read or "
    "already on this path. Try another direction.",
    "one": "Only one new paper citing this one (2 steps) matches that direction, and a path needs two. Try a "
    "broader direction.",
}


@router.post("/paths/{path_id}/expand", status_code=201, response_model=None)
async def expand(path_id: str, body: ExpandIn, rt: RT) -> dict[str, Any] | JSONResponse:
    """A child path from this paper toward the direction. Checked against the lineage first: too few new
    papers is a 409 with `reason`, and no path row is made. Unreachable or slow: built unchecked."""
    from paperpath.api.paths import create_child
    from paperpath.pathbuilder.pipeline import BuildOptions

    _available(rt)
    p, seed, skip = _inputs(rt, path_id, body, duplicate=True)
    hits = await _walk(rt, seed, body, skip, lineage.POST)
    if hits is not None and hits.complete and hits.new < lineage.LINEAGE_MIN:
        reason: Reason = "one" if hits.new == 1 else "all_skipped" if hits.read + hits.on_parent else "none"
        return JSONResponse({"detail": REFUSED[reason], "reason": reason}, status_code=409)
    try:
        inp = json.loads(p["input_json"] or "{}") or {}
    except ValueError:
        inp = {}
    with rt.db.read() as c:
        known = [k["paper_id"] for k in lineage.read_papers(c)]
    abstract = (seed.abstract or "")[:1500]
    opts = BuildOptions(
        kind="expand",
        topic=body.direction,
        direction=body.direction,
        direction_topic=body.topic_id or "",
        depth=p["depth"] or "standard",
        recency=inp.get("recency", "balanced"),
        branches=True,
        known_ids=known,
        context=f"Expanding from this paper of “{p['title']}”: {seed.title} ({seed.year or 'n.d.'}). {abstract}",
    )
    title = lineage.title_for(seed.title, seed.abstract, body.direction)

    def recheck(c: sqlite3.Connection) -> None:  # the parent, the node and no twin, again in the write
        _check(c, path_id, body.paper_id, body.direction)

    pid, jid = await create_child(
        rt, path_id, opts, "expand", title=title, seed_paper_id=body.paper_id, recheck=recheck
    )
    return {"id": pid, "job_id": jid, "title": title, "checked": hits is not None}
