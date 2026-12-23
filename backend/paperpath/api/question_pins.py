"""Question marks on the page (docs/phases/M13.md §13.3)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from paperpath.api.deps import RT
from paperpath.jobs import queue
from paperpath.services import library as lib
from paperpath.services import prefs
from paperpath.services import question_pins as svc

router = APIRouter(tags=["question-pins"])


@router.get("/papers/{paper_id}/question-pins")
async def list_pins(paper_id: int, rt: RT) -> list[dict[str, Any]]:
    with rt.db.read() as c:
        return svc.groups(c, paper_id)


@router.post("/papers/{paper_id}/question-pins/place")
async def place_old(paper_id: int, rt: RT) -> dict[str, int]:
    """Pin the paper's older reader questions where their quote is found once (run when the reader opens)."""
    with rt.db.read() as c:
        f = lib.current_file(c, paper_id)
        todo = svc.unplaced(c, paper_id, f["sha256"]) if f is not None else []
    # no file, a file that isn't there or isn't parsed yet: nothing is searched, nothing is marked tried
    if f is None or not todo or f["parse_status"] != "parsed" or not Path(f["path"]).is_file():
        return {"placed": 0, "not_found": 0}
    try:
        pages = await asyncio.to_thread(
            svc.load_pages, Path(f["path"]), int(f["page_count"] or 0), svc.wanted_pages(todo)
        )
    except OSError:
        return {"placed": 0, "not_found": 0}
    async with rt.db.write() as c:
        out = svc.place(c, paper_id=paper_id, file=f, todo=todo, pages=pages, now=queue.now())
    if out["placed"]:
        rt.bus.publish("annotations.changed", paper_id=paper_id)
    return out


class MarksIn(BaseModel):
    on: bool


@router.put("/settings/reader/question-marks")
async def put_question_marks(body: MarksIn, rt: RT) -> dict[str, bool]:
    """Show or hide question marks on the page: this one setting only (never the whole reader settings)."""
    async with rt.db.write() as c:
        prefs.put_pref(c, "reader_question_marks", body.on)
    return {"on": body.on}
