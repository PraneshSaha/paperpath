"""When the learner's code ran in an experiment (docs/phases/M16.md §16.1.5, M15 §15.6.4).

The one place that reads executions out of `notebook_requests` and `impl_runs`:
- a notebook cell request, never the requirements notice's install (`kernels.INSTALL_CELL`). Blank cells
  write no request at all (`kernels.KernelHub.run` drops them);
- an experiment command run (`kind = 'command'`, never a guided level's tests/train/validate), whose code
  snapshot differs from the seeded scaffold (`milestones.differs_from_scaffold`), so the untouched "hello"
  run isn't the learner's code.

M15's First run backfill reads cell requests here (`cell_requests`), and M16's pass 4 code check reads
successful executions (`evidence`). Nothing deletes these rows, so the join is the only source.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any


def cell_requests(
    c: sqlite3.Connection,
    states: Sequence[str],
    experiment_ids: Sequence[str] | None = None,
    *,
    finished: bool = True,
) -> Iterator[tuple[str, str]]:
    """(experiment id, when) for every cell request in one of `states`, the install request left out. `when`
    is the finish time when it has one (`finished`), else when it was queued."""
    from paperpath.services.kernels import INSTALL_CELL

    when = "coalesce(r.finished_at, r.created_at)" if finished else "r.created_at"
    q = (
        f"SELECT s.experiment_id, {when} FROM notebook_requests r "
        "JOIN notebook_sessions s ON s.id = r.session_id "
        f"WHERE r.state IN ({','.join('?' * len(states))}) AND r.cell_id != ?"
    )
    args: list[Any] = [*states, INSTALL_CELL]
    if experiment_ids is not None:
        if not experiment_ids:
            return
        q += f" AND s.experiment_id IN ({','.join('?' * len(experiment_ids))})"
        args += list(experiment_ids)
    for eid, at in c.execute(q, args):
        yield str(eid), str(at)


def command_successes(
    c: sqlite3.Connection, home: Path, experiment_ids: Sequence[str]
) -> Iterator[tuple[str, str]]:
    """(experiment id, when) for every succeeded command run on code other than the untouched scaffold."""
    from paperpath.services import milestones

    if not experiment_ids:
        return
    for rid, eid, at in c.execute(
        "SELECT id, experiment_id, coalesce(ended_at, started_at, created_at) FROM impl_runs "
        f"WHERE kind = 'command' AND status = 'succeeded' AND experiment_id IN ({','.join('?' * len(experiment_ids))})",
        list(experiment_ids),
    ):
        snap = home / "experiments" / str(eid) / "runs" / str(rid) / "code"
        if milestones.differs_from_scaffold(snap, notebooks=False):  # a command run never runs a notebook
            yield str(eid), str(at)


def evidence(c: sqlite3.Connection, home: Path, experiment_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Per experiment: {ok, at, how, n}: whether the learner's code ran successfully at least once (a cell
    that finished ok, or a succeeded command run), the earliest time, which kind it was, and how many."""
    out: dict[str, dict[str, Any]] = {
        e: {"ok": False, "at": None, "how": None, "n": 0} for e in dict.fromkeys(experiment_ids)
    }
    found = [
        *((e, at, "cell") for e, at in cell_requests(c, ("ok",), list(out))),
        *((e, at, "run") for e, at in command_successes(c, home, list(out))),
    ]
    for eid, at, how in found:
        x = out[eid]
        x["n"] += 1
        if x["at"] is None or at < x["at"]:
            x.update(ok=True, at=at, how=how)
    return out


def pass4_paper(c: sqlite3.Connection, eid: str) -> int | None:
    """The paper this experiment is pass 4's for (at most one), if any."""
    r = c.execute(
        "SELECT x.paper_id FROM experiment_papers x JOIN experiments e ON e.id = x.experiment_id "
        "WHERE x.experiment_id = ? AND x.purpose = 'pass4' AND e.deleted_at IS NULL",
        (eid,),
    ).fetchone()
    return int(r[0]) if r else None


def newly_counts(c: sqlite3.Connection, home: Path, eid: str) -> int | None:
    """Right after an execution finished successfully: the paper whose pass 4 it just unlocked (the first
    counting execution on a pass 4 experiment), so the caller publishes `passes.changed` once, not on every
    later cell or output chunk."""
    pid = pass4_paper(c, eid)
    if pid is None:
        return None
    return pid if evidence(c, home, [eid])[eid]["n"] == 1 else None
