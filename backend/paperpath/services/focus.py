"""Focus time: one row per 15 s of the learner's attention (docs/phases/M15.md §15.1).

- A slot is `unix seconds // 15` and the key of `focus_slots`: the first writer wins, so two tabs, the reader
  and the wide passes view, or two experiments open at once never count the same 15 s twice.
- A slot on a primary paper stores the pass that was current then (`pass_at`), so un-marking a pass later
  never moves old minutes.
- `record` is the one writer for live beats (the reader's progress PUT and `POST /focus`); `reattribute`
  fills the passes of a paper's earlier slots once it is primary; `backfill` runs once at boot.
- Every time is compared as unix seconds, never as text (three timestamp formats exist in the database).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any, Literal

SLOT = 15
CAP = 20  # seconds one beat may add (as the reader's heartbeat always did)
PASSES = (1, 2, 3, 4, 5)
EXPERIMENT_FROM_PASS = 4  # experiment time counts toward a paper from its pass 4 on (§15.1.3)
PARTIAL_BELOW = 0.8  # backfill: fewer answers than this with a reader beat near their last save → partial
NEAR_S = 60
BACKFILL_KEY = "focus_backfill_v1"
RECORDING_KEY = "focus_recording_from"

Surface = Literal["read", "passes", "discussion", "experiment"]
TargetKind = Literal["paper", "experiment", "discussion"]


def unix(ts: str) -> int:
    """Any of the stored formats (`+00:00`, `Z`, with or without microseconds) as unix seconds."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def iso(t: int) -> str:
    """Unix seconds as the one written format: UTC to the second with `+00:00`."""
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def _now_s(now: datetime | None) -> int:
    from paperpath.services import streak

    return int(streak.local_now(now).timestamp())


# ---- settings the backfill writes (not user preferences) ------------------------------------------------
def _setting(c: sqlite3.Connection, key: str) -> Any:
    r = c.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(r[0]) if r else None


def _put_setting(c: sqlite3.Connection, key: str, value: Any) -> None:
    c.execute(
        "INSERT INTO settings(key, value_json, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (key, json.dumps(value), datetime.now(UTC).isoformat(timespec="seconds")),
    )


def recording_from(c: sqlite3.Connection) -> int | None:
    """When every surface started being timed (the first boot with M15), as unix seconds."""
    v = _setting(c, RECORDING_KEY)
    return unix(v) if isinstance(v, str) else None


# ---- which pass gets the time ---------------------------------------------------------------------------
def _done_times(c: sqlite3.Connection, paper_id: int) -> dict[int, int]:
    return {
        n: unix(d)
        for n, d in c.execute("SELECT pass_no, done_at FROM pass_progress WHERE paper_id = ?", (paper_id,))
    }


