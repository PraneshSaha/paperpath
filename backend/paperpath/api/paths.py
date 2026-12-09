"""Read-only path views (M0: enough for the dev Spike B viewer; the full path API lands in M3)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException

from paperpath.api.deps import DB

router = APIRouter(tags=["paths"])


@router.get("/paths")
async def list_paths(db: DB, limit: int = 50) -> list[dict[str, Any]]:
    with db.read() as c:
        cur = c.execute(
            "SELECT id, title, status, depth, created_at, updated_at FROM paths "
            "WHERE archived_at IS NULL ORDER BY updated_at DESC LIMIT ?",
            (min(limit, 200),),
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


@router.get("/paths/{path_id}")
async def get_path(path_id: str, db: DB) -> dict[str, Any]:
    with db.read() as c:
        p = c.execute(
            "SELECT id, title, status, depth, created_at FROM paths WHERE id = ?", (path_id,)
        ).fetchone()
        if p is None:
            raise HTTPException(404, "no such path")
        rows = c.execute(
            "SELECT n.id, n.kind, n.stage_idx, n.stage_title, n.order_idx, n.is_on_spine, n.is_anchor, n.branch_of, "
            "n.rationale, n.score_breakdown_json, n.status, pa.title, pa.year, pa.citation_count, pa.arxiv_id "
            "FROM path_nodes n JOIN papers pa ON pa.id = n.paper_id WHERE n.path_id = ? ORDER BY n.order_idx",
            (path_id,),
        ).fetchall()
    nodes = [
        {
            "id": r[0],
            "kind": r[1],
            "stage_idx": r[2],
            "stage_title": r[3],
            "order_idx": r[4],
            "is_on_spine": bool(r[5]),
            "is_anchor": bool(r[6]),
            "branch_of": r[7],
            "rationale": r[8],
            "scores": json.loads(r[9]) if r[9] else {},
            "status": r[10],
            "title": r[11],
            "year": r[12],
            "citation_count": r[13],
            "arxiv_id": r[14],
        }
        for r in rows
    ]
    return {"id": p[0], "title": p[1], "status": p[2], "depth": p[3], "created_at": p[4], "nodes": nodes}
