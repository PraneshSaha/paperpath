"""Experiment milestones: started coding → first run → done (docs/phases/M15.md §15.6).

- `mark` is the one writer of the milestone columns, in one format (UTC to the second, `+00:00`). Started
  coding and First run are set once (`WHERE … IS NULL`); Done keeps the latest time and is cleared on reopen.
  It returns True only for a real transition, and only then does the caller publish `journal.changed`.
- The First run mark is the only place an experiment's status flips planned → running.
- Code changed outside the app is found when a run or cell starts: the folder is compared to the scaffold.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from paperpath.services import focus

Which = Literal["coding", "coding_approx", "first_run", "done"]
RunKind = Literal["run", "cell"]
SEGMENTS = ("coding_run", "run_done", "total")


def _now_s(now: datetime | None = None) -> int:
    return focus._now_s(now)


def mark(
    c: sqlite3.Connection, eid: str, which: Which, at: int | None = None, kind: RunKind | None = None
) -> bool:
    """Set one milestone at unix time `at` (default now). True when the row changed."""
    t = focus.iso(at if at is not None else _now_s())
    if which in ("coding", "coding_approx"):
        cur = c.execute(
            "UPDATE experiments SET coding_at = ?, coding_approx = ? "
            "WHERE id = ? AND coding_at IS NULL AND first_run_at IS NULL AND deleted_at IS NULL",
            (t, int(which == "coding_approx"), eid),
        )
    elif which == "first_run":
        cur = c.execute(
            "UPDATE experiments SET first_run_at = ?, first_run_kind = ?, "
            "status = CASE WHEN status = 'planned' THEN 'running' ELSE status END "
            "WHERE id = ? AND first_run_at IS NULL AND deleted_at IS NULL",
            (t, kind, eid),
        )
    else:
        from paperpath.services import streak

        lnow = streak.local_now(datetime.fromtimestamp(focus.unix(t)).astimezone())
        day = streak.day_of(lnow, streak.rollover_hour(c)).isoformat()
        cur = c.execute(
            "UPDATE experiments SET done_at = ?, done_day = ? WHERE id = ? AND deleted_at IS NULL",
            (t, day, eid),
        )
    return cur.rowcount == 1


def clear_done(c: sqlite3.Connection, eid: str) -> None:
    """Reopened: in progress again; its old done time and week are gone."""
    c.execute("UPDATE experiments SET done_at = NULL, done_day = NULL WHERE id = ?", (eid,))


def coding_open(c: sqlite3.Connection, eid: str) -> bool:
    """Whether a change could still set Started coding (read before opening a write transaction)."""
    r = c.execute("SELECT coding_at, first_run_at FROM experiments WHERE id = ?", (eid,)).fetchone()
    return r is not None and r[0] is None and r[1] is None


def file_changes_code(home: Path, eid: str, rel: str, text: str) -> bool:
    """A file save that differs from what's on disk (a new file counts)."""
    from paperpath.services import experiments as exps

    p = exps.folder(home, eid) / exps.safe_rel(rel)
    try:
        return p.read_text(encoding="utf-8") != text
    except (OSError, UnicodeDecodeError):
        return True


_DOCSTRING = re.compile(r'^\s*"""[\s\S]*?"""\s*', re.MULTILINE)


def _code_part(text: str) -> str:
    """main.py without its opening docstring (it holds the title and hypothesis, which can be edited)."""
    return _DOCSTRING.sub("", text, count=1).strip()


def _notebook_has_code(p: Path) -> bool:
    try:
        nb = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for cell in nb.get("cells") or []:
        if cell.get("cell_type") == "code":
            src = cell.get("source")
            src = "".join(src) if isinstance(src, list) else str(src or "")
            if src.strip():
                return True
    return False


def outside_changes(home: Path, eid: str) -> bool:
    """The experiment's folder differs from the scaffold (`differs_from_scaffold`)."""
    from paperpath.services import experiments as exps

    return differs_from_scaffold(exps.folder(home, eid))


def differs_from_scaffold(root: Path, *, notebooks: bool = True) -> bool:
    """A folder (an experiment's, or a run's code snapshot) differs from the seeded scaffold: main.py's code
    changed, an extra file, or (with `notebooks`) a notebook with code. requirements.txt isn't compared (live
    installs write it), nor a snapshot's COMMAND file. One rule for M15's First run and M16's pass 4 code
    check; the pass 4 check passes notebooks=False, since a command run never executes a notebook."""
    from paperpath.services import experiments as exps

    if not root.is_dir():
        return False
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if rel.parts[0] in exps.SKIP_DIRS or rel.parts[0].startswith(".") or not p.is_file():
            continue
        name = rel.as_posix()
        if name in ("requirements.txt", "COMMAND"):
            continue
        if name == "main.py":
            try:
                if _code_part(p.read_text(encoding="utf-8")) != _code_part(exps.MAIN_PY):
                    return True
            except (OSError, UnicodeDecodeError):
                return True
            continue
        if p.suffix == ".ipynb":
            if notebooks and _notebook_has_code(p):
                return True
            continue
        return True
    return False


def first_run(c: sqlite3.Connection, home: Path, eid: str, kind: RunKind, at: int | None = None) -> bool:
    """The learner's code first executes. With no Started coding yet, the folder is checked: code changed
    outside the app sets Started coding (approximate) now; the untouched scaffold doesn't count at all."""
    r = c.execute(
        "SELECT coding_at, first_run_at FROM experiments WHERE id = ? AND deleted_at IS NULL", (eid,)
    ).fetchone()
    if r is None or r[1] is not None:
        return False
    t = at if at is not None else _now_s()
    if r[0] is None:
        if not outside_changes(home, eid):
            return False  # running the untouched scaffold isn't the learner's code
        mark(c, eid, "coding_approx", t)
    return mark(c, eid, "first_run", t, kind)


