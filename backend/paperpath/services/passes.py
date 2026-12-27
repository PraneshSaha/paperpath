"""Primary papers and the five passes (docs/phases/M7.md §7.1–7.2).

- Primary: PaperPath suggests, the learner decides. A suggestion is a topic path's anchor the learner hasn't
  decided on; only an explicit row in path_primary makes a paper primary.
- Pass answers are per paper (the passes are about the paper); only pass 2's dimensions are per path.
- Dimensions are soft-deleted, so removing one never drops an answer.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import yaml

PASSES = (1, 2, 3, 4, 5)
_KEY = re.compile(r"^p[1-5]\.[a-z0-9-]{1,48}$")
MAX_ANSWER = 20_000


class PassError(Exception):
    """`missing` (M16): what a refused Mark done still needs, e.g. ["code"]; the API returns it with the
    message as a structured detail."""

    def __init__(self, msg: str, status: int = 400, missing: list[str] | None = None) -> None:
        super().__init__(msg)
        self.status = status
        self.missing = missing


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@cache
def template() -> list[dict[str, Any]]:
    """The five passes: key, title, hint, questions (pass 2 has `dimensions: true` instead)."""
    data = yaml.safe_load((Path(__file__).parents[1] / "pathbuilder" / "passes_default.yaml").read_text())
    return list(data["passes"])


def _path(c: sqlite3.Connection, path_id: str) -> Any:
    r = c.execute(
        "SELECT id, title, input_kind, dims_status, dims_error FROM paths WHERE id = ?", (path_id,)
    ).fetchone()
    if r is None:
        raise PassError("That path doesn't exist.", 404)
    return r


# ---- primary ------------------------------------------------------------------------------------------
def primary_states(c: sqlite3.Connection, path_id: str) -> dict[int, str]:
    """paper_id → "primary" | "suggested" | "dismissed" | "none", for every paper on the path."""
    p = _path(c, path_id)
    topic = p["input_kind"] == "topic"  # paper and folder paths make every chosen paper an anchor
    decided = {
        r[0]: bool(r[1])
        for r in c.execute("SELECT paper_id, is_primary FROM path_primary WHERE path_id = ?", (path_id,))
    }
    out: dict[int, str] = {}
    for pid, anchor in c.execute(
        "SELECT paper_id, MAX(is_anchor) FROM path_nodes WHERE path_id = ? AND paper_id IS NOT NULL GROUP BY paper_id",
        (path_id,),
    ):
        suggested = topic and bool(anchor)
        if pid in decided:
            out[pid] = "primary" if decided[pid] else ("dismissed" if suggested else "none")
        else:
            out[pid] = "suggested" if suggested else "none"
    return out


def set_primary(c: sqlite3.Connection, path_id: str, paper_id: int, value: bool | None) -> str:
    """Mark (True), unmark or dismiss (False), or clear the learner's choice (None). Returns the new state."""
    _path(c, path_id)
    if (
        c.execute(
            "SELECT 1 FROM path_nodes WHERE path_id = ? AND paper_id = ?", (path_id, paper_id)
        ).fetchone()
        is None
    ):
        raise PassError("That paper isn't on this path.", 404)
    if value is None:
        c.execute("DELETE FROM path_primary WHERE path_id = ? AND paper_id = ?", (path_id, paper_id))
    else:
        c.execute(
            "INSERT INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,?,?) "
            "ON CONFLICT(path_id, paper_id) DO UPDATE SET is_primary = excluded.is_primary, decided_at = excluded.decided_at",
            (path_id, paper_id, int(value), _now()),
        )
        if value:
            from paperpath.services import steps

            steps.reopen_unmet(c, [paper_id])  # a finished paper made primary follows the steps (M10a)
            from paperpath.services import focus

            focus.reattribute(c, [paper_id])  # its earlier slots get their passes (M15)
    return primary_states(c, path_id)[paper_id]


def accept_suggestions(c: sqlite3.Connection, path_id: str) -> list[int]:
    """Mark every current suggestion primary. Returns the papers marked."""
    picked = [pid for pid, st in primary_states(c, path_id).items() if st == "suggested"]
    for pid in picked:
        set_primary(c, path_id, pid, True)
    return picked


