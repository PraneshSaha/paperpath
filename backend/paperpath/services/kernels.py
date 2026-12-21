"""Notebook kernel sessions (docs/phases/M9b.md §9b.2–§9b.4): on this Mac (M9b-1b), an SSH host (M9b-2b) or a
RunPod pod (M9b-2c).

A session is a detached supervisor (`runners/_pp_kernel.py`) running ipykernel in the notebook environment.
PaperPath talks to it only through its files, with `_pp_kcli`: requests in, output lines out, control
files, `state.json`. So closing PaperPath, or the laptop sleeping, never stops a kernel; the next start
follows it again (`boot`). Each step (poll, put, ctl) is one function of a *link*: in-process on this Mac
(`LocalLink`), one `_pp_kcli` call over the shared ssh connection on a host (`SshLink`).

- A request is recorded in `notebook_requests` **before** its file is written. Its output is rebuilt from
  every byte of its out file seen so far (a follower starts from 0) and *replaces* the cell's outputs, so a
  reattach can't duplicate or drop output.
- A session is **lost** when its heartbeat stops moving for `LOST_AFTER_S` of this server's monotonic time
  (a sleeping Mac doesn't count) and `state.json` has no end. Its cells' outputs are kept and shown stale.
  A host that doesn't answer for `UNREACHABLE_S` shows as **unreachable** (not lost: the kernel may be
  fine); that time doesn't count towards lost, and past the deadline it's lost.
- On a host the experiment's files (the run snapshot rule) go to `kernels/<id>/work/`, the kernel's
  folder; Push files sends what changed (never deletes), Pull outputs brings `outputs/` into
  `sessions/<id>/outputs/`, and the end of a session pulls once and brings its volumes home.
- An ended session writes one journal entry (kind `session`) when it ran any cell.
- A paid session (RunPod) is confirmed like a paid run: its worst case (rate × deadline) is held against the
  monthly cap from the insert; the pod is acquired and released by the runs' backend (`remote_runs`), and its
  transfers go under the pod's heartbeat. Every poll touches `.heartbeat`, and the pod's dead-man counts a live
  supervisor as busy, so the kernel outlives PaperPath being closed and the pod ends a grace after the kernel.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from paperpath.runners import _pp_kcli as kcli
from paperpath.runners import base, envs, remote, runpod
from paperpath.runners.proc import scrubbed_env
from paperpath.services import experiments as ex
from paperpath.services import notebooks as nbs
from paperpath.services import remote_runs, volume_sync, volumes

log = logging.getLogger(__name__)

KERNEL_PINS = ("ipykernel==7.4.0", "jupyter_client==8.10.0")
SID = re.compile(r"^nbs-[0-9a-f]{12}$")
IDLE_S = int(os.environ.get("PAPERPATH_NB_IDLE_S", str(2 * 3600)))  # scenario runs shorten it
DEADLINE_S = int(os.environ.get("PAPERPATH_NB_DEADLINE_S", str(12 * 3600)))  # an SSH session's hard end
LOST_AFTER_S = float(os.environ.get("PAPERPATH_NB_LOST_S", "35"))
UNREACHABLE_S = float(os.environ.get("PAPERPATH_NB_UNREACHABLE_S", "20"))
# a few heartbeats fit in the lost window, whatever it is set to
HEARTBEAT_S = min(float(os.environ.get("PAPERPATH_NB_HEARTBEAT_S", "10")), LOST_AFTER_S / 3.5)
OPS = ("interrupt", "restart", "keepalive", "stop", "restart_run_all")
KINDS = ("local", "ssh", "runpod")  # Modal sessions come in M9b-3
SYNC_RESERVE_S = 300  # a paid kernel ends this long (or the volumes' reserve) before its pod, to pull first
POD_CHECK_S = 30.0  # while a pod doesn't answer, ask RunPod whether it still exists this often
OUTPUTS_MB = ex.MAX_OUTPUTS // 1024**2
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
    """The kernel's folder on this Mac (a remote session's staging copy and its log)."""
    if not SID.match(sid):
        raise ValueError("bad session id")
    return ex.folder(home, eid) / ".paperpath" / "kernels" / sid


# ---- links: how PaperPath reaches a kernel's files ---------------------------------------------------
Polled = dict[str, Any]  # {"state": dict | None, "out": [[gen, seq, offset, bytes], …]}


class LocalLink:
    """This Mac: `_pp_kcli` called in-process."""

    delays = (0.3, 0.3, 1.0)  # seconds between polls: bytes arriving, busy without bytes, idle

    def __init__(self, k: Path) -> None:
        self.k = str(k)

    async def poll(self, wants: list[list[int]]) -> Polled:
        return await asyncio.to_thread(kcli.poll, self.k, wants)

    async def put(self, gen: int, reqs: list[dict[str, Any]]) -> None:
        def go() -> None:
            for r in reqs:
                kcli.put(self.k, gen, r)

        await asyncio.to_thread(go)

    async def ctl(self, op: str) -> None:
        await asyncio.to_thread(kcli.ctl, self.k, op)


class SshLink:
    """A host: one `_pp_kcli` call per step over the shared ssh connection (§9b.4); 500 ms while bytes
    arrive, backing off to 2 s when none do, 5 s idle. A failed ssh raises remote.RemoteError."""

    delays = (0.5, 2.0, 5.0)

    def __init__(self, t: remote.Target, env_hash: str, sid: str, *, beat: bool = False) -> None:
        if not SID.match(sid):
            raise ValueError("bad session id")
        self.t = t
        self.py = volume_sync.python_for(t, env_hash)
        self.kd = f"{remote.qbase(t)}/kernels/{sid}"
        # a pod: every call also touches the dead-man's `.heartbeat` (PaperPath is there), in the same ssh call
        self.pre = f"touch {remote.qbase(t)}/.heartbeat; " if beat else ""

    async def _cli(self, cmd: str, *args: str | int, input_: bytes | None = None) -> remote.Out:
        q = " ".join(shlex.quote(str(a)) for a in args)
        o = await remote.sh(
            self.t,
            f"{self.pre}{self.py} {self.kd}/_pp_kcli.py {cmd} {self.kd} {q}",
            input_=input_,
            timeout_s=30,
        )
        if o.returncode == 124:
            raise remote.RemoteError(f"{self.t.host} didn't answer in time.")
        return o

    async def poll(self, wants: list[list[int]]) -> Polled:
        o = await self._cli("poll", input_=json.dumps(wants).encode())
        if o.returncode:  # reachable, but the kernel's folder isn't there (or can't be read): no state
            return {"state": None, "out": []}
        r = json.loads(o.stdout)
        out = []
        for x in r.get("out") or []:
            g, q, off, b = x
            if all(isinstance(v, int) and not isinstance(v, bool) for v in (g, q, off)) and isinstance(
                b, str
            ):
                out.append([g, q, off, base64.b64decode(b, validate=True)])
        st = r.get("state")
        return {"state": st if isinstance(st, dict) else None, "out": out}

    async def put(self, gen: int, reqs: list[dict[str, Any]]) -> None:
        o = await self._cli("put", int(gen), input_=json.dumps(reqs).encode())
        if o.returncode:
            raise remote.RemoteError(f"Sending the cells to {self.t.host} failed: {o.stderr.strip()[-300:]}")

    async def ctl(self, op: str) -> None:
        if op not in kcli.CTL_OPS:
            raise ValueError("bad control")
        o = await self._cli("ctl", op)
        if o.returncode:
            raise remote.RemoteError(f"Sending {op} to {self.t.host} failed: {o.stderr.strip()[-300:]}")


Link = LocalLink | SshLink


# ---- reading ------------------------------------------------------------------------------------------
_COLS = (
    "id, experiment_id, notebook, runner_id, kind, status, end_reason, env_hash, idle_timeout_s, gen, "
    "started_at, ended_at, last_activity_at, ref_json, deadline_at, price_per_hr, cost_actual"
)


def _row(r: Any) -> dict[str, Any]:
    keys = [k.strip() for k in _COLS.split(",")]
    return dict(zip(keys, r, strict=True))


def _ref(s: dict[str, Any]) -> dict[str, Any]:
    v = json.loads(s.get("ref_json") or "{}")
    return v if isinstance(v, dict) else {}


def session(c: sqlite3.Connection, sid: str) -> dict[str, Any] | None:
    r = c.execute(f"SELECT {_COLS} FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
    return _row(r) if r else None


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


def runner_label(c: sqlite3.Connection, s: dict[str, Any]) -> str:
    if s["kind"] == "local":
        return "This Mac"
    if s["kind"] in remote_runs.PROVIDER_NAMES:
        return remote_runs.PROVIDER_NAMES[s["kind"]]
    r = c.execute("SELECT name FROM runners WHERE id = ?", (s["runner_id"],)).fetchone()
    return str(r[0]) if r else s["kind"]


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
        self.eids: dict[str, str] = {}  # sid → experiment, for the session log
        self._vs: Any = None
        self.closing = False
        self.wake: dict[str, asyncio.Event] = {}  # sid → set when cells are sent, to cut the follower's wait
        self._costed: dict[str, float] = {}  # sid → when its cost so far was last written

    # -- lifecycle --
    async def boot(self) -> None:
        with self.rt.db.read() as c:
            rows = [
                _row(r) for r in c.execute(f"SELECT {_COLS} FROM notebook_sessions WHERE status != 'ended'")
            ]
        for s in rows:
            if s["kind"] != "local" and not _ref(s).get("spawned"):  # PaperPath closed while it was starting
                await self._failed(
                    s["id"],
                    s["experiment_id"],
                    s["notebook"],
                    "PaperPath closed while the kernel was starting.",
                )
                continue
            log.info("following notebook kernel %s again (%s/%s)", s["id"], s["experiment_id"], s["notebook"])
            self._follow(s["id"], s["experiment_id"], s["notebook"])

    async def shutdown(self) -> None:
        self.closing = True  # a start cut off here is ended `failed` at the next boot (and its pod released)
        for t in self.tasks.values():
            t.cancel()
        for t in list(self.tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self.tasks.clear()

    def _follow(self, sid: str, eid: str, nb: str) -> None:
        self.eids[sid] = eid
        if sid not in self.tasks or self.tasks[sid].done():
            self.tasks[sid] = asyncio.create_task(self._poll(sid, eid, nb))

    def _link(self, s: dict[str, Any]) -> Link:
        if s["kind"] == "local":
            return LocalLink(kdir(self.home, s["experiment_id"], s["id"]))
        if s["kind"] in ("ssh", "runpod"):
            return SshLink(
                remote_runs._target(self.home, _ref(s)), s["env_hash"], s["id"], beat=s["kind"] == "runpod"
            )
        raise KernelError(f"Kernels on {s['kind']} aren't supported yet.", 409)

    def _live(self, eid: str, notebook: str) -> dict[str, Any]:
        with self.rt.db.read() as c:
            s = live(c, eid, notebook)
        if s is None:
            raise KernelError("There's no kernel running for this notebook.", 409)
        return s

    def line(self, lease: str, s: str) -> None:
        """A line of the session's log (its start, install and volume steps; VolumeSync writes here too)."""
        eid = self.eids.get(lease)
        if eid:
            p = kdir(self.home, eid, lease) / "session.log"
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                f.write(s + "\n")
        log.info("notebook kernel %s: %s", lease, s[:300])

    def _drv(self) -> Any:
        """The runs' remote driver: its backends acquire and release a session's machine (M9b-2a)."""
        return self.rt.parts["impl"].remote

    def _paid(self, s: dict[str, Any]) -> bool:
        return bool(getattr(self._drv().backends.get(s["kind"]), "paid", False))

    def _vols(self) -> Any:
        """Volume sync for sessions on hosts: the runs' cache locks, this manager's log (M9c-1)."""
        if self._vs is None:
            self._vs = volume_sync.VolumeSync(self)
            self._vs.locks = self.rt.parts["impl"].remote.vols.locks
        return self._vs

    # -- starting --
    async def start(
        self, eid: str, notebook: str, *, run_all: bool = False, runner_id: str = "local",
        confirm: dict[str, Any] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """`run_all`: once it's ready, run every code cell (Restart and run all after a lost kernel).
        `confirm`: a paid machine's confirmation (machine, budget, total, session {idle_minutes,
        deadline_minutes}), held against the monthly cap in the insert, as a paid run's is."""
        home = self.home
        nbs.path(home, eid, notebook)  # inside the folder, not a link
        if not (ex.folder(home, eid) / notebook).is_file():
            raise KernelError("That notebook doesn't exist.", 404)
        async with self.rt.db.write() as c:
            ex.get(c, home, eid)
            runner = remote_runs.runner_row(c, runner_id)
            kind = runner["kind"]
            if runner["is_archived"]:
                raise KernelError("That machine was removed.", 409)
            if kind not in KINDS:
                raise KernelError(f"Kernels on {runner['name']} come in a later step.", 409)
            env = session_env(c, home, eid)
            if kind == "local" and (not env["state"] or env["state"]["status"] != "ready"):
                raise KernelError("Install the notebook's packages first.", 409)
            paid = bool(self._drv().backend(kind).paid)
            if paid and not confirm:
                raise KernelError(
                    f"A kernel on {runner['name']} needs your confirmation of its cost first.", 409
                )
            idle_s, deadline_s = IDLE_S, DEADLINE_S
            if paid:  # the confirmation's idle limit and deadline (§9b.3)
                lim = remote_runs.session_limits((confirm or {}).get("session"))
                idle_s, deadline_s = lim["idle_s"], lim["deadline_s"]
            sid = f"nbs-{uuid.uuid4().hex[:12]}"
            ref: dict[str, Any] | None = (
                {"kind": kind, "runner_id": runner_id, "target": runner["config"]}
                if kind != "local"
                else None
            )
            deadline = (
                (datetime.now(UTC) + timedelta(seconds=deadline_s)).isoformat() if kind != "local" else None
            )
            try:
                c.execute(
                    "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, "
                    "idle_timeout_s, gen, started_at, last_activity_at, ref_json, deadline_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, eid, notebook, runner_id, kind, "starting", env["hash"], idle_s, 0, _now(), _now(),
                     json.dumps(ref) if ref else None, deadline),
                )  # fmt: skip
            except sqlite3.IntegrityError:
                raise KernelError("A kernel is already running for this notebook.", 409) from None
            # a paid one: the confirmed machine, its worst case held against the cap from now
            if paid and ref is not None:
                ref["confirm"] = remote_runs.admit(c, base.Owner.experiment(eid), runner, sid, confirm or {})
                c.execute("UPDATE notebook_sessions SET ref_json = ? WHERE id = ?", (json.dumps(ref), sid))
            try:  # the experiment's volumes, as for its runs (M9c-1)
                atts = volumes.attach(c, home, session_id=sid, eid=eid)
            except volumes.VolumeError as e:
                raise KernelError(str(e), e.status) from None
            label = runner_label(c, {"kind": kind, "runner_id": runner_id})
        self.eids[sid] = eid
        v = {
            "id": sid,
            "status": "starting",
            "runner": label,
            "runner_id": runner_id,
            "kind": kind,
            "idle_limit_s": idle_s,
            "deadline_at": deadline,
            "paid": paid,
        }
        if kind != "local":
            self.view[sid] = {**v, "step": "Starting a pod…" if paid else "Connecting…"}
            self.tasks[f"start:{sid}"] = asyncio.create_task(self._start_remote(sid, eid, notebook, run_all))
            self._publish(eid, notebook, self.view[sid])
            return {"id": sid}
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
            self._after_restart(eid, notebook, sid, -1)
        self._publish(eid, notebook, v)
        return {"id": sid}

    def _config(
        self, cwd: str, extra_env: dict[str, str], sid: str, deadline_at: float | None = None,
        idle_s: int = IDLE_S,
    ) -> bytes:  # fmt: skip
        cfg = {"cwd": cwd, "idle_s": idle_s, "clock": "monotonic", "heartbeat_s": HEARTBEAT_S,
               "deadline_at": deadline_at, "env": {"PAPERPATH_SESSION": sid, **extra_env}}  # fmt: skip
        return json.dumps(cfg).encode()

    def _spawn(self, eid: str, sid: str, h: str, extra_env: dict[str, str] | None = None) -> None:
        k = kdir(self.home, eid, sid)
        k.mkdir(parents=True)
        for f in ("_pp_kernel.py", "_pp_kcli.py"):
            shutil.copy2(_SRC / f, k / f)
        (k / "config.json").write_bytes(self._config(str(ex.folder(self.home, eid)), extra_env or {}, sid))
        env_dir = envs.env_dir(self.home, h)
        with (k / "supervisor.out").open("ab") as out:
            subprocess.Popen(
                [str(envs.python_of(env_dir)), str(k / "_pp_kernel.py"), str(k)],
                cwd=ex.folder(self.home, eid), env=scrubbed_env(env_dir), stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
            )  # fmt: skip

    def _stage(self, eid: str, sid: str) -> Path:
        """A host's copy of the experiment (the run snapshot rule), in the local kernel folder: `work/`,
        with an empty `outputs/` for the kernel to write into."""
        k = kdir(self.home, eid, sid)
        (k / "work").mkdir(parents=True, exist_ok=True)
        ex.snapshot(ex.folder(self.home, eid), k / "work")
        (k / "work" / "outputs").mkdir(exist_ok=True)
        return k

    def _step(self, sid: str, eid: str, notebook: str, text: str) -> None:
        self.line(sid, text)
        if sid in self.view:
            self.view[sid] = {**self.view[sid], "step": text}
            self._publish(eid, notebook, self.view[sid])

    async def _start_remote(self, sid: str, eid: str, notebook: str, run_all: bool) -> None:
        """Get the machine (a paid one: acquire the pod, as a run does), connect, install the session env (the
        first time), copy the files and volumes, start the supervisor detached; then follow it. Every transfer
        goes under a pod's heartbeat. Any failure ends the session `failed`, saying why (and releases a pod);
        Stop while starting ends it `stopped`."""
        with self.rt.db.read() as c:
            s = session(c, sid)
            runner = remote_runs.runner_row(c, s["runner_id"]) if s else None
        assert s is not None and runner is not None
        ref = _ref(s)
        drv = self._drv()
        be = drv.backend(s["kind"])
        try:
            if be.paid:
                self._step(sid, eid, notebook, f"Starting a pod on {runner['name']}…")
                spec = base.RunSpec(run_id=sid, owner=base.Owner.experiment(eid), kind="command",
                                    materialise=lambda _d: None, cmd=[], env={}, env_hash=s["env_hash"],
                                    requirements=[], timeout_s=float(s["idle_timeout_s"]))  # fmt: skip
                t = await be.acquire(sid, spec, runner, ref, ref.get("confirm") or {}, asyncio.Event())
                # the kernel ends before its pod, leaving time to pull outputs/ and bring volumes home
                pod_end = datetime.fromisoformat(ref["deadline"])
                k_end = pod_end - timedelta(seconds=max(SYNC_RESERVE_S, float(ref.get("reserve_s") or 0)))
                async with self.rt.db.write() as c:
                    c.execute(
                        "UPDATE notebook_sessions SET deadline_at = ? WHERE id = ?", (k_end.isoformat(), sid)
                    )
                s["deadline_at"] = k_end.isoformat()
                if sid in self.view:
                    self.view[sid] = {**self.view[sid], "deadline_at": s["deadline_at"]}
            else:
                t = remote_runs._target(self.home, ref)
            async with drv.beating(be, t):
                await self._set_up(sid, eid, notebook, s, ref, be, t)
        except asyncio.CancelledError:
            if self.closing:
                raise  # PaperPath is closing: the next boot ends it `failed` and releases its machine
            await self._failed(sid, eid, notebook, "Stopped while the kernel was starting.", reason="stopped")
            return
        except Exception as e:
            known = (remote.RemoteError, ex.ExperimentError, volumes.VolumeError, remote_runs.RunnerError,
                     runpod.RunPodError)  # fmt: skip
            msg = str(e) if isinstance(e, known) else f"The kernel couldn't start ({type(e).__name__})."
            log.warning("notebook kernel %s didn't start: %s", sid, e, exc_info=not isinstance(e, known))
            await self._failed(sid, eid, notebook, msg)
            return
        self._follow(sid, eid, notebook)
        if run_all:
            self._after_restart(eid, notebook, sid, -1)

    async def _set_up(
        self, sid: str, eid: str, notebook: str, s: dict[str, Any], ref: dict[str, Any], be: Any, t: remote.Target
    ) -> None:  # fmt: skip
        """The steps after the machine is there, for every host kind (common to SSH hosts and pods)."""
        self._step(sid, eid, notebook, f"Connecting to {t.host}…")
        await be.ready(sid, t)
        self._step(sid, eid, notebook, f"Getting the environment ready on {t.host}…")
        reqs = session_reqs(self.home, eid)
        await remote.ensure_env(t, s["env_hash"], reqs, envs.PYTHON_VERSION, lambda x: self.line(sid, x))
        self._step(sid, eid, notebook, f"Copying the experiment to {t.host}…")
        k = await asyncio.to_thread(self._stage, eid, sid)
        for f in ("_pp_kernel.py", "_pp_kcli.py"):
            shutil.copy2(_SRC / f, k / f)
        vol_env = await self._vols().attach(t, sid, s["runner_id"], direct=s["kind"] == "runpod")
        # a volume's path is relative to the run folder ({run}); a kernel's folder is as deep
        vol_env = {n: v.replace("{run}", "{kdir}") for n, v in vol_env.items()}
        deadline = datetime.fromisoformat(s["deadline_at"]).timestamp()
        (k / "config.json").write_bytes(
            self._config("work", vol_env, sid, deadline, int(s["idle_timeout_s"]))
        )
        await remote.push_tree(t, k, f"kernels/{sid}", excludes=("session.log",))
        link = SshLink(t, s["env_hash"], sid)
        if vol_env:  # work/volumes/<name>, as runs have volumes/<name>
            await remote.sh(t, f"ln -sfn ../../../runs/{sid}/volumes {link.kd}/work/volumes", timeout_s=30)
        self._step(sid, eid, notebook, f"Starting the kernel on {t.host}…")
        await remote.start_detached(t, link.kd, "rm -f state.json", f"{link.py} {link.kd}/_pp_kernel.py {link.kd}",
                                    "supervisor.out", "state.json")  # fmt: skip
        ref["spawned"] = True
        async with self.rt.db.write() as c:
            c.execute("UPDATE notebook_sessions SET ref_json = ? WHERE id = ?", (json.dumps(ref), sid))

    async def _failed(self, sid: str, eid: str, notebook: str, msg: str, reason: str = "failed") -> None:
        """A session that never got going: ended `failed` with the reason, which the toolbar shows (or
        `stopped`, when you stopped it while starting). A pod it got is released and billed."""
        self.line(sid, msg)
        async with self.rt.db.write() as c:
            s = session(c, sid)
            ref = _ref(s) if s else {}
            ref["error"] = msg
            c.execute("UPDATE notebook_sessions SET status = 'ended', end_reason = ?, ended_at = ?, ref_json = ? "
                      "WHERE id = ? AND status != 'ended'", (reason, _now(), json.dumps(ref), sid))  # fmt: skip
        self.view.pop(sid, None)
        with contextlib.suppress(Exception):  # nothing came back: every attached version is unchanged
            await self._vols().leftover(sid)
        if s is not None and self._paid(s):
            await self._release(s)
        self._publish(eid, notebook, None)

    async def _release(self, s: dict[str, Any]) -> None:
        """A paid session's machine: terminated (if it's still there) and its cost added to the month."""
        try:
            await self._drv().backend(s["kind"]).release(s["id"])
        except Exception:
            log.warning("notebook kernel %s: releasing its machine failed", s["id"], exc_info=True)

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
        link = self._link(s)
        st = (await self._reach(link, s))["state"] or {}
        gen = int(st.get("gen", s["gen"]))
        bid = uuid.uuid4().hex[:10] if batch else ""
        async with self.rt.db.write() as c:
            top = c.execute(
                "SELECT MAX(seq) FROM notebook_requests WHERE session_id = ? AND gen = ?", (s["id"], gen)
            ).fetchone()
            seq = (top[0] + 1) if top and top[0] is not None else 0
            reqs = [{"seq": seq + i, "batch": bid or f"one-{seq + i}", "cell_id": x["id"], "code": x["source"]}
                    for i, x in enumerate(code)]  # fmt: skip
            try:
                for r in reqs:
                    kcli.encode(r)
            except ValueError as e:
                raise KernelError(str(e), 413) from None
            for r in reqs:
                c.execute(
                    "INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) VALUES (?,?,?,?,?,?,?)",
                    (s["id"], gen, r["seq"], r["batch"], r["cell_id"], "queued", _now()),
                )
            c.execute("UPDATE notebook_sessions SET gen = ? WHERE id = ?", (gen, s["id"]))
        try:  # recorded first, then written: a crash in between is reconciled as aborted
            await link.put(gen, reqs)
        except remote.RemoteError as e:
            async with self.rt.db.write() as c:
                c.execute("UPDATE notebook_requests SET state = 'aborted', finished_at = ? WHERE session_id = ? AND gen = ? "
                          "AND seq >= ? AND state = 'queued'", (_now(), s["id"], gen, seq))  # fmt: skip
            raise KernelError(str(e), 502) from None
        self._publish(eid, notebook, None)
        self._poke(s["id"])  # the follower may be in its idle wait: the first output shouldn't wait for it
        return len(reqs)

    async def _reach(self, link: Link, s: dict[str, Any]) -> Polled:
        try:
            return await link.poll([])
        except remote.RemoteError as e:
            raise KernelError(f"Can't reach the kernel: {e}", 502) from None

    async def control(self, eid: str, notebook: str, op: str) -> None:
        if op not in OPS:
            raise KernelError("Unknown kernel action.", 422)
        s = self._live(eid, notebook)
        if s["kind"] != "local" and not _ref(s).get("spawned"):
            if op != "stop":
                raise KernelError("The kernel is still starting.", 409)
            task = self.tasks.get(f"start:{s['id']}")  # stop the start: a pod it got is released
            if task is not None and not task.done():
                task.cancel()
                return
            await self._failed(
                s["id"], eid, notebook, "Stopped while the kernel was starting.", reason="stopped"
            )
            return
        link = self._link(s)
        try:
            if op == "stop":
                await link.ctl("shutdown")
            elif op == "restart_run_all":
                old_gen = int(((await link.poll([]))["state"] or {}).get("gen", 0))  # before the restart
                await link.ctl("restart")
                self._after_restart(eid, notebook, s["id"], old_gen)
            else:
                await link.ctl(op)
        except remote.RemoteError as e:
            if op == "stop" and self._paid(s):  # it can't be reached: stop the machine itself (§9b.3)
                f = self.tasks.pop(s["id"], None)
                if f is not None:
                    f.cancel()
                await self._end(s["id"], eid, notebook, "stopped")
                return
            raise KernelError(f"Can't reach the kernel: {e}", 502) from None

    def _after_restart(self, eid: str, notebook: str, sid: str, old_gen: int) -> None:
        self.tasks[f"rerun:{sid}"] = asyncio.create_task(
            self._run_all_after_restart(eid, notebook, sid, old_gen)
        )

    async def _run_all_after_restart(self, eid: str, notebook: str, sid: str, old_gen: int) -> None:
        with self.rt.db.read() as c:
            s = session(c, sid)
        if s is None:
            return
        link = self._link(s)
        end = time.monotonic() + 120
        while time.monotonic() < end:
            with contextlib.suppress(remote.RemoteError):
                st = (await link.poll([]))["state"] or {}
                if not st.get("alive", True):
                    return
                if int(st.get("gen", 0)) > old_gen and st.get("ready"):
                    try:
                        await self.run(eid, notebook, None, batch=True)
                    except KernelError as e:
                        log.info("run all after restart: %s", e)
                    return
            await asyncio.sleep(0.25 if isinstance(link, LocalLink) else 0.5)

    # -- files on a host --
    def _remote(self, eid: str, notebook: str) -> tuple[dict[str, Any], remote.Target]:
        s = self._live(eid, notebook)
        if s["kind"] == "local":
            raise KernelError(
                "This kernel runs in the experiment folder itself: there's nothing to copy.", 409
            )
        if not _ref(s).get("spawned"):
            raise KernelError("The kernel is still starting.", 409)
        return s, remote_runs._target(self.home, _ref(s))

    async def push(self, eid: str, notebook: str) -> list[str]:
        """Send the experiment's files that changed since they were last sent (never deletes there)."""
        s, t = self._remote(eid, notebook)
        k = await asyncio.to_thread(self._stage, eid, s["id"])
        try:
            return await remote.push_tree(t, k / "work", f"kernels/{s['id']}/work")
        except remote.RemoteError as e:
            raise KernelError(str(e), 502) from None

    async def pull(self, eid: str, notebook: str) -> list[str]:
        s, t = self._remote(eid, notebook)
        got = await self._pull_outputs(s, t)
        if got is None:
            raise KernelError(f"Couldn't bring outputs/ back from {t.host}.", 502)
        return got

    async def _pull_outputs(self, s: dict[str, Any], t: remote.Target) -> list[str] | None:
        """The kernel's `outputs/` into the experiment's `sessions/<id>/outputs/` (files over 200 MB stay)."""
        dst = ex.folder(self.home, s["experiment_id"]) / "sessions" / s["id"] / "outputs"
        got = await remote.pull_tree(t, f"kernels/{s['id']}/work/outputs/", dst, max_mb=OUTPUTS_MB)
        if got is not None:
            self.line(s["id"], f"Pulled outputs/ from {t.host}: {len(got)} file(s).")
        return got

    # -- following --
    async def _poll(self, sid: str, eid: str, notebook: str) -> None:
        with self.rt.db.read() as c:
            s = session(c, sid)
            label = runner_label(c, s) if s else ""
        if s is None or s["status"] == "ended":
            return
        try:
            link = self._link(s)
            fast, slow, idle = link.delays
            bufs: dict[tuple[int, int], bytearray] = {}
            seen_hb: float | None = None
            seen_at = time.monotonic()
            failing: float | None = None
            asked = 0.0  # when RunPod was last asked whether an unreachable pod still exists
            delay = fast
            while True:
                open_reqs = self._open(sid)
                try:
                    r = await link.poll([[g, q, len(bufs.get((g, q), b""))] for g, q, _c, _s in open_reqs])
                except remote.RemoteError as e:
                    now = time.monotonic()
                    failing = failing if failing is not None else now
                    if now - failing >= UNREACHABLE_S:
                        self._unreachable(sid, eid, notebook, s, label, str(e))
                        if self._paid(s) and now - asked >= POD_CHECK_S:  # §R 12: check the pod first
                            asked = now
                            pod = _ref(s).get("pod_id")
                            be = self._drv().backend(s["kind"])
                            if pod and await be.gone(pod):
                                await self._end(sid, eid, notebook, "lost")
                                return
                    if s["deadline_at"] and datetime.now(UTC) > datetime.fromisoformat(
                        s["deadline_at"]
                    ) + timedelta(seconds=LOST_AFTER_S):
                        await self._end(sid, eid, notebook, "lost")
                        return
                    await asyncio.sleep(idle)
                    continue
                if failing is not None:  # back: the time it couldn't be seen doesn't count towards lost
                    failing, seen_at = None, time.monotonic()
                st = r["state"]
                if st is not None and st.get("heartbeat") != seen_hb:
                    seen_hb, seen_at = st.get("heartbeat"), time.monotonic()
                got = await self._apply_outputs(sid, eid, notebook, open_reqs, r["out"], bufs)
                if st is not None and st.get("alive") is False:
                    with contextlib.suppress(remote.RemoteError):  # the last bytes
                        open_reqs = self._open(sid)
                        r = await link.poll(
                            [[g, q, len(bufs.get((g, q), b""))] for g, q, _c, _s in open_reqs]
                        )
                        await self._apply_outputs(sid, eid, notebook, open_reqs, r["out"], bufs)
                    await self._end(
                        sid, eid, notebook, str(st.get("end_reason") or "crashed"), st.get("ended_at")
                    )
                    return
                if time.monotonic() - seen_at > LOST_AFTER_S:
                    await self._end(sid, eid, notebook, "lost")
                    return
                if st is not None:
                    await self._update(sid, eid, notebook, s, label, st)
                busy = bool(st and st.get("busy")) or bool(open_reqs)
                delay = fast if got else (min(slow, delay * 2) if busy else idle)
                await self._nap(sid, delay)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("notebook kernel %s: follower failed", sid)

    async def _nap(self, sid: str, delay: float) -> None:
        """The follower's wait between polls, cut short when cells are sent (`_poke`)."""
        ev = self.wake.setdefault(sid, asyncio.Event())
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(ev.wait(), delay)
        ev.clear()

    def _poke(self, sid: str) -> None:
        self.wake.setdefault(sid, asyncio.Event()).set()

    def _open(self, sid: str) -> list[tuple[int, int, str, str]]:
        with self.rt.db.read() as c:
            return [tuple(r) for r in c.execute(
                "SELECT gen, seq, cell_id, state FROM notebook_requests WHERE session_id = ? AND state IN ('queued','running') "
                "ORDER BY gen, seq", (sid,))]  # fmt: skip

    def _base(self, sid: str, s: dict[str, Any], label: str) -> dict[str, Any]:
        return {"id": sid, "runner": label, "runner_id": s["runner_id"], "kind": s["kind"], "idle_limit_s": s["idle_timeout_s"],
                "deadline_at": s["deadline_at"], **paid_view(s)}  # fmt: skip

    def _unreachable(
        self, sid: str, eid: str, notebook: str, s: dict[str, Any], label: str, why: str
    ) -> None:
        last = self.view.get(sid) or {}
        if last.get("status") == "unreachable":
            return
        self.view[sid] = {**self._base(sid, s, label), "gen": last.get("gen", s["gen"]), "status": "unreachable",
                          "since": _now(), "error": why}  # fmt: skip
        log.info("notebook kernel %s: can't reach it (%s)", sid, why)
        self._publish(eid, notebook, self.view[sid])

    async def _update(
        self, sid: str, eid: str, notebook: str, s: dict[str, Any], label: str, st: dict[str, Any]
    ) -> None:
        status = "busy" if st.get("busy") else ("idle" if st.get("ready") else "starting")
        idle_in = st.get("idle_in_s")
        now_in = round(float(idle_in)) if isinstance(idle_in, (int, float)) else None
        v: dict[str, Any] = {
            **self._base(sid, s, label),
            "status": status,
            "gen": int(st.get("gen", 0)),
            "idle_in_s": now_in,
        }
        last = self.view.get(sid)
        was_in = last.get("idle_in_s") if last else None
        tick = now_in is not None and now_in < 330 and (int(was_in or 0) // 5 != now_in // 5)  # the countdown
        tick = tick or (now_in is not None and was_in is not None and now_in > int(was_in) + 5)  # Keep alive
        if s.get("price_per_hr") and time.monotonic() - self._costed.get(sid, 0) > 60:
            self._costed[sid] = time.monotonic()  # what it has cost so far, for the month's spend
            async with self.rt.db.write() as c:
                row = session(c, sid)
                if row is not None and row["status"] != "ended":
                    c.execute(
                        "UPDATE notebook_sessions SET cost_actual = ? WHERE id = ?", (session_cost(row), sid)
                    )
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
        self, sid: str, eid: str, notebook: str, open_reqs: list[tuple[int, int, str, str]],
        out: list[list[Any]], bufs: dict[tuple[int, int], bytearray],
    ) -> bool:  # fmt: skip
        """Add the new bytes to each open request's buffer and rebuild its outputs from the whole of it.
        Returns whether any bytes arrived."""
        reqs = {(g, q): (cell_id, state) for g, q, cell_id, state in open_reqs}
        grown = []
        for g, q, off, data in out:
            key = (g, q)
            if key not in reqs or not data:
                continue
            b = bufs.setdefault(key, bytearray())
            if off != len(b):  # not the bytes asked for: ask again next time
                continue
            b += data
            grown.append(key)
        for gen, seq in grown:
            cell_id, state = reqs[(gen, seq)]
            lines = []
            for ln in bytes(bufs[(gen, seq)]).splitlines():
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
            if done:
                bufs.pop((gen, seq), None)
            if res:
                self.rt.bus.publish("notebook.changed", experiment_id=eid, path=notebook, rev=res[0])
            elif done:
                self._publish(eid, notebook, None)
        return bool(grown)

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

    async def _end(
        self, sid: str, eid: str, notebook: str, reason: str, kernel_ended: float | None = None
    ) -> None:
        """Mark it ended (the toolbar frees at once), then wrap up. `kernel_ended`: when the supervisor says
        the kernel ended (its clock). A paid session's billing is bounded by what is known (§R 12): a grace
        after the kernel's end, or, lost while nothing was queued, its idle end plus the grace."""
        reason = reason if reason in ("stopped", "idle", "deadline", "crashed", "lost") else "crashed"
        async with self.rt.db.write() as c:
            before = session(c, sid)
            if before is None or before["status"] == "ended":
                return  # ended already (a Stop that couldn't reach it, and the follower, both end it)
            (open_n,) = c.execute(
                "SELECT COUNT(*) FROM notebook_requests WHERE session_id = ? AND state IN ('queued','running')",
                (sid,),
            ).fetchone()
            ref = _ref(before)
            if before.get("price_per_hr"):
                grace = float(ref.get("grace_s") or runpod.GRACE_S)
                bound = None
                if isinstance(kernel_ended, (int, float)) and not isinstance(kernel_ended, bool):
                    bound = datetime.fromtimestamp(float(kernel_ended), UTC) + timedelta(seconds=grace)
                elif reason == "lost" and not open_n and before["last_activity_at"]:
                    bound = datetime.fromisoformat(before["last_activity_at"]) + timedelta(
                        seconds=float(before["idle_timeout_s"]) + grace
                    )
                if bound is not None:
                    ref["bill_bound"] = bound.isoformat()
            c.execute(
                "UPDATE notebook_sessions SET status = 'ended', end_reason = ?, ended_at = ?, ref_json = ? WHERE id = ? AND status != 'ended'",
                (reason, _now(), json.dumps(ref), sid),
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
            s = session(c, sid)
        self.view.pop(sid, None)
        log.info("notebook kernel %s ended: %s", sid, reason)
        self._publish(eid, notebook, None)
        if s is not None and s["kind"] != "local":
            await self._wrap_up(s)
        else:
            try:  # a read-write volume's clone becomes its next version (M9c-1)
                await volumes.release_local(self.rt.db, self.home, sid)
            except Exception:
                log.warning("notebook kernel %s: releasing volumes failed", sid, exc_info=True)
        self.rt.bus.publish("journal.changed", experiment_id=eid)

    async def _wrap_up(self, s: dict[str, Any]) -> None:
        """A host's session has ended: pull outputs/ once, bring its volumes home (§9b.3), all under a pod's
        heartbeat; then a paid machine is released and billed."""
        try:
            await self._bring_home(s)
        finally:
            if self._paid(s):
                await self._release(s)

    async def _bring_home(self, s: dict[str, Any]) -> None:
        sid = s["id"]
        ref = _ref(s)
        try:
            t = remote_runs._target(self.home, ref)
        except (remote.RemoteError, KeyError):
            await self._vols().leftover(sid)
            return
        drv = self._drv()
        async with drv.beating(drv.backend(s["kind"]), t, syncing=True):
            await self._pull_and_sync(s, ref, t)

    async def _pull_and_sync(self, s: dict[str, Any], ref: dict[str, Any], t: remote.Target) -> None:
        sid = s["id"]
        got = None
        if ref.get("spawned"):
            with contextlib.suppress(remote.RemoteError, OSError):
                got = await self._pull_outputs(s, t)
        dst = ex.folder(self.home, s["experiment_id"]) / "sessions" / sid / "outputs"
        here = (
            sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
            if dst.is_dir()
            else []
        )
        ref["pulled"] = here[:100] if got is not None else None  # what outputs/ holds here now
        async with self.rt.db.write() as c:
            c.execute("UPDATE notebook_sessions SET ref_json = ? WHERE id = ?", (json.dumps(ref), sid))
        try:
            await self._vols().final(t, volume_sync.python_for(t, s["env_hash"]), sid)
        except Exception:
            log.warning("notebook kernel %s: bringing volumes home failed", sid, exc_info=True)

    def _publish(self, eid: str, notebook: str, kernel: dict[str, Any] | None) -> None:
        self.rt.bus.publish("notebook.kernel", experiment_id=eid, path=notebook, kernel=kernel)


def session_cost(s: dict[str, Any]) -> float:
    """A paid session's cost to when billing stopped (or now, while it's on)."""
    if not s.get("price_per_hr") or not s.get("started_at"):
        return 0.0
    return remote_runs.run_cost(float(s["price_per_hr"]), s["started_at"], _ref(s))


def paid_view(s: dict[str, Any]) -> dict[str, Any]:
    """The toolbar's money line for a paid session: the machine, its rate and when billing started (the page
    counts the cost so far from these), and the pod's own deadline."""
    if not s.get("price_per_hr"):
        return {"paid": s["kind"] in remote_runs.PROVIDER_NAMES}
    ref = _ref(s)
    return {"paid": True, "machine": ref.get("gpu"), "price_per_hr": s["price_per_hr"],
            "billing_since": s["started_at"], "pod_deadline": ref.get("deadline")}  # fmt: skip


def kernel_view(
    c: sqlite3.Connection, s: dict[str, Any] | None, shown: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The toolbar's kernel: the live session (with the follower's latest state), or the last one when it
    was lost (so the page can offer Restart and run all) or never started on its host (saying why), else
    None."""
    if s is None:
        return None
    base = {"id": s["id"], "runner": runner_label(c, s), "runner_id": s["runner_id"], "kind": s["kind"], "started_at": s["started_at"],
            "idle_limit_s": s["idle_timeout_s"], "gen": s["gen"], "deadline_at": s["deadline_at"], **paid_view(s)}  # fmt: skip
    if s["status"] == "ended":
        if s["end_reason"] == "failed" and _ref(s).get("error"):
            return {
                **base,
                "status": "failed",
                "end_reason": "failed",
                "error": _ref(s)["error"],
                "ended_at": s["ended_at"],
            }
        if s["end_reason"] not in ("lost", "crashed"):
            return None
        out = {**base, "status": "lost", "end_reason": s["end_reason"], "ended_at": s["ended_at"]}
        if s.get("price_per_hr"):  # "billing stopped when the pod ended: $0.31"
            out["cost"] = s["cost_actual"] if s["cost_actual"] is not None else session_cost(s)
        return out
    return {**base, "status": "starting", "idle_in_s": None, **(shown or {})}
