"""The question bank (docs/phases/M7.md §7.4): questions and experiment ideas, across all paths.

An item comes from a selection in a pass answer (its quote and the answer's key are kept), from a revealed
open problem, or is typed. M8 extends a path from one; M9a turns one into an experiment.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

KINDS = ("question", "experiment")
STATUSES = ("open", "exploring", "answered", "dropped")
MAX_TEXT = 4000


class ItemError(Exception):
    def __init__(self, msg: str, status: int = 400) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _text(t: str) -> str:
    t = t.strip()
    if not t:
        raise ItemError("Write the question first.")
    if len(t) > MAX_TEXT:
        raise ItemError(f"Keep it under {MAX_TEXT:,} characters.")
    return t


def create(
    c: sqlite3.Connection,
    *,
    kind: str,
    text: str,
    path_id: str | None = None,
    source_paper_id: int | None = None,
    source_key: str | None = None,
    source_quote: str | None = None,
    paper_ids: list[int] | None = None,
) -> str:
    if kind not in KINDS:
        raise ItemError("An item is a question or an experiment idea.")
    if path_id is not None and c.execute("SELECT 1 FROM paths WHERE id = ?", (path_id,)).fetchone() is None:
        raise ItemError("That path doesn't exist.", 404)
    iid = f"ri-{uuid.uuid4().hex[:12]}"
    now = _now()
    c.execute(
        "INSERT INTO research_items(id, kind, text, status, path_id, source_paper_id, source_key, source_quote, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            iid,
            kind,
            _text(text),
            "open",
            path_id,
            source_paper_id,
            source_key,
            (source_quote or "").strip()[:MAX_TEXT] or None,
            now,
            now,
        ),
    )
    for pid in dict.fromkeys([*(paper_ids or []), *([source_paper_id] if source_paper_id else [])]):
        link_paper(c, iid, pid)
    from paperpath.services import research

    research.tick(c, "uncertainty" if kind == "question" else "next", source="Questions",
                  label=f"{'Question' if kind == 'question' else 'Experiment idea'}: {research.short(text)}",
                  link={"to": "item", "id": iid})  # fmt: skip
    return iid


def _item(c: sqlite3.Connection, item_id: str) -> None:
    if c.execute("SELECT 1 FROM research_items WHERE id = ?", (item_id,)).fetchone() is None:
        raise ItemError("That item doesn't exist.", 404)


def update(
    c: sqlite3.Connection,
    item_id: str,
    *,
    text: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    notes: str | None = None,
) -> None:
    _item(c, item_id)
    sets: dict[str, Any] = {}
    if text is not None:
        sets["text"] = _text(text)
    if status is not None:
        if status not in STATUSES:
            raise ItemError("Status is open, exploring, answered or dropped.")
        sets["status"] = status
    if kind is not None:
        if kind not in KINDS:
            raise ItemError("An item is a question or an experiment idea.")
        sets["kind"] = kind
    if notes is not None:
        sets["notes"] = notes[:20_000]
    if sets:
        sets["updated_at"] = _now()
        c.execute(
            f"UPDATE research_items SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",  # keys are ours
            (*sets.values(), item_id),
        )


def delete(c: sqlite3.Connection, item_id: str) -> None:
    _item(c, item_id)
    c.execute("DELETE FROM research_items WHERE id = ?", (item_id,))


def link_paper(c: sqlite3.Connection, item_id: str, paper_id: int) -> None:
    _item(c, item_id)
    if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
        raise ItemError("That paper doesn't exist.", 404)
    c.execute(
        "INSERT OR IGNORE INTO research_item_papers(item_id, paper_id) VALUES (?,?)", (item_id, paper_id)
    )


def unlink_paper(c: sqlite3.Connection, item_id: str, paper_id: int) -> None:
    _item(c, item_id)
    c.execute("DELETE FROM research_item_papers WHERE item_id = ? AND paper_id = ?", (item_id, paper_id))


def items(
    c: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    path_id: str | None = None,
    paper_id: int | None = None,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if status:
        where.append("i.status = ?")
        args.append(status)
    if kind:
        where.append("i.kind = ?")
        args.append(kind)
    if path_id:
        where.append("i.path_id = ?")
        args.append(path_id)
    if paper_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM research_item_papers x WHERE x.item_id = i.id AND x.paper_id = ?)"
        )
        args.append(paper_id)
    rows = c.execute(
        "SELECT i.id, i.kind, i.text, i.status, i.notes, i.path_id, pa.title, i.source_paper_id, sp.title, i.source_key, "
        "i.source_quote, i.created_at, i.updated_at, ch.id, ch.title, ch.status FROM research_items i "
        "LEFT JOIN paths pa ON pa.id = i.path_id LEFT JOIN papers sp ON sp.id = i.source_paper_id "
        "LEFT JOIN paths ch ON ch.id = i.child_path_id"
        + (f" WHERE {' AND '.join(where)}" if where else "")
        + " ORDER BY i.updated_at DESC",
        args,
    ).fetchall()
    papers: dict[str, list[dict[str, Any]]] = {}
    for iid, pid, title, year in c.execute(
        "SELECT x.item_id, p.id, p.title, p.year FROM research_item_papers x JOIN papers p ON p.id = x.paper_id ORDER BY p.year"
    ):
        papers.setdefault(iid, []).append({"id": pid, "title": title, "year": year})
    exps: dict[str, dict[str, str]] = {}
    for iid, eid, etitle in c.execute(
        "SELECT x.item_id, e.id, e.title FROM experiment_items x JOIN experiments e ON e.id = x.experiment_id "
        "WHERE e.deleted_at IS NULL ORDER BY e.created_at"
    ):
        exps[iid] = {"id": eid, "title": etitle}  # the newest wins
    return [
        {
            "id": r[0],
            "kind": r[1],
            "text": r[2],
            "status": r[3],
            "notes": r[4] or "",
            "path": {"id": r[5], "title": r[6]} if r[5] else None,
            "source": {"paper_id": r[7], "paper_title": r[8], "key": r[9], "label": source_label(r[9])}
            if (r[7] or r[9])
            else None,
            "quote": r[10],
            "papers": papers.get(r[0], []),
            "created_at": r[11],
            "updated_at": r[12],
            # M8: the path built toward it (a failed build frees the item to try again)
            "child": {"id": r[13], "title": r[14], "status": r[15]} if r[13] and r[15] != "failed" else None,
            # M9a: the experiment started from it
            "experiment": exps.get(r[0]),
        }
        for r in rows
    ]


def source_label(key: str | None) -> str | None:
    """'p3.assumptions' → 'Pass 3'; 'op:…' → 'Open problem'; 'ds:…' → 'Discussion'; 'rd:4' → 'Reading, p. 4'."""
    if not key:
        return None
    if key.startswith("op:"):
        return "Open problem"
    if key.startswith("ds:"):  # a turn in a discussion (M10)
        return "Discussion"
    if key.startswith("rd:"):  # noted while reading: rd:<page>
        page = key[3:]
        return f"Reading, p. {page}" if page.isdigit() else "Reading"
    if len(key) > 1 and key[0] == "p" and key[1].isdigit():
        return f"Pass {key[1]}"
    return None


def from_open_problem(c: sqlite3.Connection, problem_id: str) -> str:
    """Send a revealed open problem to the bank (once: a second send returns the same item)."""
    r = c.execute(
        "SELECT path_id, statement, why_hard, sources_json, is_revealed FROM open_problems WHERE id = ?",
        (problem_id,),
    ).fetchone()
    if r is None:
        raise ItemError("That open problem doesn't exist.", 404)
    if not r[4]:
        raise ItemError("Open problems are revealed at the end of the Socratic stage.", 409)
    key = f"op:{problem_id}"
    have = c.execute("SELECT id FROM research_items WHERE source_key = ?", (key,)).fetchone()
    if have:
        return str(have[0])
    papers = [s["paper_id"] for s in json.loads(r[3] or "[]") if s.get("paper_id")]
    return create(
        c, kind="question", text=r[1], path_id=r[0], source_key=key, source_quote=r[2], paper_ids=papers
    )
