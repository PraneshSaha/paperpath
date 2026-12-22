"""Findings (docs/phases/M11.md §11.2): what was learned about one question, in the learner's words, with
their own verdict and the evidence it rests on (a run and the numbers it cites, a notebook session, a paper).

The learner sets every verdict; a finding whose text is an unedited AI draft is marked `drafted` and doesn't
tick the day's "learned" until it's edited. Findings stay when their experiment is removed.
"""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VERDICTS = ("supported", "refuted", "mixed", "inconclusive")
MAX_BODY = 20_000
MAX_ITEMS = 20
MAX_METRICS = 50
MAX_KEY = 64
MAX_INT = 10**15
MAX_METRICS_BYTES = 64 * 1024
METRICS_FILE = "metrics.json"


class FindingError(Exception):
    def __init__(self, msg: str, status: int = 400) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def clean_metrics(obj: Any) -> dict[str, float | int]:
    """A flat object of finite numbers (≤ 50 keys of ≤ 64 chars; ints within ±1e15; no bools), or an error.
    The one check for metrics, wherever they come from (a run's outputs/metrics.json, a finding's citation)."""
    if not isinstance(obj, dict):
        raise FindingError("Metrics are a flat object of numbers.")
    if len(obj) > MAX_METRICS:
        raise FindingError(f"At most {MAX_METRICS} metrics.")
    out: dict[str, float | int] = {}
    for k, v in obj.items():
        if not isinstance(k, str) or not k or len(k) > MAX_KEY:
            raise FindingError(f"Metric names are 1–{MAX_KEY} characters.")
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise FindingError(f"{k}: metrics are numbers.")
        if isinstance(v, float) and not math.isfinite(v):
            raise FindingError(f"{k}: not a finite number.")
        if isinstance(v, int) and abs(v) > MAX_INT:
            raise FindingError(f"{k}: too large.")
        out[k] = v
    return out


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a number")


