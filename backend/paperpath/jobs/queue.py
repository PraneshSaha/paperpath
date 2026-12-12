"""DB-backed job queue (jobs, job_steps, job_events)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

ACTIVE = ("queued", "running")
TERMINAL = ("succeeded", "failed", "cancelled")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def enqueue(
    c: sqlite3.Connection, kind: str, payload: dict[str, Any], *, parent_id: str | None = None
) -> str:
    jid = f"job-{uuid.uuid4().hex[:12]}"
    c.execute(
        "INSERT INTO jobs(id, kind, status, progress, payload_json, parent_id, created_at) VALUES (?,?,?,?,?,?,?)",
        (jid, kind, "queued", 0.0, json.dumps(payload), parent_id, now()),
    )
    return jid


def row_to_job(r: sqlite3.Row | tuple[Any, ...], cols: list[str]) -> dict[str, Any]:
    d = dict(zip(cols, r, strict=True))
    for k in ("payload_json", "result_json"):
        if d.get(k):
            d[k.removesuffix("_json")] = json.loads(d.pop(k))
        else:
            d.pop(k, None)
    return d


def get(c: sqlite3.Connection, jid: str) -> dict[str, Any] | None:
    cur = c.execute("SELECT * FROM jobs WHERE id = ?", (jid,))
    r = cur.fetchone()
    return row_to_job(r, [d[0] for d in cur.description]) if r else None


def list_jobs(c: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    cur = c.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
    cols = [d[0] for d in cur.description]
    return [row_to_job(r, cols) for r in cur.fetchall()]


def next_queued(c: sqlite3.Connection) -> dict[str, Any] | None:
    cur = c.execute("SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at LIMIT 1")
    r = cur.fetchone()
    return row_to_job(r, [d[0] for d in cur.description]) if r else None


def requeue_interrupted(c: sqlite3.Connection) -> list[str]:
    """On boot: jobs left `running` by a crash go back to `queued`; completed steps are kept for resume."""
    ids = [r[0] for r in c.execute("SELECT id FROM jobs WHERE status = 'running'")]
    c.execute("UPDATE jobs SET status = 'queued', stage = 'resuming' WHERE status = 'running'")
    return ids


def set_status(c: sqlite3.Connection, jid: str, status: str, **fields: Any) -> None:
    sets = {"status": status, **fields}
    if status == "running":
        sets.setdefault("started_at", now())
    if status in TERMINAL:
        sets.setdefault("ended_at", now())
    if "result" in sets:
        sets["result_json"] = json.dumps(sets.pop("result"))
    c.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), jid))


def add_event(
    c: sqlite3.Connection, jid: str, level: str, message: str, data: dict[str, Any] | None = None
) -> str:
    eid = f"{now()}-{uuid.uuid4().hex[:6]}"  # sortable: ix_job_events_job_id_id orders a job's log
    c.execute(
        "INSERT INTO job_events(id, job_id, ts, level, message, data_json) VALUES (?,?,?,?,?,?)",
        (eid, jid, now(), level, message, json.dumps(data) if data else None),
    )
    return eid


def step_output(c: sqlite3.Connection, jid: str, step: str) -> tuple[bool, Any]:
    """(done, output). A finished step that returned None is still done: it must not run again."""
    r = c.execute(
        "SELECT output_json FROM job_steps WHERE job_id = ? AND step = ? AND status = 'done'", (jid, step)
    ).fetchone()
    if r is None:
        return False, None
    return True, json.loads(r[0]) if r[0] is not None else None


def save_step(c: sqlite3.Connection, jid: str, step: str, output: Any) -> None:
    c.execute(
        "INSERT INTO job_steps(job_id, step, status, output_json, finished_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(job_id, step) DO UPDATE SET status = excluded.status, output_json = excluded.output_json, "
        "finished_at = excluded.finished_at",
        (jid, step, "done", json.dumps(output), now()),
    )


def events(c: sqlite3.Connection, jid: str) -> list[dict[str, Any]]:
    return [
        {"id": r[0], "ts": r[1], "level": r[2], "message": r[3], "data": json.loads(r[4]) if r[4] else None}
        for r in c.execute(
            "SELECT id, ts, level, message, data_json FROM job_events WHERE job_id = ? ORDER BY id", (jid,)
        )
    ]
