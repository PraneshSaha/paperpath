"""Notebook kernel sessions (docs/phases/M9b.md §9b.2–§9b.4a): on this Mac (M9b-1b), an SSH host (M9b-2b), a
RunPod pod (M9b-2c) or a Modal sandbox (M9b-3).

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
- Modal (§9b.4a, `ModalLink`): no `exec`. Requests go over the sandbox's main process's stdin to the bridge
  (`_pp_mbridge.py`), each recorded first in `notebook_outbox` and sent again until the bridge acknowledges
  it; output and state come back as files on the sessions Volume, read through Modal's API into a mirror of
  the kernel folder here, which the same reader follows. Output arrives in steps of several seconds.
- Packages go into a running kernel (§9b.13) with `_pp_pkgs`, in the kernel, on its machine: `%pip install`
  in a cell, or the requirements notice's Install (a request with the reserved cell id `pp:install` and the
  lines in `pkgs`, never in code). They land in `<kernel dir>/overlay` (Stop removes it), the result comes back
  as an output, and `apply_install` checks it, records the lines the overlay satisfies (`overlay_json`) and
  adds them to requirements.txt.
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
from paperpath.runners import _pp_pkgs as pkgs
from paperpath.runners import base, envs, modal_client, remote, runpod
from paperpath.runners.proc import scrubbed_env
from paperpath.services import code_runs, milestones, remote_runs, volume_sync, volumes
from paperpath.services import experiments as ex
from paperpath.services import notebooks as nbs

log = logging.getLogger(__name__)

KERNEL_PINS = ("ipykernel==7.4.0", "jupyter_client==8.10.0")
KERNEL_FILES = ("_pp_kernel.py", "_pp_kcli.py", "_pp_pkgs.py")  # copied into every kernel folder
INSTALL_CELL = "pp:install"  # the notice's install request: outside notebooks._CELL_ID, so no cell has it
SID = re.compile(r"^nbs-[0-9a-f]{12}$")
IDLE_S = int(os.environ.get("PAPERPATH_NB_IDLE_S", str(2 * 3600)))  # scenario runs shorten it
DEADLINE_S = int(os.environ.get("PAPERPATH_NB_DEADLINE_S", str(12 * 3600)))  # an SSH session's hard end
LOST_AFTER_S = float(os.environ.get("PAPERPATH_NB_LOST_S", "35"))
UNREACHABLE_S = float(os.environ.get("PAPERPATH_NB_UNREACHABLE_S", "20"))
# a few heartbeats fit in the lost window, whatever it is set to
HEARTBEAT_S = min(float(os.environ.get("PAPERPATH_NB_HEARTBEAT_S", "10")), LOST_AFTER_S / 3.5)
OPS = ("interrupt", "restart", "keepalive", "stop", "restart_run_all")
KINDS = ("local", "ssh", "runpod", "modal")
SYNC_RESERVE_S = 300  # a paid kernel ends this long (or the volumes' reserve) before its pod, to pull first
POD_CHECK_S = 30.0  # while a pod doesn't answer, ask RunPod whether it still exists this often
OUTPUTS_MB = ex.MAX_OUTPUTS // 1024**2
# Modal (§9b.4a)
MODAL_STALE_S = float(
    os.environ.get("PAPERPATH_NB_MODAL_STALE_S", "60")
)  # no new state.json this long: ask Modal
MODAL_STOP_S = float(
    os.environ.get("PAPERPATH_NB_MODAL_STOP_S", "90")
)  # Stop waits this long, then terminates
MODAL_PULL_S = 120.0  # Pull outputs waits this long for the sandbox to say it copied outputs/
RESEND_S = 15.0  # an outbox message not acknowledged this long is sent again (60 s for a big one)
STATE_MAX = 64 * 1024  # the most PaperPath reads of the bridge's state.json, and of a part 1 MB (Fable R2-8)
PART_MAX = 1024 * 1024
PARTS_MAX = 20_000
PARTS_AT_ONCE = 8  # parts of one request read in parallel (each read is a few seconds on a slow link)
WRITE_MAX = 1024 * 1024  # one stdin write (Modal buffers 2 MB)
PUSH_MAX = 5 * 1024 * 1024  # Push files to Modal goes over stdin (~250 KB/s, spike F3)
PUSH_CHUNK = 192 * 1024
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


def reqs_delta(
    c: sqlite3.Connection, home: Path, eid: str, s: dict[str, Any] | None
) -> dict[str, Any] | None:
    """How requirements.txt differs from what a live session has (§9b.13), by canonical name: `add` (new
    names), `change` (same name, other line), `remove` (gone), and `installable` (the `add` lines a live
    install takes). A line the session's overlay satisfies counts as there. None when nothing differs."""
    if not s or s["status"] == "ended" or not s.get("env_hash"):
        return None
    row = c.execute("SELECT packages_json FROM impl_envs WHERE hash = ?", (s["env_hash"],)).fetchone()
    try:
        had = json.loads(row[0]) if row else None
        overlay = json.loads(s.get("overlay_json") or "{}")
    except ValueError:
        return None
    if not isinstance(had, list):
        return None
    overlay = overlay if isinstance(overlay, dict) else {}
    before = {pkgs.canon(pkgs.name_of(x)): x for x in had if isinstance(x, str)}
    now = {pkgs.canon(pkgs.name_of(x)): x for x in session_reqs(home, eid)}

    def met(n: str, x: str) -> bool:
        v = overlay.get(n)
        return isinstance(v, str) and pkgs.same(v, x)

    add = [x for n, x in now.items() if n not in before and not met(n, x)]
    change = [x for n, x in now.items() if n in before and not pkgs.same(before[n], x) and not met(n, x)]
    remove = [x for n, x in before.items() if n not in now]
    if not (add or change or remove):
        return None
    return {"add": add, "change": change, "remove": remove, "installable": [x for x in add if pkgs.is_req(x)]}


