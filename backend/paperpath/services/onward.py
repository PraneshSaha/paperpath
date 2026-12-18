"""New paths built onward from what you've read (docs/phases/M8.md §8.2–8.3): toward a question from the
bank, or combining two to four paths toward one goal. Both are ordinary topic builds with `known_ids`
(papers you've read: never repeated) and, for a combine, `anchor_ids` (unfinished primary papers: kept)."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from paperpath.pathbuilder.pipeline import BuildOptions
from paperpath.services import carry
from paperpath.services import paths as psvc

COMBINE_MIN, COMBINE_MAX = 2, 4
MAX_ANCHORS = 8
PARENT_OK = ("active",)  # plus archived actives (archived_at set; status stays active)


class OnwardError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def topic_of(text: str, limit: int = 500) -> str:
    """The build's topic: the question cut at a sentence end within `limit` (the full text goes as context)."""
    t = " ".join(text.split())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    m = list(re.finditer(r"[.?!](\s|$)", cut))
    return (cut[: m[-1].end()] if m and m[-1].end() > limit // 3 else cut.rsplit(" ", 1)[0]).strip()


def _item(c: sqlite3.Connection, item_id: str) -> Any:
    r = c.execute(
        "SELECT i.id, i.kind, i.text, i.status, i.path_id, i.source_key, i.source_quote, i.child_path_id, "
        "ch.status AS child_status, ch.title AS child_title FROM research_items i "
        "LEFT JOIN paths ch ON ch.id = i.child_path_id WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if r is None:
        raise OnwardError("That question doesn't exist.", 404)
    return r


def _parent(c: sqlite3.Connection, path_id: str) -> Any:
    p = c.execute(
        "SELECT id, title, status, input_json, depth FROM paths WHERE id = ?", (path_id,)
    ).fetchone()
    if p is None:
        raise OnwardError("That path doesn't exist.", 404)
    if p["status"] not in PARENT_OK:
        raise OnwardError(f"“{p['title']}” isn't finalised yet, so there's nothing read on it to build from.")
    return p


def _linked(c: sqlite3.Connection, item_id: str) -> list[int]:
    return [
        r[0] for r in c.execute("SELECT paper_id FROM research_item_papers WHERE item_id = ?", (item_id,))
    ]


def _op_child(c: sqlite3.Connection, source_key: str | None) -> str | None:
    """An item made from an open problem: the problem's own child path, if it has one."""
    if not source_key or not source_key.startswith("op:"):
        return None
    r = c.execute(
        "SELECT o.child_path_id FROM open_problems o JOIN paths p ON p.id = o.child_path_id "
        "WHERE o.id = ? AND p.status != 'failed'",
        (source_key[3:],),
    ).fetchone()
    return r[0] if r else None


def _live_child(c: sqlite3.Connection, it: sqlite3.Row) -> str | None:
    if it["child_path_id"] and it["child_status"] != "failed":
        return str(it["child_path_id"])
    return _op_child(c, it["source_key"])


def parent_options(c: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
    """Paths you can build onward from: the item's own path first, then paths its papers sit on."""
    it = _item(c, item_id)
    ids = _linked(c, item_id)
    q = ",".join("?" * len(ids)) or "NULL"
    rows = c.execute(
        f"SELECT DISTINCT p.id, p.title, p.updated_at FROM paths p LEFT JOIN path_nodes n ON n.path_id = p.id "
        f"WHERE p.status = 'active' AND (p.id = ? OR n.paper_id IN ({q})) ORDER BY p.updated_at DESC",
        [it["path_id"], *ids],
    ).fetchall()
    out = [{"id": r[0], "title": r[1]} for r in rows]
    out.sort(key=lambda x: x["id"] != it["path_id"])
    return out


def question_preview(c: sqlite3.Connection, item_id: str, parent_id: str | None) -> dict[str, Any]:
    it = _item(c, item_id)
    opts = parent_options(c, item_id)
    if parent_id == "":
        parent_id = None
    elif parent_id is None and opts:
        parent_id = opts[0]["id"]
    if parent_id is not None:
        _parent(c, parent_id)
    child = _live_child(c, it)
    return {
        "item": {"id": it["id"], "kind": it["kind"], "text": it["text"], "status": it["status"]},
        "parents": opts,
        "parent_id": parent_id,
        "known": carry.known_papers(c, [parent_id] if parent_id else [], linked=_linked(c, item_id)),
        "child": _link(c, child),
    }


def _link(c: sqlite3.Connection, path_id: str | None) -> dict[str, Any] | None:
    if not path_id:
        return None
    r = c.execute("SELECT id, title, status FROM paths WHERE id = ?", (path_id,)).fetchone()
    return {"id": r[0], "title": r[1], "status": r[2]} if r else None


def _depth(depth: str | None, parent: sqlite3.Row | None) -> str:
    return depth or (parent["depth"] if parent is not None and parent["depth"] else "standard")


def extend_from_question(
    c: sqlite3.Connection, item_id: str, parent_id: str | None, known_ids: list[int], depth: str | None
) -> str:
    """A new path toward the question. Returns its id (queued; the caller enqueues the build)."""
    it = _item(c, item_id)
    if (child := _live_child(c, it)) is not None:
        raise OnwardError(
            f"There's already a path for this question: {(_link(c, child) or {}).get('title', child)}."
        )
    parent = _parent(c, parent_id) if parent_id else None
    pin = json.loads(parent["input_json"] or "{}") if parent is not None else {}
    keep = {k: pin[k] for k in ("recency", "from_year", "keep_foundations") if k in pin}
    context = it["text"] + (
        f"\n\nFrom the learner's notes: “{it['source_quote']}”" if it["source_quote"] else ""
    )
    opts = BuildOptions(
        kind="topic",
        topic=topic_of(it["text"]),
        context=context[:4500],
        depth=_depth(depth, parent),  # type: ignore[arg-type]
        branches=True,
        known_ids=list(dict.fromkeys(known_ids))[:500],
        **keep,
    )
    pid = psvc.create_path(c, opts)
    if parent is not None:
        c.execute(
            "UPDATE paths SET parent_path_id = ?, extension_kind = 'question' WHERE id = ?",
            (parent["id"], pid),
        )
    c.execute(
        "UPDATE research_items SET child_path_id = ?, status = CASE WHEN status = 'open' THEN 'exploring' "
        "ELSE status END, updated_at = ? WHERE id = ?",
        (pid, carry._now(), item_id),
    )
    if it["source_key"] and it["source_key"].startswith("op:"):
        c.execute("UPDATE open_problems SET child_path_id = ? WHERE id = ?", (pid, it["source_key"][3:]))
    return pid


# ---- combine ----------------------------------------------------------------------------------------
def _parents(c: sqlite3.Connection, parent_ids: list[str]) -> list[sqlite3.Row]:
    ids = list(dict.fromkeys(parent_ids))
    if not COMBINE_MIN <= len(ids) <= COMBINE_MAX:
        raise OnwardError(f"Pick {COMBINE_MIN} to {COMBINE_MAX} paths to combine.", 422)
    return [_parent(c, i) for i in ids]


def combine_anchors(c: sqlite3.Connection, parent_ids: list[str]) -> list[dict[str, Any]]:
    """The parents' primary papers you haven't finished (most recently marked first, at most 8)."""
    q = ",".join("?" * len(parent_ids))
    rows = c.execute(
        f"SELECT pp.paper_id, p.title, p.year, max(pp.decided_at) FROM path_primary pp JOIN papers p ON p.id = pp.paper_id "
        f"LEFT JOIN reading_progress rp ON rp.paper_id = pp.paper_id "
        f"WHERE pp.path_id IN ({q}) AND pp.is_primary = 1 AND rp.finished_at IS NULL "
        f"AND NOT EXISTS (SELECT 1 FROM path_nodes n WHERE n.path_id IN ({q}) AND n.paper_id = pp.paper_id "
        f"AND n.status IN ('done','needs_review','retake')) "
        f"GROUP BY pp.paper_id ORDER BY max(pp.decided_at) DESC LIMIT ?",
        [*parent_ids, *parent_ids, MAX_ANCHORS],
    ).fetchall()
    return [{"paper_id": r[0], "title": r[1], "year": r[2], "why": "primary, not finished yet"} for r in rows]


def combine_preview(c: sqlite3.Connection, parent_ids: list[str]) -> dict[str, Any]:
    ps = _parents(c, parent_ids)
    ids = [p["id"] for p in ps]
    anchors = combine_anchors(c, ids)
    a = {x["paper_id"] for x in anchors}
    return {
        "parents": [{"id": p["id"], "title": p["title"]} for p in ps],
        "anchors": anchors,
        "known": [k for k in carry.known_papers(c, ids) if k["paper_id"] not in a],
    }


def combine(
    c: sqlite3.Connection,
    parent_ids: list[str],
    goal: str,
    anchor_ids: list[int],
    known_ids: list[int],
    depth: str | None,
) -> str:
    goal = " ".join(goal.split())
    if not goal:
        raise OnwardError("Say in one sentence what the combined path should lead to.", 422)
    ps = _parents(c, parent_ids)
    ids = [p["id"] for p in ps]
    allowed = {x["paper_id"] for x in combine_anchors(c, ids)}
    anchors = [a for a in dict.fromkeys(anchor_ids) if a in allowed][:MAX_ANCHORS]
    opts = BuildOptions(
        kind="topic",
        topic=topic_of(goal),
        context=goal[:4500],
        depth=depth or "standard",  # type: ignore[arg-type]
        branches=True,
        anchor_ids=anchors,
        known_ids=[k for k in dict.fromkeys(known_ids) if k not in set(anchors)][:500],
        parents=[{"id": p["id"], "title": p["title"]} for p in ps],
    )
    pid = psvc.create_path(c, opts)
    c.executemany("INSERT INTO path_parents(path_id, parent_id) VALUES (?,?)", [(pid, i) for i in ids])
    # the papers kept stay primary on the new path
    c.executemany(
        "INSERT OR IGNORE INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,1,?)",
        [(pid, a, carry._now()) for a in anchors],
    )
    return pid