def read_metrics(outputs: Path) -> dict[str, float | int] | None:
    """A run's `outputs/metrics.json` (§11.2): None when there is none; FindingError when it's unsafe or not a
    flat object of finite numbers. Symlinks are refused and the size is checked before reading."""
    f = outputs / METRICS_FILE
    if not f.exists() and not f.is_symlink():
        return None
    if f.is_symlink() or not f.is_file():
        raise FindingError("metrics.json must be a plain file.")
    if f.stat().st_size > MAX_METRICS_BYTES:
        raise FindingError("metrics.json is over 64 KB.")
    try:
        obj = json.loads(f.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    except (ValueError, RecursionError, UnicodeDecodeError) as e:
        raise FindingError(f"metrics.json isn't valid JSON: {str(e)[:120]}") from None
    return clean_metrics(obj)


def record_run_metrics(c: sqlite3.Connection, outputs: Path, run_id: str) -> None:
    """Keep a finished run's metrics on it (`result_json.metrics`), or why they couldn't be read
    (`result_json.metrics_error`). Never raises: the run and its journal entry are already saved."""
    try:
        m = read_metrics(outputs)
    except (FindingError, OSError) as e:
        c.execute(
            "UPDATE impl_runs SET result_json = json_set(coalesce(result_json, '{}'), '$.metrics_error', ?) WHERE id = ?",
            (str(e)[:300], run_id),
        )
        return
    if m is not None:
        c.execute(
            "UPDATE impl_runs SET result_json = json_set(coalesce(result_json, '{}'), '$.metrics', json(?)) WHERE id = ?",
            (json.dumps(m), run_id),
        )


def run_result(raw: str | None) -> dict[str, Any]:
    """The metrics fields of a run's result_json, for every reader of runs."""
    res = json.loads(raw) if raw else {}
    return {"metrics": res.get("metrics"), "metrics_error": res.get("metrics_error")}


def draft_context(c: sqlite3.Connection, home: Path, run_id: str, item_ids: list[str]) -> str:
    """What "Draft from this run" shows the model: the experiment, the questions, the run's outcome, its
    metrics and the end of its log. Text only; nothing is written."""
    from paperpath.services import experiments as ex

    r = c.execute(
        "SELECT r.experiment_id, r.status, r.result_json, r.log_path, e.title, e.hypothesis FROM impl_runs r "
        "JOIN experiments e ON e.id = r.experiment_id WHERE r.id = ? AND e.deleted_at IS NULL",
        (run_id,),
    ).fetchone()
    if r is None:
        raise FindingError("That run doesn't exist.", 404)
    if r[1] in ("queued", "provisioning", "running"):
        raise FindingError("The run hasn't finished yet.", 409)
    ids = list(dict.fromkeys(item_ids))[:MAX_ITEMS]
    qs = [
        row[0]
        for i in ids
        if (row := c.execute("SELECT text FROM research_items WHERE id = ?", (i,)).fetchone()) is not None
    ]
    if not qs:
        raise FindingError("Pick a question.")
    res = json.loads(r[2]) if r[2] else {}
    lines = [f"Experiment: {r[4]}"]
    if r[5]:
        lines.append(f"Hypothesis: {r[5]}")
    lines += ["Questions:", *(f"- {q}" for q in qs), f"Run {run_id}: {r[1]}"]
    if res.get("seconds") is not None:
        lines.append(f"Took {res['seconds']:.0f} s")
    if res.get("metrics"):
        lines.append("Metrics: " + ", ".join(f"{k} = {v}" for k, v in res["metrics"].items()))
    tail = ex._log_tail(home, r[3], 30)
    if tail:
        lines += ["End of the log:", *tail]
    return "\n".join(lines)


def _check_refs(
    c: sqlite3.Connection,
    experiment_id: str | None,
    run_id: str | None,
    session_id: str | None,
    paper_id: int | None,
) -> None:
    if (
        experiment_id is not None
        and c.execute(
            "SELECT 1 FROM experiments WHERE id = ? AND deleted_at IS NULL", (experiment_id,)
        ).fetchone()
        is None
    ):
        raise FindingError("That experiment doesn't exist.", 404)
    if run_id is not None:
        r = c.execute("SELECT experiment_id FROM impl_runs WHERE id = ?", (run_id,)).fetchone()
        if r is None:
            raise FindingError("That run doesn't exist.", 404)
        if experiment_id is not None and r[0] != experiment_id:
            raise FindingError("That run belongs to another experiment.")
    if session_id is not None:
        r = c.execute("SELECT experiment_id FROM notebook_sessions WHERE id = ?", (session_id,)).fetchone()
        if r is None:
            raise FindingError("That notebook session doesn't exist.", 404)
        if experiment_id is not None and r[0] != experiment_id:
            raise FindingError("That notebook session belongs to another experiment.")
    if (
        paper_id is not None
        and c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None
    ):
        raise FindingError("That paper doesn't exist.", 404)


def _body(text: str) -> str:
    t = (text or "").strip()
    if not t:
        raise FindingError("Write what you found.")
    if len(t) > MAX_BODY:
        raise FindingError(f"Keep it under {MAX_BODY:,} characters.")
    return t


def _verdict(v: str) -> str:
    if v not in VERDICTS:
        raise FindingError("The verdict is supported, refuted, mixed or inconclusive.")
    return v


def _learned(c: sqlite3.Connection, item_id: str, body: str) -> None:
    from paperpath.services import research

    research.tick(c, "learned", source="finding", label=f"Finding: {research.short(body)}",
                  link={"to": "item", "id": item_id})  # fmt: skip


def create(
    c: sqlite3.Connection,
    *,
    item_ids: list[str],
    verdict: str,
    body: str,
    answers: bool = False,
    experiment_id: str | None = None,
    run_id: str | None = None,
    session_id: str | None = None,
    paper_id: int | None = None,
    metrics: dict[str, Any] | None = None,
    drafted: bool = False,
) -> list[str]:
    """One finding per question, all or none: every id and reference is checked before anything is written."""
    ids = list(dict.fromkeys(item_ids))
    if not ids or len(ids) > MAX_ITEMS:
        raise FindingError(f"A finding is about 1–{MAX_ITEMS} questions.")
    verdict, text = _verdict(verdict), _body(body)
    for iid in ids:
        if c.execute("SELECT 1 FROM research_items WHERE id = ?", (iid,)).fetchone() is None:
            raise FindingError("One of those questions doesn't exist.", 404)
    _check_refs(c, experiment_id, run_id, session_id, paper_id)
    snap = json.dumps(clean_metrics(metrics)) if metrics else None
    now = _now()
    out = []
    for iid in ids:
        fid = f"fd-{uuid.uuid4().hex[:12]}"
        c.execute(
            "INSERT INTO findings(id, item_id, verdict, answers, body_md, experiment_id, run_id, session_id, paper_id, "
            "metrics_json, drafted, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, iid, verdict, int(answers), text, experiment_id, run_id, session_id, paper_id, snap,
             int(drafted), now, now),
        )  # fmt: skip
        c.execute("UPDATE research_items SET updated_at = ? WHERE id = ?", (now, iid))
        if paper_id is not None:  # a finding that cites a paper ties that paper to its question (M12 §12.1)
            c.execute(
                "INSERT OR IGNORE INTO research_item_papers(item_id, paper_id) VALUES (?,?)", (iid, paper_id)
            )
        out.append(fid)
    if not drafted:
        _learned(c, ids[0], text)
    return out