def apply_install(
    c: sqlite3.Connection, home: Path, eid: str, sid: str, payload: Any, carried: list[str]
) -> tuple[dict[str, Any] | None, list[str]]:
    """A finished install's result (one function for a cell's `%pip` and the notice's Install), in the
    caller's write. The kernel wrote it, so only items for a requirement the request itself carried are
    believed. Lines installed, to restart, or already there are recorded as satisfied by the overlay and,
    unless `--no-save`, added to requirements.txt. Returns (the checked result, the lines that changed the
    file)."""
    res = nbs.pip_output(payload)
    if res is None or res["running"]:
        return None, []
    asked = {" ".join(x.split()) for x in carried}
    items = [it for it in res["items"] if pkgs.is_req(it["req"]) and " ".join(it["req"].split()) in asked]
    res = {**res, "items": items}
    keep = [" ".join(it["req"].split()) for it in items if it["status"] in pkgs.SAVED]
    if not keep:
        return res, []
    row = c.execute("SELECT overlay_json FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
    try:
        ov = json.loads(row[0]) if row and row[0] else {}
    except ValueError:
        ov = {}
    ov = ov if isinstance(ov, dict) else {}
    for line in keep:
        ov[pkgs.canon(pkgs.name_of(line))] = line
    c.execute("UPDATE notebook_sessions SET overlay_json = ? WHERE id = ?", (json.dumps(ov), sid))
    added = ex.add_requirements(home, eid, keep) if res["save"] else []
    return res, added


def cell_reqs(source: str | None) -> list[str]:
    """The requirement tokens in a cell's own code: what its `%pip install` may report on."""
    return [t for t in re.split(r"[\s'\"]+", source or "") if t and pkgs.is_req(t)]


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


def outbox_add(c: sqlite3.Connection, sid: str, bodies: list[dict[str, Any]]) -> list[int]:
    """Messages to a Modal session's bridge, recorded with their ids in the caller's transaction (R3-2)."""
    (top,) = c.execute(
        "SELECT COALESCE(MAX(id), 0) FROM notebook_outbox WHERE session_id = ?", (sid,)
    ).fetchone()
    ids = []
    for i, b in enumerate(bodies, 1):
        mid = int(top) + i
        c.execute(
            "INSERT INTO notebook_outbox(session_id, id, body, created_at) VALUES (?,?,?,?)",
            (sid, mid, json.dumps({**b, "id": mid}, ensure_ascii=True), _now()),
        )
        ids.append(mid)
    return ids


class ModalSide:
    """What PaperPath keeps about a Modal session between polls (one per session, in the manager)."""

    def __init__(self) -> None:
        self.bridge_at: float | None = None
        self.seen = time.monotonic()  # when bridge_at last moved (this server's clock)
        self.ready = False  # nothing is sent before the first state.json (R3-11)
        self.last: dict[str, Any] | None = None
        self.sent: dict[int, float] = {}  # outbox id → when it was last written
        self.acked = 0
        self.fill = asyncio.Lock()
        self.send = asyncio.Lock()
        self.mirror: dict[str, list[int]] | None = None  # "g-s" → [parts, bytes] copied into the mirror
        self.index: dict[tuple[int, int], dict[str, int]] = {}
        self.warned: set[tuple[int, int]] = set()


def _int_ok(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**9


class ModalLink:
    """A Modal sandbox (§9b.4a): requests through the outbox and the main process's stdin; state and output
    from the sessions Volume (`<sid>/state.json`, `<sid>/out/g<gen>-s<seq>/p<n>.jsonl`) into the mirror
    `kernels/<sid>/gen-<n>/out/<seq>.jsonl` here, which `_pp_kcli.poll` reads as on this Mac. Nothing the
    sandbox writes is trusted: sizes are bounded, parts are taken in order and only while they add up to what
    state.json says; whether the sandbox ended comes from Modal (`poll`), never from the sandbox."""

    delays = (1.0, 2.0, 10.0)  # each read through Modal's API takes a few seconds anyway

    def __init__(self, km: Kernels, s: dict[str, Any]) -> None:
        ref = _ref(s)
        self.km, self.sid = km, s["id"]
        self.vol = f"{ref.get('install')}-sessions"
        self.sb = ref.get("sandbox_id")
        self.k = kdir(km.home, s["experiment_id"], s["id"])
        self.m = km.modal_side(s["id"])
        self.lost_s = max(LOST_AFTER_S, MODAL_STALE_S * 2)  # the link says unreachable or ended before this

    async def _call(self, f: Any, *a: Any) -> Any:
        try:
            cl = remote_runs.modal_adapter()
        except remote_runs.RunnerError as e:
            raise remote.RemoteError(str(e)) from None
        return await asyncio.to_thread(getattr(cl, f), *a)

    async def bridge(self) -> dict[str, Any] | None:
        """The bridge's state.json, or None (not there yet, too big, or not what it should be)."""
        raw = await self._call("read", self.vol, f"{self.sid}/state.json", STATE_MAX)
        if not raw or b"\x00" in raw:
            return None
        try:
            v = json.loads(raw)
        except ValueError:
            return None
        ok = (
            isinstance(v, dict)
            and isinstance(v.get("state"), dict)
            and isinstance(v.get("bridge_at"), (int, float))
        )
        return v if ok else None

    async def poll(self, wants: list[list[int]]) -> Polled:
        m = self.m
        b = await self.bridge()
        now = time.monotonic()
        if b is not None and b["bridge_at"] != m.bridge_at:
            m.bridge_at, m.seen, m.ready, m.last = b["bridge_at"], now, True, b
        b = b if b is not None else m.last
        st = dict(b["state"]) if b else None
        ended = st is not None and st.get("alive") is False
        if not ended and now - m.seen > MODAL_STALE_S:
            rc = await self._call("poll", self.sb) if self.sb else 0
            if rc is None:
                raise remote.RemoteError(
                    "The sandbox hasn't reported for a minute, though Modal says it's running."
                )
            again = await self.bridge()  # it ended: its last commit is in, or never came
            if again is not None:
                b, m.last = again, again
                st = dict(again["state"])
            if st is None or st.get("alive") is not False:
                st = {**(st or {}), "alive": False, "ready": False, "busy": False, "end_reason": "crashed",
                      "ended_at": None}  # fmt: skip
            ended = True
        if b is not None:
            await self._ack(b.get("in_applied"))
            if not ended:
                with contextlib.suppress(remote.RemoteError):  # unsent messages wait for the next poll
                    await self.flush()
        out: list[list[Any]] = []
        if b is not None and wants:
            async with m.fill:
                await self._fill(b, wants, final=ended)
            out = (await asyncio.to_thread(kcli.poll, str(self.k), wants))["out"]
        if st is not None:
            st["heartbeat"] = b["bridge_at"] if b else None
        return {"state": st, "out": out}

    async def _ack(self, upto: Any) -> None:
        if not _int_ok(upto) or upto <= self.m.acked:
            return
        async with self.km.rt.db.write() as c:
            c.execute("UPDATE notebook_outbox SET acked_at = ? WHERE session_id = ? AND id <= ? AND acked_at IS NULL",
                      (_now(), self.sid, upto))  # fmt: skip
        self.m.acked = upto
        for i in [i for i in self.m.sent if i <= upto]:
            self.m.sent.pop(i, None)

    async def flush(self) -> None:
        """Write every message not yet acknowledged that wasn't written in the last RESEND_S (in id order; the
        bridge ignores ids it has applied). Nothing before the bridge's first state.json."""
        m = self.m
        if not m.ready or not self.sb:
            return
        async with m.send:
            with self.km.rt.db.read() as c:
                rows = c.execute("SELECT id, body FROM notebook_outbox WHERE session_id = ? AND acked_at IS NULL "
                                 "AND id > ? ORDER BY id", (self.sid, m.acked)).fetchall()  # fmt: skip
                r = c.execute(
                    "SELECT stdin_index FROM notebook_sessions WHERE id = ?", (self.sid,)
                ).fetchone()
            index = r[0] if r else None
            now = time.monotonic()
            due = [(i, (body + "\n").encode()) for i, body in rows
                   if now - m.sent.get(i, -1e9) >= (60.0 if len(body) > 64 * 1024 else RESEND_S)]  # fmt: skip
            while due:
                batch: list[tuple[int, bytes]] = []
                size = 0
                while due and (not batch or size + len(due[0][1]) <= WRITE_MAX):
                    batch.append(due.pop(0))
                    size += len(batch[-1][1])
                index = await self._call("stdin_write", self.sb, b"".join(d for _i, d in batch), index)
                async with self.km.rt.db.write() as c:
                    c.execute("UPDATE notebook_sessions SET stdin_index = ? WHERE id = ?", (index, self.sid))
                for i, _d in batch:
                    m.sent[i] = time.monotonic()

    async def put(self, gen: int, reqs: list[dict[str, Any]]) -> None:
        """The requests are in the outbox already (Kernels.run): send what's waiting."""
        try:
            await self.flush()
        except remote.RemoteError as e:  # recorded: the follower sends them again
            log.info("notebook kernel %s: sending to the sandbox failed, will retry (%s)", self.sid, e)

    async def ctl(self, op: str) -> None:
        if op not in kcli.CTL_OPS:
            raise ValueError("bad control")
        async with self.km.rt.db.write() as c:
            outbox_add(c, self.sid, [{"kind": "ctl", "op": op}])
        await self.flush()

    # -- output: parts on the Volume → the mirror here --
    def _mirror(self) -> dict[str, list[int]]:
        """The mirror's bookkeeping, loaded once: a file longer than recorded (a crash between appending and
        saving) is cut back, a shorter one starts over."""
        if self.m.mirror is None:
            try:
                v = json.loads((self.k / "mirror.json").read_text())
            except (OSError, ValueError):
                v = {}
            out: dict[str, list[int]] = {}
            for key, (n, size) in v.items() if isinstance(v, dict) else []:
                g, q = (int(x) for x in key.split("-"))
                f = Path(kcli.gen_dir(str(self.k), g)) / "out" / f"{q}.jsonl"
                have = f.stat().st_size if f.is_file() else 0
                if have < size:
                    n, size = 0, 0
                if f.is_file():
                    with f.open("r+b") as fh:
                        fh.truncate(size)
                out[key] = [n, size]
            self.m.mirror = out
        return self.m.mirror

    def _save_mirror(self) -> None:
        kcli.atomic_write(str(self.k / "mirror.json"), json.dumps(self.m.mirror).encode())

    async def _info(self, b: dict[str, Any], g: int, q: int) -> dict[str, int] | None:
        for x in b.get("seqs") or []:
            if isinstance(x, dict) and x.get("gen") == g and x.get("seq") == q:
                return x if all(_int_ok(x.get(k)) for k in ("parts", "out_bytes")) else None
        if (g, q) in self.m.index:
            return self.m.index[(g, q)]
        st = b.get("state") or {}
        over = g < int(st.get("gen", 0) or 0) or (
            g == st.get("gen") and q <= int(st.get("done_seq", -1) or -1)
        )
        if not over:
            return None  # not started yet
        raw = await self._call("read", self.vol, f"{self.sid}/out/g{g}-s{q}/index.json", 4096)
        try:
            x = json.loads(raw) if raw else None
        except ValueError:
            x = None
        if isinstance(x, dict) and all(_int_ok(x.get(k)) for k in ("parts", "out_bytes")):
            self.m.index[(g, q)] = x
            return x
        return None

    async def _fill(self, b: dict[str, Any], wants: list[list[int]], *, final: bool) -> None:
        mirror = self._mirror()
        for attempt in range(3 if final else 1):
            short = False
            for g, q, _off in wants:
                x = await self._info(b, g, q)
                if x is None:
                    continue
                parts, total = int(x["parts"]), int(x["out_bytes"])
                if parts > PARTS_MAX or total > nbs_cell_cap() + 64 * 1024:
                    if (g, q) not in self.m.warned:
                        self.m.warned.add((g, q))
                        log.warning(
                            "notebook kernel %s: request %s/%s is larger than allowed; not read",
                            self.sid,
                            g,
                            q,
                        )
                    continue
                key = f"{g}-{q}"
                have = mirror.setdefault(key, [0, 0])
                while have[0] < parts:
                    nums = list(range(have[0], min(parts, have[0] + PARTS_AT_ONCE)))
                    got = await asyncio.gather(*(self._call("read", self.vol, f"{self.sid}/out/g{g}-s{q}/p{n:06d}.jsonl",
                                                            PART_MAX) for n in nums), return_exceptions=True)  # fmt: skip
                    took = bytearray()
                    n_ok = 0
                    for d in got:
                        if (
                            not isinstance(d, bytes)
                            or not d
                            or b"\x00" in d
                            or have[1] + len(took) + len(d) > total
                        ):
                            break
                        took += d
                        n_ok += 1
                    if took:
                        f = Path(kcli.gen_dir(str(self.k), g)) / "out" / f"{q}.jsonl"
                        f.parent.mkdir(parents=True, exist_ok=True)
                        with f.open("ab") as fh:
                            fh.write(took)
                        have[0] += n_ok
                        have[1] += len(took)
                        self._save_mirror()
                    if n_ok < len(nums):
                        break  # not visible yet (or not right): the next poll asks again
                if have[1] < total:
                    short = True
            if not short:
                return
            if final and attempt < 2:
                await asyncio.sleep(2)


def nbs_cell_cap() -> int:
    return 5 * 1024 * 1024  # the supervisor's CELL_CAP


Link = LocalLink | SshLink | ModalLink


# ---- reading ------------------------------------------------------------------------------------------
_COLS = (
    "id, experiment_id, notebook, runner_id, kind, status, end_reason, env_hash, idle_timeout_s, gen, "
    "started_at, ended_at, last_activity_at, ref_json, deadline_at, price_per_hr, cost_actual, overlay_json"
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


def live_notebooks(c: sqlite3.Connection, eid: str) -> set[str]:
    """The experiment's notebooks with a session that hasn't ended (they can't be renamed or deleted)."""
    rows = c.execute(
        "SELECT notebook FROM notebook_sessions WHERE experiment_id = ? AND status != 'ended'", (eid,)
    )
    return {r[0] for r in rows}


def rename_notebook(c: sqlite3.Connection, home: Path, eid: str, old: str, name: str) -> str:
    """Rename a notebook inside the caller's write transaction (docs/phases/M9b.md §9b.11): refused while a
    session on it hasn't ended; its sessions follow it; the file moves last, so a failure rolls the rows
    back. A kernel start checks the file inside its own write, so the two can't interleave."""
    if live(c, eid, old):
        raise KernelError("A kernel is running for this notebook: stop it first.", 409)
    src, dst, new = ex.plan_rename(home, eid, old, name)
    if new == old:
        return old
    nbs.path(home, eid, new)  # the notebook rules (suffix, links) on the new name too
    c.execute(
        "UPDATE notebook_sessions SET notebook = ? WHERE experiment_id = ? AND notebook = ?", (new, eid, old)
    )
    from paperpath.services import forks

    forks.moved(c, eid, old, new)  # provenance follows the file (M17 §17.1.7)
    ex.apply_rename(src, dst)
    nbs.moved(home, eid, old, new)
    return new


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
            "SELECT cell_id, state FROM notebook_requests WHERE session_id = ? AND gen = ? AND cell_id != ? ORDER BY seq",
            (sid, gen[0] if gen else 0, INSTALL_CELL),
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
        self.modal: dict[str, ModalSide] = {}  # sid → what's kept about a Modal session between polls
        # sid → the notice's install: {state: waiting|installing|done, line, result, gen, seq, pkgs}. Memory
        # only (never in `view`, which _update and _unreachable replace); rebuilt from the open request
        self.installs: dict[str, dict[str, Any]] = {}

    def modal_side(self, sid: str) -> ModalSide:
        return self.modal.setdefault(sid, ModalSide())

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
        self.sweep_later()  # ended SSH sessions' folders left on hosts

        async def overlays() -> None:
            await asyncio.to_thread(self.sweep_overlays)

        self.tasks["overlays"] = asyncio.create_task(overlays())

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
        if s["kind"] == "modal":
            return ModalLink(self, s)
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
        async with self.rt.db.write() as c:
            ex.get(c, home, eid)
            if not (ex.folder(home, eid) / notebook).is_file():  # inside the write: a rename can't interleave
                raise KernelError("That notebook doesn't exist.", 404)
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
            if atts and kind not in ("local", *volume_sync.SUPPORTED):
                raise KernelError(
                    "Volumes attach to kernels on this Mac, SSH hosts and RunPod for now; detach them or pick "
                    f"another machine. {runner['name']} gets volumes next.", 409,
                )  # fmt: skip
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
            first = {"modal": "Building the image on Modal…", "runpod": "Starting a pod…"}.get(
                kind, "Connecting…"
            )
            self.view[sid] = {**v, "step": first}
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
        idle_s: int = IDLE_S, *, uv: str = "", uv_env: dict[str, str] | None = None,
    ) -> bytes:  # fmt: skip
        """`uv` and `uv_env`: where uv is on the kernel's machine and the settings it gets (filtered again by
        the supervisor into pkgs.json), for installs into the running kernel (§9b.13)."""
        cfg = {"cwd": cwd, "idle_s": idle_s, "clock": "monotonic", "heartbeat_s": HEARTBEAT_S,
               "deadline_at": deadline_at, "env": {"PAPERPATH_SESSION": sid, **extra_env},
               "uv": uv, "uv_env": pkgs.uv_env_from(uv_env or {})}  # fmt: skip
        return json.dumps(cfg).encode()

    def _spawn(self, eid: str, sid: str, h: str, extra_env: dict[str, str] | None = None) -> None:
        k = kdir(self.home, eid, sid)
        k.mkdir(parents=True)
        for f in KERNEL_FILES:
            shutil.copy2(_SRC / f, k / f)
        (k / "config.json").write_bytes(self._config(str(ex.folder(self.home, eid)), extra_env or {}, sid,
                                                     uv=envs.uv_binary() or "", uv_env=envs.uv_settings()))  # fmt: skip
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
            if s["kind"] == "modal":
                await self._start_modal(sid, eid, notebook, s, ref, be, runner)
                self._follow(sid, eid, notebook)
                if run_all:
                    self._after_restart(eid, notebook, sid, -1)
                return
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

    async def _start_modal(
        self, sid: str, eid: str, notebook: str, s: dict[str, Any], ref: dict[str, Any], be: Any, runner: dict[str, Any]
    ) -> None:  # fmt: skip
        """Modal (§9b.4a): the session env's image (built before any sandbox exists), the working copy and the
        bridge onto the sessions Volume, then the sandbox, whose main process is the bridge. The kernel's
        deadline is MARGIN_S before Modal's own, time for the bridge's last pull and commit."""
        reqs = session_reqs(self.home, eid)
        spec = base.RunSpec(run_id=sid, owner=base.Owner.experiment(eid), kind="command",
                            materialise=lambda _d: None, cmd=[], env={}, env_hash=s["env_hash"],
                            requirements=reqs, timeout_s=float(s["idle_timeout_s"]))  # fmt: skip
        t = await be.acquire(sid, spec, runner, ref, ref.get("confirm") or {}, asyncio.Event())
        self._step(sid, eid, notebook, "Copying the experiment to Modal…")
        k = await asyncio.to_thread(self._stage, eid, sid)
        for f in (*KERNEL_FILES, "_pp_mbridge.py"):
            shutil.copy2(_SRC / f, k / f)
        deadline = time.time() + int(t.ref["timeout"]) - modal_client.MARGIN_S
        (k / "config.json").write_bytes(
            self._config("work", {}, sid, deadline, int(s["idle_timeout_s"]), uv=modal_client.IMAGE_UV)
        )
        await asyncio.to_thread(_save_pushed, k, _hashes(k / "work"))
        install = t.ref["install"]
        await be.call(be.cl().upload, f"{install}-sessions", k, f"{sid}/boot", ("session.log", "pushed.json"))
        self._step(sid, eid, notebook, "Starting the sandbox on Modal…")
        py, sess = be.cl().python, modal_client.SESS
        await be.start_session(t, sid, [py, f"{sess}/{sid}/boot/_pp_mbridge.py", f"{sess}/{sid}", sess])
        dl = datetime.fromtimestamp(deadline, UTC).isoformat()
        t.ref["spawned"] = True
        async with self.rt.db.write() as c:
            c.execute("UPDATE notebook_sessions SET ref_json = ?, deadline_at = ? WHERE id = ?",
                      (json.dumps(t.ref), dl, sid))  # fmt: skip
        if sid in self.view:
            self.view[sid] = {**self.view[sid], "deadline_at": dl}
        self._step(sid, eid, notebook, "Waiting for the kernel on Modal…")

    async def _set_up(
        self, sid: str, eid: str, notebook: str, s: dict[str, Any], ref: dict[str, Any], be: Any, t: remote.Target
    ) -> None:  # fmt: skip
        """The steps after the machine is there, for every host kind (common to SSH hosts and pods)."""
        self._step(sid, eid, notebook, f"Connecting to {t.host}…")
        await be.ready(sid, t)
        self._step(sid, eid, notebook, f"Getting the environment ready on {t.host}…")
        reqs = session_reqs(self.home, eid)
        await remote.ensure_env(t, s["env_hash"], reqs, envs.PYTHON_VERSION, lambda x: self.line(sid, x))
        uv = await remote.uv_path(t)  # the host's uv (its own settings reach it through the supervisor's env)
        self._step(sid, eid, notebook, f"Copying the experiment to {t.host}…")
        k = await asyncio.to_thread(self._stage, eid, sid)
        for f in KERNEL_FILES:
            shutil.copy2(_SRC / f, k / f)
        vol_env = await self._vols().attach(t, sid, s["runner_id"], direct=s["kind"] == "runpod")
        # a volume's path is relative to the run folder ({run}); a kernel's folder is as deep
        vol_env = {n: v.replace("{run}", "{kdir}") for n, v in vol_env.items()}
        deadline = datetime.fromisoformat(s["deadline_at"]).timestamp()
        (k / "config.json").write_bytes(
            self._config("work", vol_env, sid, deadline, int(s["idle_timeout_s"]), uv=uv)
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
        if s["kind"] == "ssh":  # this host is reachable now: clear earlier sessions' folders
            self.sweep_later(s["runner_id"])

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
        code = [x for x in code if x["source"].strip()]  # a blank cell is never sent, also when run by id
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
            if s["kind"] == "modal":  # each one's message, in the same transaction (R3-2)
                outbox_add(c, s["id"], [{"kind": "execute", "gen": gen, **r} for r in reqs])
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

    async def install(self, eid: str, notebook: str) -> dict[str, Any]:
        """The notice's Install into this kernel (§9b.13): requirements.txt's new `REQ` lines as one request
        (cell id `pp:install`, its own batch, the lines in `pkgs`), queued behind a running cell. A second
        call while it's still queued withdraws it; once it runs it can only be interrupted."""
        s = self._live(eid, notebook)
        sid = s["id"]
        if s["kind"] != "local" and not _ref(s).get("spawned"):
            raise KernelError("The kernel is still starting.", 409)
        link = self._link(s)
        with self.rt.db.read() as c:
            open_ = c.execute("SELECT gen, seq, state FROM notebook_requests WHERE session_id = ? AND cell_id = ? "
                              "AND state IN ('queued','running')", (sid, INSTALL_CELL)).fetchone()  # fmt: skip
        st = (await self._reach(link, s))["state"] or {}
        if open_:
            g, q, state = open_
            running = state == "running" or (st.get("busy") and st.get("gen") == g and st.get("seq") == q)
            if running:
                raise KernelError("An install is already running in this kernel.", 409)
            try:
                await link.ctl("withdraw")
            except remote.RemoteError as e:
                raise KernelError(f"Can't reach the kernel: {e}", 502) from None
            return {"withdrawn": True}
        if not st.get("ready"):
            raise KernelError("The kernel is still starting.", 409)
        with self.rt.db.read() as c:
            delta = reqs_delta(c, self.home, eid, self._live(eid, notebook))
        lines = list((delta or {}).get("installable") or [])[: pkgs.MAX_ITEMS]
        if not lines:
            raise KernelError("requirements.txt has nothing new that can go into this kernel.", 409)
        gen = int(st.get("gen", s["gen"]))
        async with self.rt.db.write() as c:
            top = c.execute(
                "SELECT MAX(seq) FROM notebook_requests WHERE session_id = ? AND gen = ?", (sid, gen)
            ).fetchone()
            seq = (top[0] + 1) if top and top[0] is not None else 0
            req = {"seq": seq, "batch": f"pp-install-{uuid.uuid4().hex[:8]}", "cell_id": INSTALL_CELL, "code": "",
                   "pkgs": lines}  # fmt: skip
            kcli.encode(req)
            c.execute(
                "INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) VALUES (?,?,?,?,?,?,?)",
                (sid, gen, seq, req["batch"], INSTALL_CELL, "queued", _now()),
            )
            if s["kind"] == "modal":
                outbox_add(c, sid, [{"kind": "execute", "gen": gen, **req}])
            c.execute("UPDATE notebook_sessions SET gen = ? WHERE id = ?", (gen, sid))
        await asyncio.to_thread(_save_install, kdir(self.home, eid, sid), gen, seq, lines)
        self.installs[sid] = {
            "state": "waiting",
            "line": "",
            "result": None,
            "gen": gen,
            "seq": seq,
            "pkgs": lines,
        }
        try:
            await link.put(gen, [req])
        except remote.RemoteError as e:
            async with self.rt.db.write() as c:
                c.execute("UPDATE notebook_requests SET state = 'aborted', finished_at = ? WHERE session_id = ? AND gen = ? "
                          "AND seq = ? AND state = 'queued'", (_now(), sid, gen, seq))  # fmt: skip
            self.installs.pop(sid, None)
            raise KernelError(str(e), 502) from None
        self._publish(eid, notebook, self.view.get(sid))
        self._poke(sid)
        return {"queued": lines}

    def install_view(self, sid: str) -> dict[str, Any] | None:
        """The notice's install as the page sees it."""
        i = self.installs.get(sid)
        if not i:
            return None
        return {
            "state": i["state"],
            "line": i["line"],
            "result": i["result"],
            "seq": i["seq"],
            "pkgs": i["pkgs"],
        }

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
                if s["kind"] == "modal":
                    self.tasks[f"stop:{s['id']}"] = asyncio.create_task(self._stop_watch(s))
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

    async def _stop_watch(self, s: dict[str, Any]) -> None:
        """Modal: Stop asks the kernel to end (the bridge pulls outputs/ and commits, then the sandbox ends);
        if the session hasn't ended within MODAL_STOP_S, the sandbox is ended through Modal's API."""
        await asyncio.sleep(MODAL_STOP_S)
        with self.rt.db.read() as c:
            now = session(c, s["id"])
        if now is None or now["status"] == "ended":
            return
        self.line(s["id"], f"The kernel didn't stop within {MODAL_STOP_S:.0f} s: ending the sandbox.")
        f = self.tasks.pop(s["id"], None)
        if f is not None:
            f.cancel()
        await self._end(s["id"], s["experiment_id"], s["notebook"], "stopped")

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
        if self._live(eid, notebook)["kind"] == "modal":
            return await self._push_modal(self._live(eid, notebook))
        s, t = self._remote(eid, notebook)
        k = await asyncio.to_thread(self._stage, eid, s["id"])
        try:
            return await remote.push_tree(t, k / "work", f"kernels/{s['id']}/work")
        except remote.RemoteError as e:
            raise KernelError(str(e), 502) from None

    async def pull(self, eid: str, notebook: str) -> list[str]:
        if self._live(eid, notebook)["kind"] == "modal":
            return await self._pull_modal(self._live(eid, notebook))
        s, t = self._remote(eid, notebook)
        got = await self._pull_outputs(s, t)
        if got is None:
            raise KernelError(f"Couldn't bring outputs/ back from {t.host}.", 502)
        return got

    def _spawned(self, s: dict[str, Any]) -> None:
        if not _ref(s).get("spawned"):
            raise KernelError("The kernel is still starting.", 409)

    async def _push_modal(self, s: dict[str, Any]) -> list[str]:
        """Modal: an upload isn't seen by a running sandbox (spike F2), so changed files go over stdin, in
        pieces through the outbox (at most PUSH_MAX a push)."""
        self._spawned(s)
        k = await asyncio.to_thread(self._stage, s["experiment_id"], s["id"])
        now = await asyncio.to_thread(_hashes, k / "work")
        before = await asyncio.to_thread(_load_pushed, k)
        changed = sorted(r for r, h in now.items() if before.get(r) != h)
        total = sum((k / "work" / r).stat().st_size for r in changed)
        if total > PUSH_MAX:
            raise KernelError(
                f"{total / 1024**2:.1f} MB changed; Push files sends at most {PUSH_MAX // 1024**2} MB to Modal at a "
                "time (it goes at about 250 KB/s). Push fewer files, or stop and start the kernel.", 413,
            )  # fmt: skip
        if not changed:
            return []
        bodies: list[dict[str, Any]] = []
        for r in changed:
            data = (k / "work" / r).read_bytes()
            for off in range(0, max(1, len(data)), PUSH_CHUNK):
                piece = data[off : off + PUSH_CHUNK]
                bodies.append({"kind": "push", "path": r, "off": off, "data": base64.b64encode(piece).decode(),
                               "last": off + PUSH_CHUNK >= len(data)})  # fmt: skip
        async with self.rt.db.write() as c:
            outbox_add(c, s["id"], bodies)
        await asyncio.to_thread(_save_pushed, k, now)
        self.line(s["id"], f"Pushing {len(changed)} file(s), {total / 1024:.0f} KB, to the sandbox.")
        await ModalLink(self, s).put(0, [])
        return changed

    async def _pull_modal(self, s: dict[str, Any]) -> list[str]:
        """Modal: the bridge copies outputs/ onto the sessions Volume and commits; then it's downloaded."""
        self._spawned(s)
        link = ModalLink(self, s)
        async with self.rt.db.write() as c:
            (mid,) = outbox_add(c, s["id"], [{"kind": "pull"}])
        await link.put(0, [])
        end = time.monotonic() + MODAL_PULL_S
        while True:
            try:
                b = await link.bridge()
            except remote.RemoteError as e:
                raise KernelError(f"Can't reach the kernel: {e}", 502) from None
            if b is not None and _int_ok(b.get("pulled")) and b["pulled"] >= mid:
                break
            if time.monotonic() > end:
                raise KernelError("The sandbox didn't copy outputs/ within 2 minutes. Try again.", 504)
            await asyncio.sleep(2)
            await link.put(0, [])
        got = await self._modal_outputs(s)
        if got is None:
            raise KernelError("Couldn't bring outputs/ back from Modal.", 502)
        return got

    async def _modal_outputs(self, s: dict[str, Any]) -> list[str] | None:
        """`<sid>/outputs/` on the sessions Volume into the experiment's `sessions/<id>/outputs/` (files over
        200 MB stay there). None when Modal couldn't be read."""
        ref, sid = _ref(s), s["id"]
        vol = f"{ref.get('install')}-sessions"
        cl = remote_runs.modal_adapter()
        dst = ex.folder(self.home, s["experiment_id"]) / "sessions" / sid / "outputs"
        pre = f"{sid}/outputs"
        try:
            entries = await asyncio.to_thread(cl.listdir, vol, pre)
            got = []
            for path, size in entries:
                rel = path.split(pre, 1)[-1].lstrip("/")
                if not rel or ".." in rel.split("/") or size > OUTPUTS_MB * 1024**2:
                    continue
                data = await asyncio.to_thread(cl.read, vol, f"{pre}/{rel}")
                if data is None:
                    continue
                out = dst / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
                got.append(rel)
        except remote.RemoteError as e:
            self.line(sid, f"Couldn't bring outputs/ back from Modal: {e}")
            return None
        self.line(sid, f"Pulled outputs/ from Modal: {len(got)} file(s).")
        return sorted(got)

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
            lost_s = float(getattr(link, "lost_s", LOST_AFTER_S))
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
                if time.monotonic() - seen_at > lost_s:
                    await self._end(sid, eid, notebook, "lost")
                    return
                if st is not None:
                    await self._update(sid, eid, notebook, s, label, st)
                busy = bool(st and st.get("busy")) or bool(open_reqs) or not (st and st.get("ready"))
                delay = fast if got else (min(slow, delay * 2) if busy else idle)
                await self._nap(sid, delay)
        except asyncio.CancelledError:
            raise
        except Exception:
            with self.rt.db.read() as c:
                s_now = session(c, sid)
            if s_now is None or s_now["status"] == "ended":  # e.g. its notebook was renamed after the stop
                log.info("notebook kernel %s: follower stopped after the session ended", sid, exc_info=True)
            else:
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
            if done:
                bufs.pop((gen, seq), None)
            if cell_id == INSTALL_CELL:  # the notice's install: never a cell's outputs
                await self._install_progress(sid, eid, notebook, gen, seq, state, status, outs, done)
                continue
            res = None
            src = None
            payload = nbs.last_pip(outs) if done and status in ("ok", "error") else None
            if status != "aborted":
                async with nbs.lock(self.home, eid, notebook):
                    res = await asyncio.to_thread(
                        nbs.set_outputs, self.home, eid, notebook, cell_id, outs,
                        count if isinstance(count, int) else None, {"session": sid, "gen": gen, "seq": seq},
                    )  # fmt: skip
                    if payload is not None:
                        src = await asyncio.to_thread(nbs.source_of, self.home, eid, notebook, cell_id)
            added: list[str] = []
            ran = False
            unlocked: int | None = None
            if status != state or done:
                async with self.rt.db.write() as c:
                    c.execute(
                        "UPDATE notebook_requests SET state = ?, execution_count = ?, finished_at = ? WHERE session_id = ? AND gen = ? AND seq = ?",
                        (status, count if isinstance(count, int) else None, _now() if done else None, sid, gen, seq),
                    )  # fmt: skip
                    if status in ("running", "ok", "error"):  # the learner's code ran: First run (M15)
                        ran = milestones.first_run(c, self.home, eid, "cell")
                    if (
                        done and status == "ok" and status != state
                    ):  # a pass 4 experiment's first ok cell (M16)
                        unlocked = code_runs.newly_counts(c, self.home, eid)
                    if done and status in ("ok", "error"):
                        self._ticks(c, eid, notebook, status, res[1] if res else None)
                    if payload is not None:  # a `%pip install` in the cell (§9b.13)
                        added = self._apply_install(c, eid, sid, payload, cell_reqs(src))
            if res:
                self.rt.bus.publish("notebook.changed", experiment_id=eid, path=notebook, rev=res[0])
            elif done:
                self._publish(eid, notebook, None)
            if ran:
                self.rt.bus.publish("journal.changed", experiment_id=eid)
            if unlocked is not None:
                self.rt.bus.publish("passes.changed", paper_id=unlocked)
            self._requirements_changed(eid, added)
        return bool(grown)

    def _apply_install(
        self, c: sqlite3.Connection, eid: str, sid: str, payload: Any, carried: list[str]
    ) -> list[str]:
        try:
            _res, added = apply_install(c, self.home, eid, sid, payload, carried)
        except ex.ExperimentError as e:  # requirements.txt over its limit: the install still happened
            log.warning("notebook kernel %s: requirements.txt not updated: %s", sid, e)
            return []
        return added

    def _requirements_changed(self, eid: str, added: list[str]) -> None:
        if added:
            self.rt.bus.publish("experiment.requirements", experiment_id=eid, added=added)
            self.rt.bus.publish("journal.changed", experiment_id=eid)

    async def _install_progress(
        self, sid: str, eid: str, notebook: str, gen: int, seq: int, state: str, status: str, outs: list[Any],
        done: dict[str, Any] | None,
    ) -> None:  # fmt: skip
        """The notice's install from its output lines: the last uv line while it runs; at the end, its result
        checked and applied (as a cell's is), or gone when it was withdrawn or cut off."""
        i = self.installs.get(sid)
        if i is None or (i["gen"], i["seq"]) != (gen, seq):  # PaperPath restarted: rebuilt from the request
            i = {"state": "waiting", "line": "", "result": None, "gen": gen, "seq": seq,
                 "pkgs": await asyncio.to_thread(_load_install, kdir(self.home, eid, sid), gen, seq)}  # fmt: skip
            self.installs[sid] = i
        text = "".join(str(o.get("text", "")) for o in outs if o.get("output_type") == "stream")
        last = next((ln for ln in reversed(text.splitlines()) if ln.strip()), "")
        added: list[str] = []
        if done is None:
            i.update(state="installing", line=last[:300])
            if state != "running":
                async with self.rt.db.write() as c:
                    c.execute("UPDATE notebook_requests SET state = 'running' WHERE session_id = ? AND gen = ? AND seq = ?",
                              (sid, gen, seq))  # fmt: skip
        else:
            payload = nbs.last_pip(outs) if status in ("ok", "error") else None
            async with self.rt.db.write() as c:
                c.execute("UPDATE notebook_requests SET state = ?, finished_at = ? WHERE session_id = ? AND gen = ? AND seq = ?",
                          (status, _now(), sid, gen, seq))  # fmt: skip
                result = None
                if payload is not None:
                    try:
                        result, added = apply_install(c, self.home, eid, sid, payload, i["pkgs"])
                    except ex.ExperimentError as e:
                        log.warning("notebook kernel %s: requirements.txt not updated: %s", sid, e)
                        result = nbs.pip_output(payload)
            if status == "aborted":
                self.installs.pop(sid, None)  # withdrawn, or the kernel restarted or ended: offered again
            else:
                if result is None:  # the kernel raised instead of answering
                    err = next((o for o in outs if o.get("output_type") == "error"), None)
                    why = (
                        f"{err.get('ename')}: {err.get('evalue')}"
                        if err
                        else "The install didn't report back."
                    )
                    result = {"running": False, "save": False, "items": [
                        {"req": x, "name": pkgs.name_of(x), "status": "failed", "version": None, "loaded": None,
                         "message": why[:500]} for x in i["pkgs"]]}  # fmt: skip
                i.update(state="done", line=last[:300], result=result)
        self._publish(eid, notebook, self.view.get(sid))
        self._requirements_changed(eid, added)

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
                "SELECT COUNT(*) FROM notebook_requests WHERE session_id = ? AND state IN ('ok','error') AND cell_id != ?",
                (sid, INSTALL_CELL),
            ).fetchone()
            if ran:  # the counts are read live (experiments.entries); the body is for your notes
                c.execute(
                    "INSERT OR IGNORE INTO journal_entries(id, experiment_id, kind, body_md, session_id, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (f"je-{uuid.uuid4().hex[:12]}", eid, "session", "", sid, _now(), _now()),
                )  # fmt: skip
            s = session(c, sid)
        self.view.pop(sid, None)
        self.installs.pop(sid, None)
        log.info("notebook kernel %s ended: %s", sid, reason)
        self._publish(eid, notebook, None)
        if s is not None and s["kind"] != "local":
            await self._wrap_up(s)
        else:
            await asyncio.to_thread(self._remove_overlay, eid, sid)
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
        if s["kind"] == "modal":  # the bridge's last pull is on the sessions Volume; no volumes on Modal yet
            got = None
            if ref.get("spawned"):
                with contextlib.suppress(remote.RemoteError, remote_runs.RunnerError, OSError):
                    got = await self._modal_outputs(s)
            await self._record_pulled(s, ref, got)
            return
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
        await self._record_pulled(s, ref, got)
        try:
            await self._vols().final(t, volume_sync.python_for(t, s["env_hash"]), sid)
        except Exception:
            log.warning("notebook kernel %s: bringing volumes home failed", sid, exc_info=True)
        if s["kind"] != "ssh":  # a pod is released, folder and all
            return
        if ref.get("spawned") and got is None:  # never delete what couldn't be brought home
            self.line(
                sid,
                f"Files left on {t.host} at {t.remote_dir.rstrip('/')}/kernels/{sid}: outputs/ couldn't be brought home.",
            )
            return
        await self._clear_host(s["id"], s["env_hash"], t)

    async def _clear_host(self, sid: str, env_hash: str, t: remote.Target) -> bool:
        """Delete an ended session's `kernels/<id>/` on its SSH host. `_pp_kcli remove` (sent on stdin, so a
        host's older copy doesn't matter) checks the target there before deleting: a session id, exactly
        `<runner folder>/kernels/<id>`, no link out. Marks the session `host_cleared`; False when it couldn't."""
        if not SID.match(sid):
            raise ValueError("bad session id")
        py = volume_sync.python_for(t, env_hash)
        kernels = f"{remote.qbase(t)}/kernels"
        src = (_SRC / "_pp_kcli.py").read_bytes()
        try:
            o = await remote.sh(
                t, f"if [ -x {py} ]; then P={py}; else P=python3; fi; \"$P\" - remove {kernels} {sid}",
                input_=src, timeout_s=120,
            )  # fmt: skip
        except remote.RemoteError as e:
            log.info("notebook kernel %s: couldn't clear its folder on %s: %s", sid, t.host, e)
            return False
        if o.returncode == kcli.REFUSED:
            log.warning(
                "notebook kernel %s: not clearing its folder on %s: %s", sid, t.host, o.stderr.strip()[-300:]
            )
            self.line(sid, f"Left its folder on {t.host}: {o.stderr.strip()[-300:]}")
            return False
        if o.returncode:
            log.info(
                "notebook kernel %s: clearing its folder on %s failed: %s",
                sid,
                t.host,
                o.stderr.strip()[-300:],
            )
            return False
        async with self.rt.db.write() as c:
            row = c.execute("SELECT ref_json FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
            ref = json.loads(row[0]) if row and row[0] else {}
            ref["host_cleared"] = True
            c.execute("UPDATE notebook_sessions SET ref_json = ? WHERE id = ?", (json.dumps(ref), sid))
        self.line(sid, f"Cleared its folder on {t.host}.")
        return True

    def _remove_overlay(self, eid: str, sid: str) -> bool:
        """This Mac: an ended session's `overlay/` goes (the next Start builds from requirements.txt); the
        rest of its folder stays, as before. `_pp_kcli.remove_overlay` checks the target first."""
        try:
            return kcli.remove_overlay(str(kdir(self.home, eid, sid).parent), sid) == "removed"
        except (ValueError, OSError) as e:
            log.warning("notebook kernel %s: its overlay wasn't removed: %s", sid, e)
            return False

    def sweep_overlays(self) -> int:
        """At boot: overlays left by ended sessions on this Mac (PaperPath closed before it could remove them)."""
        with self.rt.db.read() as c:
            rows = c.execute(
                "SELECT id, experiment_id FROM notebook_sessions WHERE kind = 'local' AND status = 'ended'"
            ).fetchall()
        n = 0
        for sid, eid in rows:
            try:
                if (kdir(self.home, eid, sid) / "overlay").exists() and self._remove_overlay(eid, sid):
                    n += 1
            except (ValueError, ex.ExperimentError, OSError):
                continue
        return n

    def sweep_later(self, runner_id: str | None = None) -> None:
        """In the background: `sweep_hosts` for one SSH runner (on attach) or all of them (at boot)."""
        key = f"sweep:{runner_id or '*'}"
        if key in self.tasks and not self.tasks[key].done():
            return

        async def run() -> None:
            await self.sweep_hosts(runner_id)

        task = asyncio.create_task(run())
        self.tasks[key] = task
        task.add_done_callback(
            lambda done: self.tasks.pop(key, None) if self.tasks.get(key) is done else None
        )

    async def sweep_hosts(self, runner_id: str | None = None) -> int:
        """Clear the host folders of ended SSH sessions whose outputs/ came home (or that never started a
        kernel) and that aren't cleared yet. Folders PaperPath doesn't know as ended are never touched."""
        with self.rt.db.read() as c:
            rows = [_row(r) for r in c.execute(
                f"SELECT {_COLS} FROM notebook_sessions WHERE kind = 'ssh' AND status = 'ended'"
                + (" AND runner_id = ?" if runner_id else ""), (runner_id,) if runner_id else ())]  # fmt: skip
        n = 0
        for s in rows:
            ref = _ref(s)
            if ref.get("host_cleared") or (ref.get("spawned") and ref.get("pulled") is None):
                continue
            try:
                t = remote_runs._target(self.home, ref)
            except (remote.RemoteError, KeyError, TypeError, ValueError):
                continue
            try:
                if await self._clear_host(s["id"], s["env_hash"], t):
                    n += 1
            except Exception:
                log.warning("notebook kernel %s: clearing its host folder failed", s["id"], exc_info=True)
        return n

    async def _record_pulled(self, s: dict[str, Any], ref: dict[str, Any], got: list[str] | None) -> None:
        dst = ex.folder(self.home, s["experiment_id"]) / "sessions" / s["id"] / "outputs"
        here = (
            sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
            if dst.is_dir()
            else []
        )
        ref["pulled"] = here[:100] if got is not None else None  # what outputs/ holds here now
        async with self.rt.db.write() as c:
            c.execute("UPDATE notebook_sessions SET ref_json = ? WHERE id = ?", (json.dumps(ref), s["id"]))

    def _publish(self, eid: str, notebook: str, kernel: dict[str, Any] | None) -> None:
        self.rt.bus.publish("notebook.kernel", experiment_id=eid, path=notebook, kernel=kernel)


def _save_install(k: Path, gen: int, seq: int, lines: list[str]) -> None:
    """The lines a notice install carried, kept here: only items for them are believed (also after a restart)."""
    kcli.atomic_write(str(k / "pp-installs" / f"{int(gen)}-{int(seq)}.json"), json.dumps(lines).encode())


def _load_install(k: Path, gen: int, seq: int) -> list[str]:
    try:
        v = json.loads((k / "pp-installs" / f"{int(gen)}-{int(seq)}.json").read_text())
    except (OSError, ValueError):
        return []
    return [x for x in v if isinstance(x, str) and pkgs.is_req(x)] if isinstance(v, list) else []


def _hashes(work: Path) -> dict[str, str]:
    """Every file of a working copy by its content (what Push files compares against)."""
    import hashlib

    return {p.relative_to(work).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(work.rglob("*")) if p.is_file() and not p.is_symlink()}  # fmt: skip


def _load_pushed(k: Path) -> dict[str, str]:
    try:
        v = json.loads((k / "pushed.json").read_text())
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_pushed(k: Path, h: dict[str, str]) -> None:
    kcli.atomic_write(str(k / "pushed.json"), json.dumps(h).encode())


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
