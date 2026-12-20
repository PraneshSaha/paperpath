"""Notebook kernel sessions (docs/phases/M9b.md §9b.2, §9b.3), on this Mac for now (M9b-1b).

A session is a detached supervisor (`runners/_pp_kernel.py`) in the experiment's `.paperpath/kernels/<id>/`
running ipykernel in the notebook environment. PaperPath talks to it only through files (`_pp_kcli`):
requests in, output lines out, control files, `state.json`. So closing PaperPath, or the laptop sleeping,
never stops a kernel; the next start follows it again (`boot`).

- A request is recorded in `notebook_requests` **before** its file is written. Its output is rebuilt from
  the whole out file each time bytes arrive and *replaces* the cell's outputs, so a reattach can't
  duplicate or drop output.
- A session is **lost** when its heartbeat stops moving for `LOST_AFTER_S` of this server's monotonic time
  (a sleeping Mac doesn't count) and `state.json` has no end. Its cells' outputs are kept and shown stale.
- An ended session writes one journal entry (kind `session`) when it ran any cell.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from paperpath.runners import _pp_kcli as kcli
from paperpath.runners import envs
from paperpath.runners.proc import scrubbed_env
from paperpath.services import experiments as ex
from paperpath.services import notebooks as nbs
from paperpath.services import volumes

log = logging.getLogger(__name__)

KERNEL_PINS = ("ipykernel==7.4.0", "jupyter_client==8.10.0")
SID = re.compile(r"^nbs-[0-9a-f]{12}$")
LOCAL_IDLE_S = int(os.environ.get("PAPERPATH_NB_IDLE_S", str(2 * 3600)))  # scenario runs shorten it
LOST_AFTER_S = float(os.environ.get("PAPERPATH_NB_LOST_S", "35"))
# a few heartbeats fit in the lost window, whatever it is set to
HEARTBEAT_S = min(float(os.environ.get("PAPERPATH_NB_HEARTBEAT_S", "10")), LOST_AFTER_S / 3.5)
OPS = ("interrupt", "restart", "keepalive", "stop", "restart_run_all")
_SRC = Path(kcli.__file__).parent


class KernelError(ex.ExperimentError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ---- environment --------------------------------------------------------------------------------------
def session_reqs(home: Path, eid: str) -> list[str]:
    """The experiment's requirements plus the kernel's own packages: an env of its own (§R 13)."""
    reqs, _dropped = ex.requirements(home, eid)
    return envs.normalise([*reqs, *KERNEL_PINS])


def session_env(c: sqlite3.Connection, home: Path, eid: str) -> dict[str, Any]:
    from paperpath.services import impl

    reqs = session_reqs(home, eid)
    h = envs.env_hash(reqs)
    impl.ensure_env_row(c, h, reqs)
    return {"hash": h, "state": impl.env_state(c, home, h)}


def kdir(home: Path, eid: str, sid: str) -> Path:
    if not SID.match(sid):
        raise ValueError("bad session id")
    return ex.folder(home, eid) / ".paperpath" / "kernels" / sid


# ---- reading ------------------------------------------------------------------------------------------
_COLS = (
    "id, experiment_id, notebook, runner_id, kind, status, end_reason, env_hash, idle_timeout_s, gen, "
    "started_at, ended_at, last_activity_at"
)


def _row(r: Any) -> dict[str, Any]:
    keys = [k.strip() for k in _COLS.split(",")]
    return dict(zip(keys, r, strict=True))


def live(c: sqlite3.Connection, eid: str, notebook: str) -> dict[str, Any] | None:
    r = c.execute(
        f"SELECT {_COLS} FROM notebook_sessions WHERE experiment_id = ? AND notebook = ? AND status != 'ended'",
        (eid, notebook),
    ).fetchone()
    return _row(r) if r else None


def latest(c: sqlite3.Connection, eid: str, notebook: str) -> dict[str, Any] | None:
    r = c.execute(
        f"SELECT {_COLS} FROM notebook_sessions WHERE experiment_id = ? AND notebook = ? "
        "ORDER BY started_at DESC, rowid DESC LIMIT 1",
        (eid, notebook),
    ).fetchone()
    return _row(r) if r else None


def marks(
    c: sqlite3.Connection, sid: str | None, lost: set[str], cells: list[dict[str, Any]]
) -> dict[str, str]:
    """Per cell: queued | running | aborted (from the live session's latest request for it), or stale (its
    outputs came from a kernel that was lost)."""
    out: dict[str, str] = {}
    for cell in cells:
        if cell.get("session") and cell["session"] in lost:
            out[cell["id"]] = "stale"
    if sid:
        gen = c.execute("SELECT gen FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
        for cell_id, state in c.execute(
            "SELECT cell_id, state FROM notebook_requests WHERE session_id = ? AND gen = ? ORDER BY seq",
            (sid, gen[0] if gen else 0),
        ):
            if state in ("queued", "running", "aborted"):
                out[cell_id] = state
            else:
                out.pop(cell_id, None)
    return out


def lost_sessions(c: sqlite3.Connection, ids: set[str]) -> set[str]:
    ids = {i for i in ids if i and SID.match(i)}
    if not ids:
        return set()
    q = ",".join("?" * len(ids))
    return {r[0] for r in c.execute(
        f"SELECT id FROM notebook_sessions WHERE id IN ({q}) AND end_reason IN ('lost', 'crashed')", tuple(ids))}  # fmt: skip


# ---- the manager --------------------------------------------------------------------------------------
class Kernels:
    """Owns the pollers that follow live sessions. Never stops a kernel on shutdown."""

    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.home = Path(rt.settings.home)
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.view: dict[str, dict[str, Any]] = {}  # sid → the last kernel state shown

    # -- lifecycle --
    async def boot(self) -> None:
        with self.rt.db.read() as c:
            rows = c.execute(
                "SELECT id, experiment_id, notebook FROM notebook_sessions WHERE status != 'ended'"
            ).fetchall()
        for sid, eid, nb in rows:
            log.info("following notebook kernel %s again (%s/%s)", sid, eid, nb)
            self._follow(sid, eid, nb)

    async def shutdown(self) -> None:
        for t in self.tasks.values():
            t.cancel()
        for t in list(self.tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self.tasks.clear()

    def _follow(self, sid: str, eid: str, nb: str) -> None:
        if sid not in self.tasks or self.tasks[sid].done():
            self.tasks[sid] = asyncio.create_task(self._poll(sid, eid, nb))

    # -- starting --
    async def start(self, eid: str, notebook: str, *, run_all: bool = False) -> dict[str, Any]:
        """`run_all`: once it's ready, run every code cell (Restart and run all after a lost kernel)."""
        home = self.home
        nbs.path(home, eid, notebook)  # inside the folder, not a link
        if not (ex.folder(home, eid) / notebook).is_file():
            raise KernelError("That notebook doesn't exist.", 404)
        async with self.rt.db.write() as c:
            ex.get(c, home, eid)
            env = session_env(c, home, eid)
            if not env["state"] or env["state"]["status"] != "ready":
                raise KernelError("Install the notebook's packages first.", 409)
            sid = f"nbs-{uuid.uuid4().hex[:12]}"
            try:
                c.execute(
                    "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, "
                    "idle_timeout_s, gen, started_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        eid,
                        notebook,
                        "local",
                        "local",
                        "starting",
                        env["hash"],
                        LOCAL_IDLE_S,
                        0,
                        _now(),
                        _now(),
                    ),
                )
            except sqlite3.IntegrityError:
                raise KernelError("A kernel is already running for this notebook.", 409) from None
            try:  # the experiment's volumes, as for its runs (M9c-1)
                atts = volumes.attach(c, home, session_id=sid, eid=eid)
            except volumes.VolumeError as e:
                raise KernelError(str(e), e.status) from None
        try:
            venv = await asyncio.to_thread(volumes.prepare_local, home, sid, atts) if atts else {}
            await asyncio.to_thread(self._spawn, eid, sid, env["hash"], venv)
        except Exception as e:
            async with self.rt.db.write() as c:
                c.execute("UPDATE notebook_sessions SET status = 'ended', end_reason = 'failed', ended_at = ? WHERE id = ?",
                          (_now(), sid))  # fmt: skip
            with contextlib.suppress(Exception):
                await volumes.release_local(self.rt.db, home, sid)
            raise KernelError(f"The kernel couldn't start ({type(e).__name__}).", 500) from None
        self._follow(sid, eid, notebook)
        if run_all:
            self.tasks[f"rerun:{sid}"] = asyncio.create_task(
                self._run_all_after_restart(eid, notebook, sid, -1)
            )
        self._publish(eid, notebook, {"id": sid, "status": "starting", "runner": "This Mac", "kind": "local"})
        return {"id": sid}

    def _spawn(self, eid: str, sid: str, h: str, extra_env: dict[str, str] | None = None) -> None:
        k = kdir(self.home, eid, sid)
        k.mkdir(parents=True)
        for f in ("_pp_kernel.py", "_pp_kcli.py"):
            shutil.copy2(_SRC / f, k / f)
        cfg = {"cwd": str(ex.folder(self.home, eid)), "idle_s": LOCAL_IDLE_S, "clock": "monotonic",
               "heartbeat_s": HEARTBEAT_S, "env": {"PAPERPATH_SESSION": sid, **(extra_env or {})}}  # fmt: skip
        (k / "config.json").write_text(json.dumps(cfg))
        env_dir = envs.env_dir(self.home, h)
        with (k / "supervisor.out").open("ab") as out:
            subprocess.Popen(
                [str(envs.python_of(env_dir)), str(k / "_pp_kernel.py"), str(k)],
                cwd=ex.folder(self.home, eid), env=scrubbed_env(env_dir), stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
            )  # fmt: skip

    # -- sending --
    async def run(self, eid: str, notebook: str, cell_ids: list[str] | None, *, batch: bool) -> int:
        """Queue cells (None: every code cell, in order). Returns how many were queued."""
        home = self.home
        with self.rt.db.read() as c:
            s = live(c, eid, notebook)
        if s is None:
            raise KernelError("Start a kernel to run cells.", 409)
        async with nbs.lock(home, eid, notebook):
            cells = nbs.cells_of(home, eid, notebook)
        code = [x for x in cells if x["type"] == "code"]
        if cell_ids is not None:
            want = set(cell_ids)
            code = [x for x in code if x["id"] in want]
        code = [x for x in code if x["source"].strip()] if cell_ids is None else code
        if not code:
            return 0
        k = kdir(home, eid, s["id"])
        st = kcli.state(str(k)) or {}
        gen = int(st.get("gen", s["gen"]))
        bid = uuid.uuid4().hex[:10] if batch else ""
        async with self.rt.db.write() as c:
            top = c.execute(
                "SELECT MAX(seq) FROM notebook_requests WHERE session_id = ? AND gen = ?", (s["id"], gen)
            ).fetchone()
            seq = (top[0] + 1) if top and top[0] is not None else 0
            reqs = []
            for i, x in enumerate(code):
                r = {
                    "seq": seq + i,
                    "batch": bid or f"one-{seq + i}",
                    "cell_id": x["id"],
                    "code": x["source"],
                }
                c.execute(
                    "INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) VALUES (?,?,?,?,?,?,?)",
                    (s["id"], gen, r["seq"], r["batch"], x["id"], "queued", _now()),
                )
                reqs.append(r)
            c.execute("UPDATE notebook_sessions SET gen = ? WHERE id = ?", (gen, s["id"]))
        for r in reqs:  # recorded first, then written: a crash in between is reconciled as aborted
            try:
                await asyncio.to_thread(kcli.put, str(k), gen, r)
            except ValueError as e:
                async with self.rt.db.write() as c:
                    c.execute("UPDATE notebook_requests SET state = 'aborted', finished_at = ? WHERE session_id = ? AND gen = ? AND seq = ?",
                              (_now(), s["id"], gen, r["seq"]))  # fmt: skip
                raise KernelError(str(e), 413) from None
        self._publish(eid, notebook, None)
        return len(reqs)

    async def control(self, eid: str, notebook: str, op: str) -> None:
        if op not in OPS:
            raise KernelError("Unknown kernel action.", 422)
        with self.rt.db.read() as c:
            s = live(c, eid, notebook)
        if s is None:
            raise KernelError("There's no kernel running for this notebook.", 409)
        k = str(kdir(self.home, eid, s["id"]))
        if op == "stop":
            await asyncio.to_thread(kcli.ctl, k, "shutdown")
        elif op == "restart_run_all":
            old_gen = int(
                (kcli.state(k) or {}).get("gen", 0)
            )  # before the restart, or it could be the new one
            await asyncio.to_thread(kcli.ctl, k, "restart")
            t = asyncio.create_task(self._run_all_after_restart(eid, notebook, s["id"], old_gen))
            self.tasks[f"rerun:{s['id']}"] = t
        else:
            await asyncio.to_thread(kcli.ctl, k, op)

    async def _run_all_after_restart(self, eid: str, notebook: str, sid: str, old_gen: int) -> None:
        k = str(kdir(self.home, eid, sid))
        end = time.monotonic() + 120
        while time.monotonic() < end:
            st = kcli.state(k) or {}
            if not st.get("alive", True):
                return
            if int(st.get("gen", 0)) > old_gen and st.get("ready"):
                try:
                    await self.run(eid, notebook, None, batch=True)
                except KernelError as e:
                    log.info("run all after restart: %s", e)
                return
            await asyncio.sleep(0.25)

    # -- following --
    async def _poll(self, sid: str, eid: str, notebook: str) -> None:
        k = kdir(self.home, eid, sid)
        seen_hb: float | None = None
        seen_at = time.monotonic()
        sizes: dict[tuple[int, int], int] = {}
        try:
            while True:
                st = await asyncio.to_thread(kcli.state, str(k))
                busy = False
                if st is not None:
                    if st.get("heartbeat") != seen_hb:
                        seen_hb, seen_at = st.get("heartbeat"), time.monotonic()
                    busy = bool(st.get("busy"))
                pending = await self._apply_outputs(sid, eid, notebook, k, sizes)
                if st is not None and st.get("alive") is False:
                    await self._apply_outputs(sid, eid, notebook, k, sizes)
                    await self._end(sid, eid, notebook, str(st.get("end_reason") or "crashed"))
                    return
                if time.monotonic() - seen_at > LOST_AFTER_S:
                    await self._end(sid, eid, notebook, "lost")
                    return
                if st is not None:
                    await self._update(sid, eid, notebook, st)
                await asyncio.sleep(0.3 if busy or pending else 1.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("notebook kernel %s: follower failed", sid)

    async def _update(self, sid: str, eid: str, notebook: str, st: dict[str, Any]) -> None:
        status = "busy" if st.get("busy") else ("idle" if st.get("ready") else "starting")
        idle_in = st.get("idle_in_s")
        now_in = round(float(idle_in)) if isinstance(idle_in, (int, float)) else None
        v: dict[str, Any] = {"id": sid, "status": status, "gen": int(st.get("gen", 0)), "runner": "This Mac",
                             "kind": "local", "idle_in_s": now_in, "idle_limit_s": LOCAL_IDLE_S}  # fmt: skip
        last = self.view.get(sid)
        was_in = last.get("idle_in_s") if last else None
        tick = now_in is not None and now_in < 330 and (int(was_in or 0) // 5 != now_in // 5)  # the countdown
        tick = tick or (now_in is not None and was_in is not None and now_in > int(was_in) + 5)  # Keep alive
        if last is None or any(last.get(x) != v.get(x) for x in ("status", "gen")) or tick:
            async with self.rt.db.write() as c:
                c.execute(
                    "UPDATE notebook_sessions SET status = ?, gen = ?, last_seen_at = ?, last_activity_at = ? WHERE id = ? AND status != 'ended'",
                    ("ready" if st.get("ready") else "starting", v["gen"], _now(),
                     datetime.fromtimestamp(float(st.get("last_activity") or time.time()), UTC).isoformat(), sid),
                )  # fmt: skip
            self.view[sid] = v
            self._publish(eid, notebook, v)

    async def _apply_outputs(
        self, sid: str, eid: str, notebook: str, k: Path, sizes: dict[tuple[int, int], int]
    ) -> bool:
        """Rebuild each open request's outputs from its whole out file when it grew. Returns whether any
        request is still open."""
        with self.rt.db.read() as c:
            open_reqs = c.execute(
                "SELECT gen, seq, cell_id, state FROM notebook_requests WHERE session_id = ? AND state IN ('queued','running') ORDER BY gen, seq",
                (sid,),
            ).fetchall()
        for gen, seq, cell_id, state in open_reqs:
            data = await asyncio.to_thread(kcli.get, str(k), gen, seq, 0)
            if not data or sizes.get((gen, seq)) == len(data):
                continue
            sizes[(gen, seq)] = len(data)
            lines = []
            for ln in data.splitlines():
                try:
                    lines.append(json.loads(ln))
                except ValueError:
                    continue
            outs, done = nbs.outputs_from_lines(lines)
            status = str(done.get("status")) if done else "running"
            if status not in ("ok", "error", "aborted", "running"):
                status = "error"
            count = done.get("execution_count") if done else None
            res = None
            if status != "aborted":
                async with nbs.lock(self.home, eid, notebook):
                    res = await asyncio.to_thread(
                        nbs.set_outputs, self.home, eid, notebook, cell_id, outs,
                        count if isinstance(count, int) else None, {"session": sid, "gen": gen, "seq": seq},
                    )  # fmt: skip
            if status != state or done:
                async with self.rt.db.write() as c:
                    c.execute(
                        "UPDATE notebook_requests SET state = ?, execution_count = ?, finished_at = ? WHERE session_id = ? AND gen = ? AND seq = ?",
                        (status, count if isinstance(count, int) else None, _now() if done else None, sid, gen, seq),
                    )  # fmt: skip
                    if done and status in ("ok", "error"):
                        self._ticks(c, eid, notebook, status, res[1] if res else None)
            if res:
                self.rt.bus.publish("notebook.changed", experiment_id=eid, path=notebook, rev=res[0])
            elif done:
                self._publish(eid, notebook, None)
        return bool(open_reqs)

    def _ticks(self, c: sqlite3.Connection, eid: str, notebook: str, status: str, edited: str | None) -> None:
        from paperpath.services import research

        title = (
            c.execute("SELECT title FROM experiments WHERE id = ?", (eid,)).fetchone() or ["Experiment"]
        )[0]
        link = {"to": "experiment", "id": eid}
        research.tick(c, "experiment", source="notebook", label=f"{title}: ran {notebook}", link=link)
        if status == "ok" and edited:
            try:
                when = datetime.fromisoformat(edited)
            except ValueError:
                return
            if when >= research.day_start(c):
                research.tick(
                    c, "built", source="notebook", label=f"{notebook}: an edited cell ran", link=link
                )

    async def _end(self, sid: str, eid: str, notebook: str, reason: str) -> None:
        reason = reason if reason in ("stopped", "idle", "deadline", "crashed", "lost") else "crashed"
        async with self.rt.db.write() as c:
            c.execute(
                "UPDATE notebook_sessions SET status = 'ended', end_reason = ?, ended_at = ? WHERE id = ? AND status != 'ended'",
                (reason, _now(), sid),
            )
            c.execute(
                "UPDATE notebook_requests SET state = 'aborted', finished_at = ? WHERE session_id = ? AND state IN ('queued','running')",
                (_now(), sid),
            )
            (ran,) = c.execute(
                "SELECT COUNT(*) FROM notebook_requests WHERE session_id = ? AND state IN ('ok','error')",
                (sid,),
            ).fetchone()
            if ran:  # the counts are read live (experiments.entries); the body is for your notes
                c.execute(
                    "INSERT OR IGNORE INTO journal_entries(id, experiment_id, kind, body_md, session_id, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (f"je-{uuid.uuid4().hex[:12]}", eid, "session", "", sid, _now(), _now()),
                )  # fmt: skip
        self.view.pop(sid, None)
        try:  # a read-write volume's clone becomes its next version (M9c-1)
            await volumes.release_local(self.rt.db, self.home, sid)
        except Exception:
            log.warning("notebook kernel %s: releasing volumes failed", sid, exc_info=True)
        log.info("notebook kernel %s ended: %s", sid, reason)
        self._publish(eid, notebook, None)
        self.rt.bus.publish("journal.changed", experiment_id=eid)

    def _publish(self, eid: str, notebook: str, kernel: dict[str, Any] | None) -> None:
        self.rt.bus.publish("notebook.kernel", experiment_id=eid, path=notebook, kernel=kernel)


def kernel_view(
    c: sqlite3.Connection, s: dict[str, Any] | None, shown: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The toolbar's kernel: the live session (with the follower's latest state), or the last one when it
    was lost (so the page can offer Restart and run all), else None."""
    if s is None:
        return None
    base = {"id": s["id"], "runner": "This Mac", "kind": s["kind"], "started_at": s["started_at"],
            "idle_limit_s": s["idle_timeout_s"], "gen": s["gen"]}  # fmt: skip
    if s["status"] == "ended":
        if s["end_reason"] not in ("lost", "crashed"):
            return None
        return {**base, "status": "lost", "end_reason": s["end_reason"], "ended_at": s["ended_at"]}
    return {**base, "status": "starting", "idle_in_s": None, **(shown or {})}