def _row(c: sqlite3.Connection, fid: str) -> Any:
    r = c.execute("SELECT item_id, drafted FROM findings WHERE id = ?", (fid,)).fetchone()
    if r is None:
        raise FindingError("That finding doesn't exist.", 404)
    return r


def update(
    c: sqlite3.Connection,
    fid: str,
    *,
    verdict: str | None = None,
    answers: bool | None = None,
    body: str | None = None,
) -> str:
    """Change the verdict, whether it answers the question, or the words (which makes a draft yours).
    Returns the item id."""
    item_id, drafted = _row(c, fid)
    sets: dict[str, Any] = {}
    if verdict is not None:
        sets["verdict"] = _verdict(verdict)
    if answers is not None:
        sets["answers"] = int(answers)
    if body is not None:
        sets["body_md"] = _body(body)
        sets["drafted"] = 0
    if sets:
        now = _now()
        sets["updated_at"] = now
        c.execute(
            f"UPDATE findings SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), fid)
        )
        c.execute("UPDATE research_items SET updated_at = ? WHERE id = ?", (now, item_id))
        if body is not None and drafted:
            _learned(c, item_id, sets["body_md"])
    return str(item_id)


def delete(c: sqlite3.Connection, fid: str) -> str:
    item_id, _ = _row(c, fid)
    c.execute("DELETE FROM findings WHERE id = ?", (fid,))
    return str(item_id)


_COLS = (
    "f.id, f.item_id, f.verdict, f.answers, f.body_md, f.experiment_id, e.title, e.deleted_at, f.run_id, "
    "f.session_id, f.paper_id, p.title, f.metrics_json, f.drafted, f.created_at, f.updated_at, i.text"
)
_FROM = (
    "FROM findings f JOIN research_items i ON i.id = f.item_id LEFT JOIN experiments e ON e.id = f.experiment_id "
    "LEFT JOIN papers p ON p.id = f.paper_id"
)


def _view(r: Any) -> dict[str, Any]:
    return {
        "id": r[0], "item": {"id": r[1], "text": r[16]}, "verdict": r[2], "answers": bool(r[3]), "body": r[4],
        # a removed experiment keeps its findings (Fable 2): shown, marked removed
        "experiment": {"id": r[5], "title": r[6], "removed": bool(r[7])} if r[5] else None,
        "run_id": r[8], "session_id": r[9], "paper": {"id": r[10], "title": r[11]} if r[10] else None,
        "metrics": json.loads(r[12]) if r[12] else None, "drafted": bool(r[13]),
        "created_at": r[14], "updated_at": r[15],
    }  # fmt: skip


def by_item(c: sqlite3.Connection, item_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for i in range(0, len(item_ids), 500):
        chunk = item_ids[i : i + 500]
        for r in c.execute(
            f"SELECT {_COLS} {_FROM} WHERE f.item_id IN ({','.join('?' * len(chunk))}) ORDER BY f.created_at, f.rowid",
            chunk,
        ):
            out.setdefault(r[1], []).append(_view(r))
    return out


def listing(
    c: sqlite3.Connection,
    *,
    experiment_id: str | None = None,
    item_id: str | None = None,
    paper_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Newest first, for the journal timeline. By paper: cited it, about a question tied to it, or in an
    experiment on it."""
    where: list[str] = []
    args: list[Any] = []
    if experiment_id:
        where.append("f.experiment_id = ?")
        args.append(experiment_id)
    if item_id:
        where.append("f.item_id = ?")
        args.append(item_id)
    if paper_id is not None:
        where.append(
            "(f.paper_id = ? OR f.item_id IN (SELECT item_id FROM research_item_papers WHERE paper_id = ?) "
            "OR f.experiment_id IN (SELECT experiment_id FROM experiment_papers WHERE paper_id = ?))"
        )
        args += [paper_id, paper_id, paper_id]
    if since:
        where.append("f.created_at >= ?")
        args.append(since[:10])
    if until:
        where.append("f.created_at < date(?, '+1 day')")
        args.append(until[:10])
    rows = c.execute(
        f"SELECT {_COLS} {_FROM}" + (f" WHERE {' AND '.join(where)}" if where else "")
        + " ORDER BY f.created_at DESC, f.rowid DESC LIMIT ?",
        (*args, max(1, min(1000, limit))),
    ).fetchall()  # fmt: skip
    return [_view(r) for r in rows]