def primary_paths(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """The paths this paper is primary on (archived and completed ones too), most recently decided first."""
    return [
        {"id": r[0], "title": r[1]}
        for r in c.execute(
            "SELECT pa.id, pa.title FROM path_primary pp JOIN paths pa ON pa.id = pp.path_id "
            "WHERE pp.paper_id = ? AND pp.is_primary = 1 ORDER BY pp.decided_at DESC",
            (paper_id,),
        )
    ]


def has_primary(c: sqlite3.Connection, path_id: str) -> bool:
    return (
        c.execute("SELECT 1 FROM path_primary WHERE path_id = ? AND is_primary = 1", (path_id,)).fetchone()
        is not None
    )


# ---- pass 2 dimensions --------------------------------------------------------------------------------
def dimensions(c: sqlite3.Connection, path_id: str) -> dict[str, list[dict[str, Any]]]:
    """{"dimensions": live ones in order, "suggestions": proposed-again ones waiting for Keep / Skip}."""
    rows = c.execute(
        "SELECT id, name, question, source, is_suggestion FROM path_dimensions WHERE path_id = ? AND deleted_at IS NULL "
        "ORDER BY order_idx, created_at",
        (path_id,),
    ).fetchall()

    def as_d(r: Any) -> dict[str, Any]:
        return {"id": r[0], "name": r[1], "question": r[2], "source": r[3]}

    return {"dimensions": [as_d(r) for r in rows if not r[4]], "suggestions": [as_d(r) for r in rows if r[4]]}


def _clean(name: str, question: str) -> tuple[str, str]:
    name, question = " ".join(name.split())[:60], " ".join(question.split())[:300]
    if not name:
        raise PassError("A dimension needs a name.")
    return name, question


def _next_order(c: sqlite3.Connection, path_id: str) -> int:
    return int(
        c.execute(
            "SELECT COALESCE(MAX(order_idx), -1) + 1 FROM path_dimensions WHERE path_id = ?", (path_id,)
        ).fetchone()[0]
    )


def add_dimension(
    c: sqlite3.Connection,
    path_id: str,
    name: str,
    question: str,
    *,
    source: str = "learner",
    suggestion: bool = False,
) -> str:
    _path(c, path_id)
    name, question = _clean(name, question)
    did = f"dim-{uuid.uuid4().hex[:10]}"
    c.execute(
        "INSERT INTO path_dimensions(id, path_id, name, question, source, order_idx, is_suggestion, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (did, path_id, name, question, source, _next_order(c, path_id), int(suggestion), _now()),
    )
    return did


def _dim(c: sqlite3.Connection, path_id: str, dim_id: str) -> Any:
    r = c.execute(
        "SELECT id, is_suggestion FROM path_dimensions WHERE id = ? AND path_id = ? AND deleted_at IS NULL",
        (dim_id, path_id),
    ).fetchone()
    if r is None:
        raise PassError("That dimension doesn't exist.", 404)
    return r


def update_dimension(c: sqlite3.Connection, path_id: str, dim_id: str, name: str, question: str) -> None:
    _dim(c, path_id, dim_id)
    name, question = _clean(name, question)
    c.execute("UPDATE path_dimensions SET name = ?, question = ? WHERE id = ?", (name, question, dim_id))


def remove_dimension(c: sqlite3.Connection, path_id: str, dim_id: str) -> None:
    """Soft delete: the learner's answers to it stay (and come back if it's restored)."""
    _dim(c, path_id, dim_id)
    c.execute("UPDATE path_dimensions SET deleted_at = ? WHERE id = ?", (_now(), dim_id))


def keep_suggestion(c: sqlite3.Connection, path_id: str, dim_id: str) -> None:
    if not _dim(c, path_id, dim_id)[1]:
        raise PassError("That dimension isn't a suggestion.")
    c.execute(
        "UPDATE path_dimensions SET is_suggestion = 0, order_idx = ? WHERE id = ?",
        (_next_order(c, path_id), dim_id),
    )


def queue_dimensions(
    c: sqlite3.Connection, path_id: str, *, model: dict[str, Any], more: bool = False
) -> str | None:
    """Queue the proposing job if it's needed: the first time (no dimensions yet) or on "Propose more".

    `model` is the path builder's availability ({"ok", "reason"}). With no model nothing runs, and the
    path says why, so the learner can add dimensions by hand. Returns the job id, if one was queued.
    """
    from paperpath.jobs import queue

    p = _path(c, path_id)
    if p["dims_status"] == "proposing":
        return None
    if not more and (p["dims_status"] in ("ready", "failed") or dimensions(c, path_id)["dimensions"]):
        return None  # proposed once already (a failure is retried with "Propose more")
    if not model.get("ok"):
        c.execute(
            "UPDATE paths SET dims_status = 'no_model', dims_error = ? WHERE id = ?",
            (model.get("reason") or "No AI model is set up.", path_id),
        )
        return None
    jid = queue.enqueue(c, "pass_dimensions", {"path_id": path_id, "more": more})
    c.execute(
        "UPDATE paths SET dims_status = 'proposing', dims_job_id = ?, dims_error = NULL WHERE id = ?",
        (jid, path_id),
    )
    return jid


RunAgent = Callable[[str, Any], Awaitable[Any]]


async def propose(db: Any, path_id: str, run_agent: RunAgent, *, more: bool) -> int:
    """The job's work: ask the agent, add what's new. The first proposal on a path with no dimensions becomes
    its dimensions; anything later is a suggestion beside the learner's own (never replacing them)."""
    from paperpath.agents.deps import Input, PassDimensionsDeps, PathCtx

    with db.read() as c:
        p = _path(c, path_id)
        live = dimensions(c, path_id)
        have = [d["name"] for d in live["dimensions"] + live["suggestions"]]
        papers = [
            {"title": r[0], "year": r[1], "abstract": (r[2] or r[3] or "")[:1200]}
            for r in c.execute(
                "SELECT p.title, p.year, p.abstract, p.tldr FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
                "LEFT JOIN path_primary pp ON pp.path_id = n.path_id AND pp.paper_id = n.paper_id "
                "WHERE n.path_id = ? ORDER BY COALESCE(pp.is_primary, 0) DESC, n.is_anchor DESC, n.is_on_spine DESC, n.order_idx LIMIT 12",
                (path_id,),
            )
        ]
    deps = PassDimensionsDeps(
        path=PathCtx(title=p["title"] or ""),
        input=Input.model_validate({"topic": p["title"] or "", "papers": papers, "existing": have}),
    )
    out = await run_agent("path_pass_dimensions", deps)
    seen = {h.lower() for h in have}
    added = 0
    async with db.write() as c:
        as_suggestion = bool(more or dimensions(c, path_id)["dimensions"])
        for d in out.dimensions:
            if d.name.strip().lower() in seen:
                continue
            seen.add(d.name.strip().lower())
            add_dimension(c, path_id, d.name, d.question, source="agent", suggestion=as_suggestion)
            added += 1
        c.execute("UPDATE paths SET dims_status = 'ready', dims_error = NULL WHERE id = ?", (path_id,))
    return added


# ---- answers and progress -----------------------------------------------------------------------------
def dim_key(dim_id: str) -> str:
    """Pass 2's answer key for a dimension: "p2.dim-…" (dimension ids start with "dim-")."""
    return f"p2.{dim_id}"


def answers(c: sqlite3.Connection, paper_id: int) -> dict[str, str]:
    return {
        r[0]: r[1]
        for r in c.execute("SELECT question_key, text FROM pass_answers WHERE paper_id = ?", (paper_id,))
    }


def save_answer(c: sqlite3.Connection, paper_id: int, key: str, text: str) -> None:
    if not _KEY.match(key):
        raise PassError("That isn't a pass question.")
    if len(text) > MAX_ANSWER:
        raise PassError(f"Answers are limited to {MAX_ANSWER:,} characters.")
    if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
        raise PassError("That paper doesn't exist.", 404)
    if not text.strip():
        c.execute("DELETE FROM pass_answers WHERE paper_id = ? AND question_key = ?", (paper_id, key))
        return
    c.execute(
        "INSERT INTO pass_answers(paper_id, question_key, text, updated_at) VALUES (?,?,?,?) "
        "ON CONFLICT(paper_id, question_key) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
        (paper_id, key, text, _now()),
    )


def done_passes(c: sqlite3.Connection, paper_id: int) -> list[int]:
    return [
        r[0]
        for r in c.execute(
            "SELECT pass_no FROM pass_progress WHERE paper_id = ? ORDER BY pass_no", (paper_id,)
        )
    ]


def needs_code(pass_no: int) -> bool:
    """Whether this pass's Mark done needs code run (the template's `needs_code`, M16)."""
    return bool(template()[pass_no - 1].get("needs_code"))


def code_evidence(c: sqlite3.Connection, home: Path, paper_id: int) -> dict[str, Any]:
    """{ok, experiment_id, at, how}: whether the learner's code ran successfully at least once in an
    experiment linked as this paper's pass 4 (M16 §16.1.5), the earliest time, and which kind it was."""
    from paperpath.services import code_runs

    eids = [
        r[0]
        for r in c.execute(
            "SELECT x.experiment_id FROM experiment_papers x JOIN experiments e ON e.id = x.experiment_id "
            "WHERE x.paper_id = ? AND x.purpose = 'pass4' AND e.deleted_at IS NULL",
            (paper_id,),
        )
    ]
    best: dict[str, Any] = {"ok": False, "experiment_id": None, "at": None, "how": None}
    for eid, ev in code_runs.evidence(c, home, eids).items():
        if ev["ok"] and (best["at"] is None or ev["at"] < best["at"]):
            best = {"ok": True, "experiment_id": eid, "at": ev["at"], "how": ev["how"]}
    return best


CODE_NEEDED = (
    "Pass 4 needs some code: run a cell or the experiment's command at least once in a pass 4 experiment."
)


def set_done(c: sqlite3.Connection, home: Path, paper_id: int, pass_no: int, done: bool) -> None:
    """Mark a pass done or reopen it. On a primary paper, passes go in order and a `needs_code` pass needs
    code run (checked in the caller's write transaction, with the insert, so a racing soft delete of the
    experiment can't let it through). A pass already done stays done: nothing here reopens one."""
    if pass_no not in PASSES:
        raise PassError("Passes are numbered 1 to 5.")
    if done:
        from paperpath.services import steps

        try:
            steps.require_pass_order(c, paper_id, pass_no)  # a primary paper's passes go in order (M10a)
        except steps.StepsError as e:
            raise PassError(str(e), e.status) from None
        if (
            needs_code(pass_no)
            and pass_no not in done_passes(c, paper_id)
            and steps.is_primary(c, paper_id)
            and not code_evidence(c, home, paper_id)["ok"]
        ):
            raise PassError(CODE_NEEDED, 409, missing=["code"])
        c.execute(
            "INSERT OR IGNORE INTO pass_progress(paper_id, pass_no, done_at) VALUES (?,?,?)",
            (paper_id, pass_no, _now()),
        )
    else:
        c.execute("DELETE FROM pass_progress WHERE paper_id = ? AND pass_no = ?", (paper_id, pass_no))


def pass_strip(c: sqlite3.Connection, paper_id: int) -> list[str]:
    """Five states for the dots: done | started | open."""
    done = set(done_passes(c, paper_id))
    started = {int(k[1]) for k in answers(c, paper_id)}
    return ["done" if n in done else "started" if n in started else "open" for n in PASSES]


# ---- one paper's passes -------------------------------------------------------------------------------
def paper_passes(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> dict[str, Any]:
    """Everything the Passes tab and the wide view show. Pass 2 uses `path_id`'s dimensions, or else the
    most recent path the paper is primary on; without a path, pass 2 has no dimensions to answer."""
    paths = primary_paths(c, paper_id)
    if path_id is None and paths:
        path_id = paths[0]["id"]
    path = None
    dims: dict[str, list[dict[str, Any]]] = {"dimensions": [], "suggestions": []}
    if path_id is not None:
        p = _path(c, path_id)
        path = {"id": p["id"], "title": p["title"], "dims_status": p["dims_status"], "dims_error": p["dims_error"],
                "state": primary_states(c, path_id).get(paper_id, "none")}  # fmt: skip
        dims = dimensions(c, path_id)
    row = c.execute("SELECT title FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise PassError("No such paper.", 404)
    return {
        "paper_id": paper_id,
        "title": row["title"],
        "passes": template(),
        "path": path,
        "primary_on": paths,
        **dims,
        "answers": answers(c, paper_id),
        "done": done_passes(c, paper_id),
        "strip": pass_strip(c, paper_id),
    }


def pass_review(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> dict[str, Any]:
    """One pass's questions and the learner's answers: {"title", "path_id", "items": [{key, kind, question,
    answer}]}, in the pass's order. The one source for "Discuss this pass", its score and the score's hash
    (M14 §14.1.4). Pass 2's questions are the path's dimensions (the most recent path the paper is primary on,
    if none given), and `path_id` is the path used (None for other passes). Answers are the learner's text,
    UNTRUSTED: whoever puts them in a prompt passes them through `data_text`. An answer filled by a mechanism
    suggestion (M16 §16.1.9) is marked: unedited → kind "own" with `from_suggestion`; added to → `suggested`
    (the filled text) and `added` (the learner's own part)."""
    if pass_no not in PASSES:
        raise PassError("Passes are numbered 1 to 5.")
    spec = template()[pass_no - 1]
    a = answers(c, paper_id)
    if spec.get("dimensions"):
        if path_id is None:
            paths = primary_paths(c, paper_id)
            path_id = paths[0]["id"] if paths else None
        qs = [
            (dim_key(d["id"]), "paper", f"{d['name']}: {d['question']}" if d["question"] else d["name"])
            for d in (dimensions(c, path_id)["dimensions"] if path_id else [])
        ]
    else:
        path_id = None
        qs = [(f"{spec['key']}.{q['key']}", q.get("kind", "paper"), q["text"]) for q in spec["questions"]]
    from paperpath.services import mechanisms

    filled = mechanisms.filled_texts(c, paper_id)
    return {
        "title": spec["title"],
        "path_id": path_id,
        "items": [
            mechanisms.mark_suggested(
                {"key": k, "kind": kind, "question": t, "answer": a.get(k, "").strip()}, filled.get(k, [])
            )
            for k, kind, t in qs
        ],
    }


def number_items(
    snapshot: list[dict[str, Any]] | None, review: dict[str, Any], *, path_gone: bool = False
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A pass thread's answer numbering (M14 §14.1.8): (snapshot, items).

    The snapshot [{n, key, question}] is append-only: a question added later gets the next n, nothing is
    renumbered, so "answer 2" means the same answer in every turn and every chip. Items carry the CURRENT
    question and answer by key; a question no longer in the pass keeps its stored text and is marked removed
    ("path" when its pass 2 path was deleted)."""
    snap = [dict(s) for s in (snapshot or [])]
    have = {s["key"] for s in snap}
    top = max((int(s["n"]) for s in snap), default=0)
    for it in review["items"]:
        if it["key"] not in have:
            top += 1
            snap.append({"n": top, "key": it["key"], "question": it["question"]})
    cur = {} if path_gone else {it["key"]: it for it in review["items"]}
    items = []
    for s in snap:
        it = cur.get(s["key"])
        items.append(
            {
                "n": int(s["n"]),
                "key": s["key"],
                "question": it["question"],
                "answer": it["answer"],
                "removed": None,
            }
            if it
            else {
                "n": int(s["n"]),
                "key": s["key"],
                "question": s["question"],
                "answer": "",
                "removed": "path" if path_gone else "question",
            }
        )
    return snap, items


def comparison(c: sqlite3.Connection, path_id: str) -> dict[str, Any]:
    """The path page's papers × dimensions table: primary papers in reading order, the learner's answers."""
    dims = dimensions(c, path_id)["dimensions"]
    states = primary_states(c, path_id)
    rows = []
    for pid, title, year in c.execute(
        "SELECT p.id, p.title, p.year FROM path_nodes n JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? "
        "GROUP BY p.id ORDER BY MIN(n.order_idx)",
        (path_id,),
    ):
        if states.get(pid) != "primary":
            continue
        a = answers(c, pid)
        rows.append(
            {
                "paper_id": pid,
                "title": title,
                "year": year,
                "cells": {d["id"]: a.get(dim_key(d["id"]), "") for d in dims},
            }
        )
    return {"dimensions": dims, "rows": rows}
