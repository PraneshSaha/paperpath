"""The question bank (docs/phases/M7.md §7.4): questions and experiment ideas, across all paths.

An item comes from a selection in a pass answer (its quote and the answer's key are kept), from a revealed
open problem, a discussion, the reader, or is typed. M8 extends a path from one; experiments test them (M9a,
M11: several per experiment, several experiments per item); findings answer them (M11).

The stored `status` is only the learner's own mark (open, answered, dropped). Where an item stands, its
`stage`, is derived by `stage()` from that mark, its findings, its experiments and its path (M11 §11.2).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

KINDS = ("question", "experiment")
STATUSES = ("open", "answered", "dropped")
STAGES = ("open", "exploring", "testing", "answered", "dropped")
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
    parent_finding_id: str | None = None,
    annotation_id: str | None = None,
) -> str:
    if kind not in KINDS:
        raise ItemError("An item is a question or an experiment idea.")
    if path_id is not None and c.execute("SELECT 1 FROM paths WHERE id = ?", (path_id,)).fetchone() is None:
        raise ItemError("That path doesn't exist.", 404)
    if (
        parent_finding_id is not None
    ):  # raised by a finding (M11-3): its question's path and papers by default
        par = c.execute(
            "SELECT i.path_id, i.id FROM findings f JOIN research_items i ON i.id = f.item_id WHERE f.id = ?",
            (parent_finding_id,),
        ).fetchone()
        if par is None:
            raise ItemError("That finding doesn't exist.", 404)
        path_id = path_id or par[0]
        paper_ids = [
            *(paper_ids or []),
            *(
                r[0]
                for r in c.execute("SELECT paper_id FROM research_item_papers WHERE item_id = ?", (par[1],))
            ),
        ]
        source_key = source_key or f"fd:{parent_finding_id}"
    iid = f"ri-{uuid.uuid4().hex[:12]}"
    now = _now()
    c.execute(
        "INSERT INTO research_items(id, kind, text, status, path_id, source_paper_id, source_key, source_quote, "
        "parent_finding_id, annotation_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            iid,
            kind,
            _text(text),
            "open",
            path_id,
            source_paper_id,
            source_key,
            (source_quote or "").strip()[:MAX_TEXT] or None,
            parent_finding_id,
            annotation_id,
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
            raise ItemError("Status is open, answered or dropped.")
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
    """Delete an item; a question pin (M13) no other item uses goes with it."""
    from paperpath.services import question_pins

    _item(c, item_id)
    pin = c.execute("SELECT annotation_id FROM research_items WHERE id = ?", (item_id,)).fetchone()[0]
    c.execute("DELETE FROM research_items WHERE id = ?", (item_id,))
    question_pins.drop_unused_pin(c, pin)


def pin_paper(c: sqlite3.Connection, item_id: str) -> int | None:
    """The paper an item's question pin is on (M13), or None."""
    r = c.execute(
        "SELECT a.paper_id FROM research_items i JOIN annotations a ON a.id = i.annotation_id WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    return int(r[0]) if r else None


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


def stage_of(status: str, *, answered: bool, testing: bool, exploring: bool) -> str:
    """Where an item stands; precedence dropped > answered > testing > exploring > open.
    answered: marked by hand, or a finding that answers it. testing: an experiment that isn't removed,
    done or dropped. exploring: a path was extended from it."""
    if status == "dropped":
        return "dropped"
    if status == "answered" or answered:
        return "answered"
    if testing:
        return "testing"
    if exploring:
        return "exploring"
    return "open"


def items(
    c: sqlite3.Connection,
    *,
    stage: str | None = None,
    kind: str | None = None,
    path_id: str | None = None,
    paper_id: int | None = None,
    experiment_id: str | None = None,
    item_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Newest first (by an experiment: in the order put under test), each with its derived `stage`, the
    experiments testing it and its findings (oldest first)."""
    from paperpath.services import findings as fsvc

    where: list[str] = []
    args: list[Any] = []
    order = "i.updated_at DESC"
    if kind:
        where.append("i.kind = ?")
        args.append(kind)
    if path_id:
        where.append("i.path_id = ?")
        args.append(path_id)
    if paper_id is not None:
        where.append(  # linked to the paper, or pinned to a passage of it (M13 §13.1 8)
            "(EXISTS (SELECT 1 FROM research_item_papers x WHERE x.item_id = i.id AND x.paper_id = ?) "
            "OR EXISTS (SELECT 1 FROM annotations a WHERE a.id = i.annotation_id AND a.paper_id = ?))"
        )
        args += [paper_id, paper_id]
    if experiment_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM experiment_items x WHERE x.item_id = i.id AND x.experiment_id = ?)"
        )
        args.append(experiment_id)
        order = "(SELECT x.added_at FROM experiment_items x WHERE x.item_id = i.id AND x.experiment_id = ?), i.rowid"
    if item_ids is not None:
        where.append(f"i.id IN ({','.join('?' * len(item_ids))})")
        args += item_ids
    rows = c.execute(
        "SELECT i.id, i.kind, i.text, i.status, i.notes, i.path_id, pa.title, i.source_paper_id, sp.title, i.source_key, "
        "i.source_quote, i.created_at, i.updated_at, ch.id, ch.title, ch.status, i.parent_finding_id, pf.verdict, pi.id, pi.text, "
        "i.annotation_id, an.page, an.is_orphaned "
        "FROM research_items i "
        "LEFT JOIN paths pa ON pa.id = i.path_id LEFT JOIN papers sp ON sp.id = i.source_paper_id "
        "LEFT JOIN paths ch ON ch.id = i.child_path_id "
        "LEFT JOIN findings pf ON pf.id = i.parent_finding_id LEFT JOIN research_items pi ON pi.id = pf.item_id "
        "LEFT JOIN annotations an ON an.id = i.annotation_id"
        + (f" WHERE {' AND '.join(where)}" if where else "")
        + f" ORDER BY {order}",
        (*args, experiment_id) if experiment_id is not None else args,
    ).fetchall()
    papers: dict[str, list[dict[str, Any]]] = {}
    for iid, pid, title, year in c.execute(
        "SELECT x.item_id, p.id, p.title, p.year FROM research_item_papers x JOIN papers p ON p.id = x.paper_id ORDER BY p.year"
    ):
        papers.setdefault(iid, []).append({"id": pid, "title": title, "year": year})
    exps: dict[str, list[dict[str, str]]] = {}
    for iid, eid, etitle, estatus in c.execute(
        "SELECT x.item_id, e.id, e.title, e.status FROM experiment_items x JOIN experiments e ON e.id = x.experiment_id "
        "WHERE e.deleted_at IS NULL ORDER BY x.added_at, e.created_at"
    ):
        exps.setdefault(iid, []).append({"id": eid, "title": etitle, "status": estatus})
    found = fsvc.by_item(c, [r[0] for r in rows])
    out = []
    for r in rows:
        child = {"id": r[13], "title": r[14], "status": r[15]} if r[13] and r[15] != "failed" else None
        tests = exps.get(r[0], [])
        fs = found.get(r[0], [])
        st = stage_of(
            r[3],
            answered=any(f["answers"] for f in fs),
            testing=any(e["status"] not in ("done", "dropped") for e in tests),
            exploring=child is not None,
        )
        out.append(
            {
                "id": r[0],
                "kind": r[1],
                "text": r[2],
                "status": r[3],
                "stage": st,
                "notes": r[4] or "",
                "path": {"id": r[5], "title": r[6]} if r[5] else None,
                "source": {
                    "paper_id": r[7],
                    "paper_title": r[8],
                    "key": r[9],
                    # a pinned question's page follows its pin, so it stays right after a re-anchor
                    "label": f"Reading, p. {r[21] + 1}"
                    if r[20] and r[21] is not None
                    else source_label(r[9]),
                }
                if (r[7] or r[9])
                else None,
                "quote": r[10],
                "papers": papers.get(r[0], []),
                "created_at": r[11],
                "updated_at": r[12],
                "child": child,  # M8: the path built toward it (a failed build frees the item to try again)
                "experiments": tests,  # M11: every experiment testing it, in the order it was put under test
                "findings": fs,
                # M11-3: the finding it came out of (gone if that finding was deleted)
                "raised_by": {"finding_id": r[16], "verdict": r[17], "item": {"id": r[18], "text": r[19]}}
                if r[16]
                else None,
                # M13: the passage it's pinned to (shared by every question noted there)
                "annotation_id": r[20],
                "page0": r[21] if r[20] else None,
                "pin_orphaned": bool(r[22]) if r[20] else False,
            }
        )
    return [i for i in out if stage is None or i["stage"] == stage]


def describe(it: dict[str, Any]) -> str:
    """A question for an agent's context: its stage, where it came from, the experiments testing it and the
    learner's findings (their verdicts, their words)."""
    lines = [
        f"{'Question' if it['kind'] == 'question' else 'Experiment idea'} {it['id']} ({it['stage']}): {it['text']}"
    ]
    if it["quote"]:
        lines.append(f"Quote it came from: “{it['quote']}”")
    if it["notes"]:
        lines.append(f"Notes: {it['notes']}")
    if it["path"]:
        lines.append(f"From the reading path: {it['path']['title']}")
    for e in it["experiments"]:
        lines.append(f"Tested in experiment {e['id']} “{e['title']}” ({e['status']})")
    for f in it["findings"]:
        cites = f" · cites {', '.join(f'{k}={v}' for k, v in f['metrics'].items())}" if f["metrics"] else ""
        lines.append(f"Finding ({f['verdict']}{', answers it' if f['answers'] else ''}){cites}: {f['body']}")
    return "\n".join(lines)


def item(c: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    """One item with its experiments, findings and discussions (M11 §11.3)."""
    found = items(c, item_ids=[item_id])
    if not found:
        raise ItemError("That item doesn't exist.", 404)
    it = found[0]
    it["discussions"] = [
        {"id": r[0], "title": r[1], "created_at": r[2]}
        for r in c.execute(
            "SELECT id, title, created_at FROM discussions WHERE item_id = ? ORDER BY created_at DESC",
            (item_id,),
        )
    ]
    return it


def source_label(key: str | None) -> str | None:
    """'p3.assumptions' → 'Pass 3'; 'op:…' → 'Open problem'; 'ds:…' → 'Discussion'; 'rd:4' → 'Reading, p. 4';
    'fd:' → 'From a finding'."""
    if not key:
        return None
    if key.startswith("op:"):
        return "Open problem"
    if key.startswith("fd:"):  # raised by a finding (M11-3)
        return "From a finding"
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