def pass_of(done: dict[int, int], at: int) -> int | None:
    """The lowest pass not done at `at` (compared by slot, so a beat in the slot of a pass's done goes to the
    next pass, live and backfill alike); None once all five are done."""
    s = at // SLOT
    return next((n for n in PASSES if n not in done or done[n] // SLOT > s), None)


def pass_at(c: sqlite3.Connection, paper_id: int, at: int) -> int | None:
    """The paper's current pass at unix time `at`. Whether the paper is primary is the caller's check."""
    return pass_of(_done_times(c, paper_id), at)


def live_primary(c: sqlite3.Connection, paper_id: int) -> bool:
    """Primary on an active, unarchived path that has a node for it (the step gates' rule)."""
    from paperpath.services import steps

    return bool(steps._primary_nodes(c, paper_id))


def ever_primary(c: sqlite3.Connection, paper_id: int) -> bool:
    """Primary on any path, archived and completed ones too (the backfill's and reattribute's rule)."""
    from paperpath.services import passes

    return bool(passes.primary_paths(c, paper_id))


# ---- live beats ------------------------------------------------------------------------------------------
class FocusError(Exception):
    def __init__(self, msg: str, status: int = 404) -> None:
        super().__init__(msg)
        self.status = status


def _papers_of_experiment(c: sqlite3.Connection, eid: str) -> list[int]:
    return [r[0] for r in c.execute("SELECT paper_id FROM experiment_papers WHERE experiment_id = ?", (eid,))]


def _resolve(
    c: sqlite3.Connection, kind: TargetKind, target: int | str, at: int
) -> tuple[int | None, str | None, int | None, bool]:
    """(paper_id, experiment_id, pass_no, anything) for a beat on `target` at `at`."""
    if kind == "paper":
        pid = int(target)
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (pid,)).fetchone() is None:
            raise FocusError("That paper doesn't exist.")
        return pid, None, pass_at(c, pid, at) if live_primary(c, pid) else None, True
    any_pass: list[int] = []  # papers that count on any pass
    late_pass: list[int] = []  # papers that count from pass 4 on (reached through an experiment)
    eid: str | None
    if kind == "experiment":
        eid = str(target)
        if (
            c.execute("SELECT 1 FROM experiments WHERE id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            is None
        ):
            raise FocusError("That experiment doesn't exist.")
        late_pass = _papers_of_experiment(c, eid)
    else:
        d = c.execute(
            "SELECT experiment_id FROM discussions WHERE id = ? AND deleted_at IS NULL", (str(target),)
        ).fetchone()
        if d is None:
            raise FocusError("That discussion doesn't exist.")
        eid = d[0]
        if (
            eid is not None
            and c.execute("SELECT 1 FROM experiments WHERE id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            is None
        ):
            eid = None
        any_pass = [
            r[0]
            for r in c.execute(
                "SELECT paper_id FROM discussion_papers WHERE discussion_id = ?", (str(target),)
            )
        ]
        late_pass = _papers_of_experiment(c, eid) if eid else []
    cands: dict[int, int | None] = {}
    for pid in dict.fromkeys([*any_pass, *late_pass]):
        if not live_primary(c, pid):
            continue
        p = pass_at(c, pid, at)
        if pid in any_pass or p is None or p >= EXPERIMENT_FROM_PASS:
            cands[pid] = p
    if not cands:
        return None, eid, None, eid is not None
    marks = ",".join("?" * len(cands))
    last = dict(
        c.execute(
            f"SELECT paper_id, MAX(slot) FROM focus_slots WHERE paper_id IN ({marks}) GROUP BY paper_id",
            list(cands),
        ).fetchall()
    )
    pid = min(cands, key=lambda p: (-(last.get(p) or -1), p))  # the most recently worked on; ties: lowest id
    return pid, eid, cands[pid], True


def record(
    c: sqlite3.Connection,
    kind: TargetKind,
    target: int | str,
    surface: Surface,
    active_s: int,
    now: datetime | None = None,
) -> bool:
    """One beat: write its slot unless the slot is already taken. True when a slot was written."""
    if active_s <= 0:
        return False  # the reader's page-flip and Finish PUTs carry no time
    at = _now_s(now)
    pid, eid, pass_no, anything = _resolve(c, kind, target, at)
    if not anything:
        return False  # a path-only discussion, or nothing primary behind it: nothing to count
    cur = c.execute(
        "INSERT OR IGNORE INTO focus_slots(slot, paper_id, experiment_id, pass_no, surface, source) "
        "VALUES (?,?,?,?,?, 'live')",
        (at // SLOT, pid, eid, pass_no, surface),
    )
    return cur.rowcount == 1


# ---- becoming primary later ------------------------------------------------------------------------------
def reattribute(c: sqlite3.Connection, paper_ids: list[int]) -> None:
    """Fill the empty passes of earlier slots on papers that are (now) primary, with `pass_at` at each
    slot's time. Slots that already have a pass keep it."""
    for pid in dict.fromkeys(paper_ids):
        if not ever_primary(c, pid):
            continue
        done = _done_times(c, pid)
        updates = [
            (p, slot)
            for (slot,) in c.execute(
                "SELECT slot FROM focus_slots WHERE paper_id = ? AND pass_no IS NULL", (pid,)
            ).fetchall()
            if (p := pass_of(done, slot * SLOT)) is not None
        ]
        c.executemany("UPDATE focus_slots SET pass_no = ? WHERE slot = ?", updates)


def reattribute_path(c: sqlite3.Connection, path_id: str) -> None:
    """`reattribute` for every primary paper of a path (beside `steps.reopen_on_path`)."""
    reattribute(
        c,
        [
            r[0]
            for r in c.execute(
                "SELECT paper_id FROM path_primary WHERE path_id = ? AND is_primary = 1", (path_id,)
            )
        ],
    )


# ---- the one-time backfill -------------------------------------------------------------------------------
def backfill(c: sqlite3.Connection, now: datetime | None = None) -> bool:
    """Reader time per pass from the habit's `read` events, the stored partial verdicts, the experiments'
    first runs, and the recording-start time. Runs once (guarded by a setting); a rerun inserts nothing."""
    if _setting(c, BACKFILL_KEY):
        return False
    # JOIN papers: a read event left behind by a merge or delete (no FK) is skipped, so the FK can't fail
    c.execute(
        "INSERT OR IGNORE INTO focus_slots(slot, paper_id, surface, source) "
        "SELECT CAST(strftime('%s', e.ts) AS INTEGER) / 15, e.paper_id, 'read', 'backfill' "
        "FROM activity_events e JOIN papers p ON p.id = e.paper_id WHERE e.kind = 'read' AND e.ts IS NOT NULL"
    )
    pids = [
        r[0]
        for r in c.execute(
            "SELECT DISTINCT f.paper_id FROM focus_slots f JOIN path_primary pp ON pp.paper_id = f.paper_id "
            "WHERE f.source = 'backfill' AND pp.is_primary = 1"
        )
    ]
    reattribute(c, pids)
    for pid in pids:
        _judge_partial(c, pid)
    from paperpath.services import milestones

    milestones.backfill(c)
    _put_setting(c, RECORDING_KEY, iso(_now_s(now)))
    _put_setting(c, BACKFILL_KEY, True)
    return True


def _judge_partial(c: sqlite3.Connection, paper_id: int) -> None:
    """Each done pass with backfilled slots and answers: partial when fewer than 80% of its answers' last
    saves have a reader beat within a minute (they were written somewhere untimed). Stored once: answer times
    are overwritten on every save, so the verdict can't be worked out again later."""
    with_slots = {
        r[0]
        for r in c.execute(
            "SELECT DISTINCT pass_no FROM focus_slots WHERE paper_id = ? AND source = 'backfill' AND pass_no IS NOT NULL",
            (paper_id,),
        )
    }
    done = _done_times(c, paper_id)
    saves: dict[int, list[int]] = {}
    for key, at in c.execute(
        "SELECT question_key, updated_at FROM pass_answers WHERE paper_id = ?", (paper_id,)
    ):
        n = int(key[1]) if len(key) > 1 and key[1].isdigit() else 0
        saves.setdefault(n, []).append(unix(at))
    for n in sorted(with_slots & set(done) & set(saves)):
        near = sum(
            c.execute(
                "SELECT 1 FROM focus_slots WHERE paper_id = ? AND surface = 'read' AND slot BETWEEN ? AND ? LIMIT 1",
                (paper_id, (t - NEAR_S) // SLOT, (t + NEAR_S) // SLOT),
            ).fetchone()
            is not None
            for t in saves[n]
        )
        c.execute(
            "INSERT OR IGNORE INTO pass_time(paper_id, pass_no, partial) VALUES (?,?,?)",
            (paper_id, n, int(near < PARTIAL_BELOW * len(saves[n]))),
        )


# ---- reading time ----------------------------------------------------------------------------------------
def reading_s(c: sqlite3.Connection, paper_ids: list[int]) -> dict[int, int]:
    """Seconds read in the reader per paper (read slots × 15), one grouped count."""
    if not paper_ids:
        return {}
    out: dict[int, int] = {}
    ids = list(dict.fromkeys(paper_ids))
    for i in range(0, len(ids), 500):
        part = ids[i : i + 500]
        marks = ",".join("?" * len(part))
        for pid, n in c.execute(
            f"SELECT paper_id, COUNT(*) FROM focus_slots WHERE paper_id IN ({marks}) AND surface = 'read' GROUP BY paper_id",
            part,
        ):
            out[pid] = n * SLOT
    return out