def first_run_for_run(c: sqlite3.Connection, home: Path, rid: str) -> str | None:
    """A command run reached running: its experiment's First run. Returns the experiment id when marked."""
    r = c.execute("SELECT experiment_id FROM impl_runs WHERE id = ?", (rid,)).fetchone()
    if r is None or r[0] is None:
        return None
    return r[0] if first_run(c, home, r[0], "run") else None


# ---- the one-time backfill (exact only, §15.6.4) ---------------------------------------------------------
def backfill(c: sqlite3.Connection) -> None:
    """First run from the earliest recorded cell request or run that reached running. Started coding and
    Done can't be told from what's stored, so they stay NULL."""
    from paperpath.services import code_runs

    cand: dict[str, tuple[int, RunKind]] = {}
    for eid, ts in code_runs.cell_requests(c, ("running", "ok", "error"), finished=False):
        t = focus.unix(ts)
        if eid not in cand or t < cand[eid][0]:
            cand[eid] = (t, "cell")
    for eid, ts in c.execute(
        "SELECT experiment_id, started_at FROM impl_runs WHERE experiment_id IS NOT NULL AND started_at IS NOT NULL "
        "AND runner_id NOT IN (SELECT id FROM runners WHERE kind = 'runpod') AND (status = 'running' OR "
        "(status IN ('succeeded','failed','timed_out') AND log_path IS NOT NULL))"
    ):
        t = focus.unix(ts)
        if eid not in cand or t < cand[eid][0]:
            cand[eid] = (t, "run")
    for eid, (t, kind) in cand.items():
        mark(c, eid, "first_run", t, kind)


# ---- reading them -----------------------------------------------------------------------------------------
def _count(c: sqlite3.Connection, eid: str, a: int, b: int) -> int:
    """Seconds of focus on the experiment in [a, b) (a range on ix_focus_slots_experiment_id)."""
    (n,) = c.execute(
        "SELECT COUNT(*) FROM focus_slots WHERE experiment_id = ? AND slot >= ? AND slot < ?",
        (eid, a // focus.SLOT, b // focus.SLOT),
    ).fetchone()
    return int(n) * focus.SLOT


def view(c: sqlite3.Connection, row: dict[str, Any], now: int, rec_from: int | None) -> dict[str, Any]:
    """The milestones of one experiment row (id, status, coding_at, coding_approx, first_run_at,
    first_run_kind, done_at) with its segments: active and elapsed, open, partial (its active time started
    before recording did), approximate (Started coding found at run time), and whether it enters a trend."""
    eid = row["id"]
    co = focus.unix(row["coding_at"]) if row["coding_at"] else None
    fr = focus.unix(row["first_run_at"]) if row["first_run_at"] else None
    dn = focus.unix(row["done_at"]) if row["done_at"] else None
    dropped = row["status"] == "dropped"
    approx = bool(row["coding_approx"])

    closed = row["status"] in ("done", "dropped")  # no open segment on a finished or dropped experiment

    def seg(name: str, a: int | None, b: int | None, is_approx: bool) -> dict[str, Any]:
        empty = {"name": name, "active_s": None, "elapsed_s": None, "open": False, "partial": False,
                 "approx": False, "counts": False}  # fmt: skip
        if a is None or (b is None and closed):
            return empty  # not recorded, not reached, or its end was never recorded
        end = now if b is None else b
        partial = rec_from is None or a < rec_from
        return {
            "name": name,
            "active_s": None if partial else _count(c, eid, a, end),
            "elapsed_s": max(0, end - a),
            "open": b is None,
            "partial": partial,
            "approx": is_approx,
            "counts": not (b is None or partial or is_approx or dropped),
        }

    segments = [
        seg("coding_run", co, fr, approx),
        seg("run_done", fr, dn, False),
        seg("total", co, dn, approx),
    ]
    before_end = co or fr or now
    not_recorded = []
    if co is None and fr is not None:
        not_recorded.append("coding")
    if row["status"] == "done" and dn is None:
        not_recorded.append("done")
    return {
        "coding_at": row["coding_at"],
        "coding_approx": approx,
        "first_run_at": row["first_run_at"],
        "first_run_kind": row["first_run_kind"],
        "done_at": row["done_at"],
        "status": row["status"],
        "segments": segments,
        "before_coding_s": _count(c, eid, 0, before_end),
        "not_recorded": not_recorded,
        "recording_from": focus.iso(rec_from) if rec_from else None,
    }


MILESTONE_COLS = "id, title, status, coding_at, coding_approx, first_run_at, first_run_kind, done_at"


def rows(c: sqlite3.Connection, eid: str | None = None) -> list[dict[str, Any]]:
    q = f"SELECT {MILESTONE_COLS}, created_at FROM experiments WHERE deleted_at IS NULL"
    args: tuple[Any, ...] = ()
    if eid is not None:
        q += " AND id = ?"
        args = (eid,)
    cols = [*MILESTONE_COLS.split(", "), "created_at"]
    return [dict(zip(cols, r, strict=True)) for r in c.execute(q + " ORDER BY created_at", args)]


def of(c: sqlite3.Connection, eid: str, now: datetime | None = None) -> dict[str, Any] | None:
    rs = rows(c, eid)
    return view(c, rs[0], _now_s(now), focus.recording_from(c)) if rs else None
