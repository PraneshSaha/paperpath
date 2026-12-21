"""The Modal spike (docs/phases/M9c.md §c.3 and docs/phases/M9b.md §9b.4a). Run it yourself, with your own token:

    uv run python scripts/modal_spike.py                  # the whole spike, about 45 minutes, well under $1
    uv run python scripts/modal_spike.py --stream-min 5   # a shorter stream (S3)
    uv run python scripts/modal_spike.py --follow-up      # only F1–F9 below, about 40 minutes, under $0.30
    uv run python scripts/modal_spike.py --fake           # checks this script offline: local processes, no Modal

It measures; it doesn't pass or fail PaperPath. Each answer is printed as it comes and all of them are saved to
~/.paperpath/spikes/modal-spike-<time>.json at the end: paste that file (or the printed summary) back.

It uses the token saved in PaperPath (Preferences → Compute), or MODAL_TOKEN_ID / MODAL_TOKEN_SECRET. Everything
runs in a throwaway install (a fresh id, its own Volume `paperpath-<id>` and Queue `pp-<id>-spike`, sandboxes
tagged with that id), so it never touches your real PaperPath's sandboxes or Volume. CPU-only sandboxes. At the
end it terminates every sandbox it started and deletes the throwaway Volume and Queue (by exact name, printed).

No measurement uses `exec` (it goes to `task-….w.modal.host`, which some DNS resolvers refuse). Every sandbox is
a V1 sandbox whose main process is a small agent taking commands on stdin and answering on stdout; both go
through api.modal.com. That is candidate A of §9b.4a, so the Volume checks also exercise it.

Volumes (M9c):
  A1 a small write: visible to this Mac without a commit? after `sync <mount>` inside the sandbox?
  A2 a 3 GB file: how long writing, `sync` and becoming visible here take; streaming it home (MB/s)
  A3 uncommitted writes when the sandbox is terminated through the API, and when it hits its timeout
  A4 100,000 files (PaperPath's per-volume cap) committed and listed
  A5 a sub-path, read-only mount: sees only its folder, refuses writes
  A6 uploading 256 MB from this Mac (MB/s)
  A7 committing a 50 MB outputs folder (200 files)
Notebook transport, candidate A: the main process's stdin/stdout (M9b-3)
  S1 200 round trips while the sandbox's core is kept busy: p50/p95/max, lost, out of order
  S2 1 MB each way in lines, intact
  S3 a stream for 30 minutes (one line a second; runs alongside the rest): lines, longest gap; a fresh reader
     after 2 minutes and after the end: does it replay from the start, nothing missing or repeated
  S4 a burst of 6,000 lines: all arrive? how fast?
Candidate B and the credential probe:
  Q0 from inside a sandbox, with no token: put on a named Queue, list Queues, read the Volume by name,
     look up a Secret by name, create a sandbox. Records which work.
  Q1 (only if Q0's put works) 200 Queue round trips through a bridge in the sandbox
  Q2 1 MB through the Queue in 256 KB chunks; the bytes-only decode PaperPath would use
Follow-up (--follow-up only; docs/phases/M9b.md §9b.4a):
  F1 a stdin message → state.json + a part committed in the sandbox → read here (latency); then 3 minutes
     of a commit every second, read here every second (API errors, throttling)
  F2 a file uploaded from this Mac while the sandbox runs: does the mount show it without reload()?
  F3 stdin with 256 KB and 768 KB lines (throughput, intact)
  F4 100,000 files: the real error of a recursive listing here, a folder-by-folder count, the count inside
  F5 stdin through a second handle (its index restarts at 1), and after a gap in the index
  F6 a V2 sandbox alive: is it found by tag when listing with sandbox_v2 off?
  F7 a stdin write straight after create, before the process is up
  F8 the Volume mounted twice: sync of the small mount while 500 MB is dirty on the other
  F9 a big file written slowly without sync: does this Mac ever see it half-written?
Other:
  B4 append + rename on the Volume: does this Mac ever read a torn state.json, does the log only grow
  E0 one `exec` with a 20 s cap, recorded only: does exec reach a sandbox from this network?
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from paperpath.runners import envs, machines  # noqa: E402
from paperpath.runners.modal_client import APP, VOL, ModalClient  # noqa: E402

GB, MB = 1024**3, 1024**2
MACHINE: dict[str, Any] = {"gpu": "", "cpu": 1.0, "memory_gib": 4}  # one core, 4 GiB: room to write 3 GB through the page cache
CHUNK = 32 * 1024  # raw bytes per stdout/stdin line in S2 (64 KB of hex)
found: dict[str, Any] = {}
started: dict[str, float] = {}  # sandbox → created at, for the cost line

# The agent: every sandbox's main process. One JSON command per stdin line, JSON answers on stdout.
AGENT = r"""
import hashlib, json, os, subprocess, sys, threading, time
lock = threading.Lock()
def out(d):
    with lock:
        sys.stdout.write(json.dumps(d) + "\n"); sys.stdout.flush()
def spin():
    while True: pass
if os.environ.get("PP_BUSY") == "1":  # keep every core busy (one, offline)
    import multiprocessing as mp
    for _ in range(1 if os.environ.get("PP_FAKE") else max(1, os.cpu_count() or 1)):
        mp.get_context("fork").Process(target=spin, daemon=True).start()
out({"ready": True, "cpus": os.cpu_count()})
sinks = {}
for line in sys.stdin:
    try:
        m = json.loads(line)
    except ValueError:
        out({"bad_line": len(line)}); continue
    i, op = m.get("id"), m.get("op")
    if op == "echo":
        out({"id": i, "echo": m.get("data")})
    elif op == "run":
        t = time.time()
        p = subprocess.run(m["argv"], capture_output=True, text=True, env={**os.environ, **m.get("env", {})})
        out({"id": i, "rc": p.returncode, "out": (p.stdout + p.stderr)[-4000:], "s": round(time.time() - t, 2)})
    elif op == "bg":
        subprocess.Popen(m["argv"], env={**os.environ, **m.get("env", {})}, start_new_session=True)
        out({"id": i})
    elif op == "sink":
        h = sinks.setdefault(i, hashlib.sha256())
        h.update(bytes.fromhex(m["data"]))
        if m.get("last"):
            out({"id": i, "sha": sinks.pop(i).hexdigest()})
    elif op == "emit":
        n, size = m["n"], m.get("size", 0)
        h = hashlib.sha256()
        for j in range(n):
            d = os.urandom(size).hex() if size else ""
            if size:
                h.update(bytes.fromhex(d))
            out({"id": i, "j": j, "d": d})
        out({"id": i, "done": True, "sha": h.hexdigest()})
    else:
        out({"id": i, "error": f"unknown op {op}"})
"""

# Q0: what a sandbox's own Modal identity can do (no token is given to it).
PROBE = r"""
import json, os
r = {}
def t(k, f):
    try:
        f(); r[k] = "ok"
    except Exception as e:
        r[k] = f"{type(e).__name__}: {str(e)[:160]}"
try:
    import modal
except Exception as e:
    print(json.dumps({"import_modal": f"{type(e).__name__}: {e}"})); raise SystemExit
r["modal_is_remote"] = os.environ.get("MODAL_IS_REMOTE")
t("queue_put", lambda: modal.Queue.from_name(os.environ["PP_Q"], create_if_missing=True).put(b"hello", partition="probe"))
t("queue_list", lambda: list(modal.Queue.objects.list(max_objects=5)))
t("volume_read", lambda: list(modal.Volume.from_name(os.environ["PP_VOL"]).listdir("/")))
t("secret_lookup", lambda: modal.Secret.from_name("pp-spike-no-such-secret").hydrate())
def mk():
    app = modal.App.lookup(os.environ["PP_APP"])
    sb = modal.Sandbox.create("true", app=app, timeout=30, tags={"paperpath": os.environ["PP_INSTALL"], "spike": "probe"})
    sb.terminate()
t("sandbox_create", mk)
print(json.dumps(r))
"""

# Q1/Q2: the bridge of candidate B: echoes the Queue's `in` partition to `out`.
BRIDGE = r"""
import os, modal
q = modal.Queue.from_name(os.environ["PP_Q"])
while True:
    try:
        v = q.get(partition="in", timeout=50)
    except Exception:
        continue
    q.put(v, partition="out")
"""


def say(key: str, value: Any, note: str = "") -> None:
    found[key] = value
    shown = json.dumps(value) if not isinstance(value, str) else value
    print(f"  {key}: {shown}" + (f"  ({note})" if note else ""), flush=True)


def section(title: str) -> None:
    print(f"\n{title}", flush=True)


def bytes_from_pickle(raw: bytes) -> bytes | None:
    """The decode PaperPath would use (§9b.4a B): accept only the fixed pickle frame of a `bytes` value, by hand,
    with no Unpickler. Anything else → None."""
    i = 0
    if raw[i : i + 1] != b"\x80":
        return None
    i += 2  # PROTO n
    if raw[i : i + 1] == b"\x95":  # FRAME + 8-byte length
        i += 9
    op = raw[i : i + 1]
    if op == b"C":  # SHORT_BINBYTES, 1-byte length
        n, i = raw[i + 1], i + 2
    elif op == b"B":  # BINBYTES, 4-byte length
        n, i = int.from_bytes(raw[i + 1 : i + 5], "little"), i + 5
    elif op == b"\x8e":  # BINBYTES8
        n, i = int.from_bytes(raw[i + 1 : i + 9], "little"), i + 9
    else:
        return None
    data, i = raw[i : i + n], i + n
    if len(data) != n:
        return None
    if raw[i : i + 1] == b"\x94":  # MEMOIZE
        i += 1
    return data if raw[i:] == b"." else None


# ---- what runs where: Modal, or (--fake) local processes ----------------------------------------------------
class Real:
    def __init__(self, tid: str, sec: str, install: str) -> None:
        os.environ["MODAL_SANDBOX_V2"] = "0"  # V1 sandboxes: main-process stdio goes through api.modal.com
        self.cl = ModalClient(tid, sec)
        self.m = self.cl.m
        self.install = install
        self.vol = self.cl.volume(install)
        self.image: Any = None
        self.queue = f"pp-{install}-spike"

    def hello(self) -> str | None:
        return self.cl.hello()

    def prepare(self) -> None:
        self.image = self.cl.build_image([f"modal=={self.m.__version__}"])  # for Q0–Q2 only

    def sandbox(self, *, timeout: int, busy: bool = False, sub_path: str | None = None, read_only: bool = False,
                argv: list[str] | None = None, extra: tuple[str, str] | None = None) -> Any:  # fmt: skip
        v = self.vol.with_mount_options(sub_path=sub_path, read_only=read_only) if (sub_path or read_only) else self.vol
        vols = {VOL: v, **({extra[0]: self.vol.with_mount_options(sub_path=extra[1])} if extra else {})}
        cpu, mem = machines.modal_request(machines.modal_machine(MACHINE))
        sb = self.m.Sandbox.create(*(argv or ["python", "-u", "-c", AGENT]), app=self.cl.app(), image=self.image,
                                   volumes=vols, workdir="/", env={"PP_BUSY": "1" if busy else "0"},
                                   tags={"paperpath": self.install, "spike": "1"}, timeout=timeout,
                                   cpu=(cpu, MACHINE["cpu"]), memory=(mem, MACHINE["memory_gib"] * 1024),
                                   client=self.cl.client)  # fmt: skip
        started[sb.object_id] = time.time()
        return sb

    def fix(self, sb: Any, s: str) -> str:
        return s

    def lines(self, sb: Any) -> Any:
        for line in sb.stdout:
            yield line.rstrip("\n")

    def fresh_lines(self, sb: Any) -> Any:
        """A new reader of the same sandbox's stdout, as PaperPath after a restart would open it."""
        for line in self.m.Sandbox.from_id(sb.object_id, client=self.cl.client).stdout:
            yield line.rstrip("\n")

    def write(self, sb: Any, text: str) -> None:
        sb.stdin.write(text)
        sb.stdin.drain()

    def write_how(self, sb: Any, text: str, how: str) -> None:
        """F5: via the create handle ('orig'), a fresh from_id handle ('fresh', index back at 1), or the create
        handle after skipping 5 indexes ('gap')."""
        if how == "fresh":
            w = self.m.Sandbox.from_id(sb.object_id, client=self.cl.client).stdin
        else:
            w = sb.stdin
            if how == "gap":
                from modal._utils.async_utils import synchronizer

                synchronizer._translate_in(w)._impl._index += 5  # type: ignore[no-untyped-call]
        w.write(text)
        w.drain()

    def upload_text(self, dest: str, text: str) -> None:
        with self.vol.batch_upload(force=True) as b:
            import io

            b.put_file(io.BytesIO(text.encode()), dest)

    def v2_listing(self) -> dict[str, Any]:
        """F6: a V2 sandbox alive; is it found by tag with sandbox_v2 off (and on)?"""
        os.environ["MODAL_SANDBOX_V2"] = "1"
        try:
            sb = self.m.Sandbox.create("sleep", "600", app=self.cl.app(), image=self.image, timeout=900,
                                       tags={"paperpath": self.install, "spike": "v2"}, client=self.cl.client)  # fmt: skip
            started[sb.object_id] = time.time()
        finally:
            os.environ["MODAL_SANDBOX_V2"] = "0"
        out: dict[str, Any] = {}
        try:
            for label, flag in (("listed_with_v2_off", "0"), ("listed_with_v2_on", "1")):
                os.environ["MODAL_SANDBOX_V2"] = flag
                try:
                    ids = [x.object_id for x in self.m.Sandbox.list(app_id=self.cl.app().app_id,
                           tags={"paperpath": self.install, "spike": "v2"}, client=self.cl.client)]  # fmt: skip
                    out[label] = sb.object_id in ids
                except Exception as e:
                    out[label] = f"{type(e).__name__}: {e}"[:160]
        finally:
            os.environ["MODAL_SANDBOX_V2"] = "0"
            with contextlib.suppress(Exception):
                sb.terminate()
        return out

    def poll(self, sb: Any) -> int | None:
        rc = sb.poll()
        return None if rc is None else int(rc)

    def terminate(self, sb: Any) -> None:
        sb.terminate()

    def exec_once(self, sb: Any) -> int:
        return int(sb.exec("true", timeout=30).wait())

    def mount(self) -> str:
        return VOL

    def size_here(self, path: str) -> int | None:
        """The file's size as this Mac sees the Volume (committed state), or None."""
        try:
            entries = self.vol.listdir(path)
        except Exception:
            return None
        return next((int(e.size) for e in entries if getattr(e.type, "name", "") == "FILE"), None)

    def count_here(self, path: str) -> int:
        try:
            return sum(1 for e in self.vol.listdir(path, recursive=True) if getattr(e.type, "name", "") == "FILE")
        except Exception:
            return 0

    def listdir_here(self, path: str, recursive: bool = False) -> list[tuple[str, str, int]]:
        """(path, 'file' | 'dir' | other, size) as this Mac sees the Volume; errors are raised, not hidden."""
        kind = {"file": "file", "directory": "dir"}
        return [(str(e.path), kind.get(getattr(e.type, "name", "").lower(), "other"), int(e.size))
                for e in self.vol.listdir(path, recursive=recursive)]  # fmt: skip

    def read_here(self, path: str) -> bytes | None:
        return self.cl.read(self.install, path)

    def download(self, path: str, dst: Path) -> int:
        with dst.open("wb") as f:
            return int(self.vol.read_file_into_fileobj(path, f))

    def upload(self, src: Path, dest: str) -> None:
        with self.vol.batch_upload(force=True) as b:
            b.put_file(str(src), dest)

    def probe_env(self) -> dict[str, str]:
        return {"PP_Q": self.queue, "PP_VOL": f"paperpath-{self.install}", "PP_APP": APP, "PP_INSTALL": self.install}

    def queue_handle(self) -> Any:
        return self.m.Queue.from_name(self.queue, create_if_missing=True, client=self.cl.client)

    def raw_serialize(self, v: bytes) -> bytes:
        from modal._serialization import serialize  # what Queue.put sends for a value

        return serialize(v)

    def cleanup(self) -> list[str]:
        with contextlib.suppress(Exception):
            for s in self.m.Sandbox.list(app_id=self.cl.app().app_id, tags={"paperpath": self.install},
                                         client=self.cl.client):  # fmt: skip
                s.terminate()
        names = [f"paperpath-{self.install}", self.queue]
        print(f"\nDeleting the throwaway Volume {names[0]} and Queue {names[1]} (made by this run)…", flush=True)
        for kind, name in ((self.m.Volume, names[0]), (self.m.Queue, names[1])):
            try:
                kind.objects.delete(name, allow_missing=True, client=self.cl.client)
            except Exception as e:
                print(f"  couldn't delete {name} ({type(e).__name__}); delete it in Modal's dashboard", flush=True)
        return names


class Fake:
    """Local stand-ins: a sandbox is a process whose `/pp/vol` is a temp folder (paths are rewritten). Writes
    are visible at once (no commits) and there is no Queue: this only checks that the spike runs end to end."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.vol = root / "vol"
        self.vol.mkdir(parents=True)
        self.procs: list[Any] = []

    def hello(self) -> str | None:
        return "fake"

    def prepare(self) -> None:
        return None

    def sandbox(self, *, timeout: int, busy: bool = False, sub_path: str | None = None, read_only: bool = False,
                argv: list[str] | None = None, extra: tuple[str, str] | None = None) -> Any:  # fmt: skip
        base = self.vol / sub_path.strip("/") if sub_path else self.vol
        if extra:  # the second mount: rewrite its path to the folder it maps
            argv = [x.replace(extra[0], str(self.vol / extra[1].strip("/"))) for x in (argv or ["python", "-u", "-c", AGENT])]
        base.mkdir(parents=True, exist_ok=True)
        argv = argv or ["python", "-u", "-c", AGENT]
        argv = [sys.executable if a == "python" else a.replace(VOL, str(base)) for a in argv]
        env = {**os.environ, "PP_BUSY": "1" if busy else "0", "PP_FAKE": "1"}  # busy: one spinning thread, no more
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
                             start_new_session=True)  # fmt: skip
        self.procs.append(p)
        p.base = base  # type: ignore[attr-defined]
        p.extra = (extra[0], str(self.vol / extra[1].strip("/"))) if extra else None  # type: ignore[attr-defined]
        p.seen = []  # type: ignore[attr-defined]
        p.deadline = time.time() + timeout  # type: ignore[attr-defined]
        threading.Thread(target=self._timeout, args=(p,), daemon=True).start()
        started[str(p.pid)] = time.time()
        return p

    def _timeout(self, p: Any) -> None:
        while p.poll() is None:
            if time.time() > p.deadline:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, 9)  # the whole sandbox, children too
            time.sleep(0.2)

    def fix(self, sb: Any, s: str) -> str:
        if sb.extra:
            s = s.replace(sb.extra[0], sb.extra[1])
        return s.replace(VOL, str(sb.base))  # this sandbox's mount (a sub-path for A5)

    def lines(self, sb: Any) -> Any:
        for line in sb.stdout:
            sb.seen.append(line.rstrip("\n"))
            yield line.rstrip("\n")

    def fresh_lines(self, sb: Any) -> Any:
        yield from list(sb.seen)  # what the live reader has seen so far (no server-side log here)

    def write(self, sb: Any, text: str) -> None:
        sb.stdin.write(text)
        sb.stdin.flush()

    def write_how(self, sb: Any, text: str, how: str) -> None:
        self.write(sb, text)

    def upload_text(self, dest: str, text: str) -> None:
        d = self.vol / dest.lstrip("/")
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text(text)

    def v2_listing(self) -> dict[str, Any]:
        return {"skipped": "fake"}

    def poll(self, sb: Any) -> int | None:
        rc = sb.poll()
        return None if rc is None else int(rc)

    def terminate(self, sb: Any) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(sb.pid, 9)  # the whole sandbox, children too
        sb.wait()

    def exec_once(self, sb: Any) -> int:
        return 0

    def mount(self) -> str:
        return VOL

    def size_here(self, path: str) -> int | None:
        p = self.vol / path
        return p.stat().st_size if p.is_file() else None

    def count_here(self, path: str) -> int:
        return sum(1 for p in (self.vol / path).rglob("*") if p.is_file())

    def listdir_here(self, path: str, recursive: bool = False) -> list[tuple[str, str, int]]:
        base = self.vol / path
        it = base.rglob("*") if recursive else base.iterdir()
        return [(str(p.relative_to(self.vol)), "file" if p.is_file() else "dir", p.stat().st_size) for p in it]

    def read_here(self, path: str) -> bytes | None:
        p = self.vol / path
        return p.read_bytes() if p.is_file() else None

    def download(self, path: str, dst: Path) -> int:
        shutil.copyfile(self.vol / path, dst)
        return dst.stat().st_size

    def upload(self, src: Path, dest: str) -> None:
        d = self.vol / dest.lstrip("/")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, d)

    def probe_env(self) -> dict[str, str]:
        return {}

    def queue_handle(self) -> Any:
        return None

    def raw_serialize(self, v: bytes) -> bytes:
        import pickle

        return pickle.dumps(v, protocol=4)

    def cleanup(self) -> list[str]:
        for p in self.procs:  # every "sandbox" this run started, children too
            if p.poll() is None:
                self.terminate(p)
        return [str(self.vol)]


# ---- the agent, from this side ------------------------------------------------------------------------------
class Agent:
    """Commands to a sandbox's main process over its stdin; answers matched by id from its stdout."""

    def __init__(self, be: Any, sb: Any) -> None:
        self.be, self.sb = be, sb
        self.n = 0
        self.got: dict[int, list[dict[str, Any]]] = {}
        self.cv = threading.Condition()
        self.ready = threading.Event()
        self.order_broken = 0
        self.ended: str | None = None
        threading.Thread(target=self._read, daemon=True).start()
        if not self.ready.wait(600):
            raise TimeoutError("the sandbox's agent didn't start within 10 minutes")

    def _read(self) -> None:
        last = 0
        try:
            for line in self.be.lines(self.sb):
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if m.get("ready"):
                    self.ready.set()
                    continue
                i = m.get("id")
                if isinstance(i, int):
                    if i < last:
                        self.order_broken += 1
                    last = max(last, i)
                    with self.cv:
                        self.got.setdefault(i, []).append(m)
                        self.cv.notify_all()
            self.ended = "stdout ended"
        except Exception as e:
            self.ended = f"{type(e).__name__}: {e}"[:200]
        with self.cv:
            self.cv.notify_all()

    def send(self, op: str, **kw: Any) -> int:
        self.n += 1
        self.be.write(self.sb, json.dumps({"id": self.n, "op": op, **kw}) + "\n")
        return self.n

    def wait(self, i: int, timeout: float, until: Any = None) -> list[dict[str, Any]] | None:
        """The answers to command i once `until(answers)` holds (default: one answer), or None."""
        until = until or (lambda xs: len(xs) >= 1)
        end = time.time() + timeout
        with self.cv:
            while not until(self.got.get(i, [])):
                left = end - time.time()
                if left <= 0 or self.ended:
                    return None
                self.cv.wait(min(left, 1.0))
            return self.got.pop(i)

    def run(self, argv: list[str], timeout: float = 1800, env: dict[str, str] | None = None) -> tuple[int, str, float]:
        i = self.send("run", argv=[self.be.fix(self.sb, a) for a in argv], env=env or {})
        r = self.wait(i, timeout)
        if not r:
            return -1, f"no answer within {timeout:.0f} s ({self.ended or 'still running'})", timeout
        return int(r[0]["rc"]), str(r[0]["out"]).strip(), float(r[0]["s"])


def stats(xs: list[float]) -> dict[str, Any]:
    q = statistics.quantiles(xs, n=20) if len(xs) >= 20 else []
    return {"n": len(xs), "p50": round(statistics.median(xs), 3) if xs else None,
            "p95": round(q[18], 3) if q else None, "max": round(max(xs), 3) if xs else None}  # fmt: skip


def visible_within(be: Any, path: str, size: int, limit: float, every: float = 2.0) -> float | None:
    """Seconds until this Mac sees the file at its full size, or None within `limit`."""
    t0 = time.time()
    while time.time() - t0 < limit:
        if be.size_here(path) == size:
            return round(time.time() - t0, 1)
        time.sleep(every)
    return None


def with_give_up(f: Any, limit: float) -> tuple[bool, Any]:
    """(finished in time, result or the exception)."""
    out: dict[str, Any] = {}

    def go() -> None:
        try:
            out["r"] = f()
        except BaseException as e:
            out["r"] = e

    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(limit)
    return (not th.is_alive()), out.get("r")


def token() -> tuple[str, str]:
    tid, sec = os.environ.get("MODAL_TOKEN_ID"), os.environ.get("MODAL_TOKEN_SECRET")
    if tid and sec:
        return tid, sec
    from paperpath.services import remote_runs
    from paperpath.services import secrets as pp_secrets

    tid, sec = pp_secrets.get_secret(remote_runs.SECRET_MODAL_ID), pp_secrets.get_secret(remote_runs.SECRET_MODAL_SECRET)
    if not (tid and sec):
        sys.exit("No Modal token: save one in PaperPath (Preferences → Compute) or set MODAL_TOKEN_ID / MODAL_TOKEN_SECRET.")
    return tid, sec


# ---- A: Volumes ---------------------------------------------------------------------------------------------
def write_code(path: str, nbytes: int) -> str:
    return (f"import os, time\nos.makedirs(os.path.dirname({path!r}), exist_ok=True)\nt = time.time()\n"
            f"with open({path!r}, 'wb') as f:\n    left = {nbytes}\n"
            "    while left > 0:\n        n = min(left, 16 << 20)\n        f.write(os.urandom(n))\n        left -= n\n"
            "print(round(time.time() - t, 1))")  # fmt: skip


def py(code: str) -> list[str]:
    return ["python", "-c", code]


def volumes(be: Any, a: argparse.Namespace, tmp: Path) -> None:
    m = be.mount()
    big = a.big_mb * MB
    section("A1 a small write: visible without a commit? after sync?")
    sb = be.sandbox(timeout=3 * 3600)
    try:
        ag = Agent(be, sb)
        rc, out, _ = ag.run(py(write_code(f"{m}/spike/small.bin", 4096)))
        if rc != 0:
            say("A1.write_failed", out[-300:])
        say("A1.visible_without_commit_s", visible_within(be, "spike/small.bin", 4096, a.wait_s),
            f"polled for {a.wait_s:.0f} s; null = not visible")  # fmt: skip
        rc, _, took = ag.run(["sync", m])
        say("A1.sync", {"exit": rc, "s": round(took, 1)})
        say("A1.visible_after_sync_s", visible_within(be, "spike/small.bin", 4096, 120), "null = sync didn't commit")

        section(f"A2 a {a.big_mb / 1024:.1f} GB file: write, sync, visible here, streamed home")
        rc, out, _ = ag.run(py(write_code(f"{m}/spike/big.bin", big)))
        say("A2.write_s", out if rc == 0 else f"exit {rc}: {out[-200:]}")
        rc, _, took = ag.run(["sync", m])
        say("A2.sync", {"exit": rc, "s": round(took, 1)})
        say("A2.visible_after_sync_s", visible_within(be, "spike/big.bin", big, 900, 5), "null = not within 15 min")
        if be.size_here("spike/big.bin") == big and not a.no_download:
            dst = tmp / "big.bin"
            t0 = time.time()
            n = be.download("spike/big.bin", dst)
            took = time.time() - t0
            say("A2.download", {"bytes": n, "s": round(took, 1), "MB_per_s": round(n / MB / max(took, 1e-3), 1)})
            dst.unlink()  # the one file this script wrote here

        section("A7 committing a 50 MB outputs folder (200 files)")
        code = (f"import os\nd = {m + '/spike/outputs'!r}\nos.makedirs(d, exist_ok=True)\n"
                f"for i in range(200):\n    open(os.path.join(d, f'{{i}}.bin'), 'wb').write(os.urandom({a.outputs_mb * MB // 200}))")  # fmt: skip
        rc, out, took = ag.run(py(code))
        say("A7.write", {"exit": rc, "s": round(took, 1)})
        rc, _, took = ag.run(["sync", m])
        say("A7.sync", {"exit": rc, "s": round(took, 1)})
        t0 = time.time()
        while be.count_here("spike/outputs") < 200 and time.time() - t0 < 300:
            time.sleep(2)
        say("A7.all_visible_here_s", round(time.time() - t0, 1), f"{be.count_here('spike/outputs')} of 200 files")
    finally:
        be.terminate(sb)

    section("A3 uncommitted writes: terminate, and timeout")
    sb = be.sandbox(timeout=3600)
    Agent(be, sb).run(py(write_code(f"{m}/spike/at-terminate.bin", 1 * MB)))
    be.terminate(sb)
    say("A3.kept_after_terminate", visible_within(be, "spike/at-terminate.bin", MB, 90) is not None)
    sb = be.sandbox(timeout=120)
    Agent(be, sb).run(py(write_code(f"{m}/spike/at-timeout.bin", 1 * MB)))
    t0 = time.time()
    while be.poll(sb) is None and time.time() - t0 < 300:
        time.sleep(3)
    say("A3.timeout_ended_after_s", round(time.time() - started.get(getattr(sb, "object_id", str(getattr(sb, "pid", ""))), t0)))
    say("A3.kept_after_timeout", visible_within(be, "spike/at-timeout.bin", MB, 90) is not None)

    section(f"A4 {a.files:,} files committed and listed")
    sb = be.sandbox(timeout=3600)
    try:
        ag = Agent(be, sb)
        code = (f"import os, time\nd = {m + '/spike/many'!r}\nt = time.time()\n"
                f"for i in range({a.files}):\n    sub = os.path.join(d, str(i // 1000))\n"
                "    if i % 1000 == 0: os.makedirs(sub, exist_ok=True)\n"
                "    open(os.path.join(sub, f'{i}.txt'), 'w').write(str(i))\n"
                "print(round(time.time() - t, 1))")  # fmt: skip
        rc, out, _ = ag.run(py(code))
        say("A4.write", {"exit": rc, "s": out[-200:]})
        rc, _, took = ag.run(["sync", m])
        say("A4.sync", {"exit": rc, "s": round(took, 1)})
        t0 = time.time()
        n = be.count_here("spike/many")
        say("A4.listed_here", {"files": n, "of": a.files, "list_s": round(time.time() - t0, 1)})
    finally:
        be.terminate(sb)

    section("A5 a sub-path, read-only mount")
    try:
        sb = be.sandbox(timeout=600, sub_path="/spike/many/0", read_only=True)
        try:
            code = (f"import os\nprint(len(os.listdir({m!r})))\n"
                    f"try:\n    open({m + '/x'!r}, 'w').write('no'); print('write ok')\n"
                    "except OSError as e:\n    print('write refused', e.errno)")  # fmt: skip
            rc, out, _ = Agent(be, sb).run(py(code))
            say("A5.sees_and_writes", out.replace("\n", " | "), "expect 1000 | write refused")
        finally:
            be.terminate(sb)
    except Exception as e:
        say("A5.error", f"{type(e).__name__}: {e}"[:300])

    section(f"A6 uploading {a.upload_mb} MB from this Mac")
    src = tmp / "up.bin"
    with src.open("wb") as f:
        for _ in range(a.upload_mb // 16):
            f.write(os.urandom(16 * MB))
    t0 = time.time()
    be.upload(src, "/spike/up.bin")
    took = time.time() - t0
    say("A6.upload", {"MB": a.upload_mb, "s": round(took, 1), "MB_per_s": round(a.upload_mb / max(took, 1e-3), 1)})
    src.unlink()


# ---- S: candidate A, stdio; Q: candidate B and the credential probe; B4; E0 ------------------------------------
def transport(be: Any, a: argparse.Namespace) -> None:
    m = be.mount()
    sb = be.sandbox(timeout=3600, busy=True)
    try:
        ag = Agent(be, sb)
        section(f"S1 {a.trips} round trips over stdin/stdout, the core kept busy")
        lat, lost = [], 0
        for k in range(a.trips):
            t0 = time.time()
            i = ag.send("echo", data=k)
            r = ag.wait(i, 30)
            if not r or r[0].get("echo") != k:
                lost += 1
            else:
                lat.append(time.time() - t0)
        say("S1.round_trip_s", {**stats(lat), "lost": lost, "out_of_order": ag.order_broken})

        section("S2 1 MB each way, in lines")
        data = os.urandom(MB)
        t0 = time.time()
        i = ag.n + 1
        for off in range(0, len(data), CHUNK):
            last = off + CHUNK >= len(data)
            be.write(sb, json.dumps({"id": i, "op": "sink", "data": data[off : off + CHUNK].hex(), "last": last}) + "\n")
        ag.n = i
        r = ag.wait(i, 300)
        say("S2.in_1MB", {"intact": r is not None and r[0].get("sha") == hashlib.sha256(data).hexdigest(),
                          "s": round(time.time() - t0, 1)})  # fmt: skip
        t0 = time.time()
        i = ag.send("emit", n=MB // CHUNK, size=CHUNK)
        r = ag.wait(i, 300, until=lambda xs: any(x.get("done") for x in xs))
        ok = False
        if r:
            parts = sorted((x for x in r if "j" in x), key=lambda x: x["j"])
            got = b"".join(bytes.fromhex(x["d"]) for x in parts)
            ok = hashlib.sha256(got).hexdigest() == next(x["sha"] for x in r if x.get("done"))
        say("S2.out_1MB", {"intact": ok, "s": round(time.time() - t0, 1)})

        section(f"S4 a burst of {a.burst:,} lines")
        t0 = time.time()
        i = ag.send("emit", n=a.burst)
        r = ag.wait(i, 600, until=lambda xs: any(x.get("done") for x in xs))
        js = [x["j"] for x in (r or []) if "j" in x]
        say("S4.burst", {"received": len(js), "of": a.burst, "in_order": js == sorted(js),
                         "s": round(time.time() - t0, 1)})  # fmt: skip

        section("Q0 what a sandbox's own Modal identity can do (no token given to it)")
        if a.fake:
            say("Q0.probe", "skipped with --fake")
            q_put = False
        else:
            rc, out, _ = ag.run(py(PROBE), timeout=300, env=be.probe_env())
            try:
                probe = json.loads(out.splitlines()[-1])
            except (ValueError, IndexError):
                probe = {"unparsed": out[-400:], "exit": rc}
            say("Q0.probe", probe)
            q_put = probe.get("queue_put") == "ok"

        section("Q1/Q2 candidate B: round trips through a Queue")
        if not q_put:
            say("Q1.queue", "skipped: the sandbox couldn't put on a Queue" if not a.fake else "skipped with --fake")
        else:
            ag.send("bg", argv=py(BRIDGE), env=be.probe_env())
            q = be.queue_handle()
            lat, lost = [], 0
            for k in range(a.trips):
                t0 = time.time()
                q.put(str(k).encode(), partition="in")
                try:
                    v = q.get(partition="out", timeout=30)
                except Exception:
                    v = None
                if v != str(k).encode():
                    lost += 1
                else:
                    lat.append(time.time() - t0)
            say("Q1.round_trip_s", {**stats(lat), "lost": lost})
            data = os.urandom(MB)
            t0 = time.time()
            for off in range(0, MB, 256 * 1024):
                q.put(data[off : off + 256 * 1024], partition="in")
            back = b""
            with contextlib.suppress(Exception):
                for _ in range(4):
                    back += q.get(partition="out", timeout=60)
            say("Q2.1MB", {"intact": back == data, "s": round(time.time() - t0, 1)})
        sample = os.urandom(300 * 1024)
        say("Q2.bytes_only_decode", all(bytes_from_pickle(be.raw_serialize(v)) == v for v in (b"", b"x", sample))
            and bytes_from_pickle(be.raw_serialize({"not": "bytes"})) is None)  # fmt: skip

        section("B4 append + rename on the Volume, read here meanwhile")
        code = (f"import json, os, subprocess, time\nd = {m + '/spike/b4'!r}\nos.makedirs(d, exist_ok=True)\n"
                "for i in range(60):\n"
                "    with open(d + '/log.txt', 'a') as f: f.write(f'line {i}\\n')\n"
                "    tmp = d + '/state.json.tmp'\n"
                "    with open(tmp, 'w') as f: json.dump({'i': i, 'pad': 'x' * 4096}, f)\n"
                "    os.replace(tmp, d + '/state.json')\n"
                f"    if i % 5 == 4: subprocess.run(['sync', {m!r}])\n"
                "    time.sleep(1)\n")  # fmt: skip
        done = threading.Event()
        reads: dict[str, Any] = {"ok": 0, "missing": 0, "torn": 0, "log_shrank": 0, "last_i": None}

        def reader() -> None:
            last = 0
            while not done.is_set():
                raw = be.read_here("spike/b4/state.json")
                if raw is None:
                    reads["missing"] += 1
                else:
                    try:
                        reads["last_i"] = json.loads(raw)["i"]
                        reads["ok"] += 1
                    except (ValueError, KeyError):
                        reads["torn"] += 1
                n = (be.read_here("spike/b4/log.txt") or b"").count(b"\n")
                if n < last:
                    reads["log_shrank"] += 1
                last = max(last, n)
                time.sleep(1)

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        rc, _, took = ag.run(py(code), timeout=600)
        time.sleep(10)
        done.set()
        th.join(30)
        say("B4.reads_here", reads, f"the writer ran {took:.0f} s, exit {rc}")

        section("E0 one exec, 20 s cap (recorded only)")
        t0 = time.time()
        fin, r = with_give_up(lambda: be.exec_once(sb), 20)
        say("E0.exec", {"finished": fin, "s": round(time.time() - t0, 1),
                        "result": (f"{type(r).__name__}: {r}"[:200] if isinstance(r, BaseException) else r)})  # fmt: skip
    finally:
        be.terminate(sb)


def stream(be: Any, minutes: float) -> None:
    """S3, in its own sandbox and thread: the main process prints a numbered line every second for `minutes`."""
    every = 0.2 if minutes < 1 else 1.0
    n = int(minutes * 60 / every)
    code = f"import time\nfor i in range({n}):\n    print(i, flush=True)\n    time.sleep({every})"
    sb = be.sandbox(timeout=int(minutes * 60) + 900, argv=["python", "-u", "-c", code])
    got, gap, last, how = 0, 0.0, time.time(), "ended"
    res: dict[str, Any] = {}

    def fresh(key: str, upto: int) -> None:
        seen: list[int] = []
        try:
            for line in be.fresh_lines(sb):
                with contextlib.suppress(ValueError):
                    seen.append(int(line))
                if len(seen) >= upto:
                    break
        except Exception as e:
            res[key] = f"{type(e).__name__}: {e}"[:200]
            return
        res[key] = {"lines": len(seen), "from_start": seen[:1] == [0], "contiguous": seen == list(range(len(seen)))}

    try:
        t_mid = time.time() + min(120.0, minutes * 30)
        for line in be.lines(sb):
            now = time.time()
            with contextlib.suppress(ValueError):
                int(line)
                gap, last, got = max(gap, now - last), now, got + 1
            if t_mid and now >= t_mid:
                t_mid = 0.0
                threading.Thread(target=fresh, args=("mid", got), daemon=True).start()
        t_end = time.time()
        while be.poll(sb) is None and time.time() - t_end < 30:
            time.sleep(1)
        how = f"stdout ended, exit {be.poll(sb)}"
    except Exception as e:
        how = f"{type(e).__name__}: {e}"[:200]
    finally:
        fresh("after_end", n)
        with contextlib.suppress(Exception):
            be.terminate(sb)
    found["S3.stream"] = {"minutes": minutes, "lines": got, "of": n, "longest_gap_s": round(gap, 1), "how": how,
                          "fresh_reader_mid": res.get("mid"), "fresh_reader_after_end": res.get("after_end")}  # fmt: skip



def steady(be: Any, a: argparse.Namespace) -> None:
    """F1b, in its own sandbox and thread: the main process commits a part + state.json every second for
    `steady_s`; this Mac reads state.json every second (the real call pattern of §9b.4a, minus listdir)."""
    m = be.mount()
    writer = (f"import json, os, subprocess, time\nd = {m + '/spike/f1b'!r}\nos.makedirs(d + '/parts', exist_ok=True)\n"
              f"for k in range({a.steady_s}):\n"
              "    open(d + f'/parts/p{k:06d}.tmp', 'w').write('z' * 2048 + '\\n')\n"
              "    os.replace(d + f'/parts/p{k:06d}.tmp', d + f'/parts/p{k:06d}')\n"
              "    open(d + '/state.json.tmp', 'w').write(json.dumps({'k': k, 't': time.time()}))\n"
              "    os.replace(d + '/state.json.tmp', d + '/state.json')\n"
              f"    subprocess.run(['sync', {m!r}])\n    time.sleep(1)\n")  # fmt: skip
    sb = be.sandbox(timeout=a.steady_s + 900, argv=["python", "-u", "-c", writer])
    reads, errs, behind, last_k, parts_ok = 0, [], [], None, 0
    t0 = time.time()
    try:
        while time.time() - t0 < a.steady_s + 120 and (be.poll(sb) is None or time.time() - t0 < 30):
            try:
                raw = be.read_here("spike/f1b/state.json")
                reads += 1
                if raw:
                    st = json.loads(raw)
                    if st["k"] != last_k:  # age of each new state when first seen (includes clock skew)
                        last_k = st["k"]
                        behind.append(max(0.0, time.time() - float(st["t"])))
                        if be.read_here(f"spike/f1b/parts/p{int(st['k']):06d}"):
                            parts_ok += 1
            except Exception as e:
                errs.append(f"{type(e).__name__}: {e}"[:120])
            time.sleep(1)
    finally:
        with contextlib.suppress(Exception):
            be.terminate(sb)
    found["F1b.steady"] = {"seconds": a.steady_s, "reads": reads, "errors": len(errs), "first_errors": errs[:3],
                           "states_seen": len(behind), "their_part_readable": parts_ok,
                           "state_age_s": stats(behind)}  # fmt: skip


# ---- F: the follow-up (--follow-up): M9b-3's output through the Volume, push, stdin size, 100k files ------------
def follow_up(be: Any, a: argparse.Namespace, tmp: Path) -> None:
    m = be.mount()
    sb = be.sandbox(timeout=3600)
    try:
        ag = Agent(be, sb)
        section(f"F1a {a.marks} round trips: a stdin message → the sandbox writes state.json + a part and commits → "
                "this Mac reads it through the Volume API")  # fmt: skip
        mark = (f"import json, os, subprocess, sys\nd = {m + '/spike/f1'!r}\nos.makedirs(d + '/parts', exist_ok=True)\n"
                "k = int(sys.argv[1])\nopen(d + f'/parts/{k:012d}.jsonl', 'w').write('x' * 4096 + '\\n')\n"
                "open(d + '/state.json.tmp', 'w').write(json.dumps({'k': k, 'pad': 'y' * 4000}))\n"
                "os.replace(d + '/state.json.tmp', d + '/state.json')\n"
                f"subprocess.run(['sync', {m!r}])")  # fmt: skip
        lat, missed, errs = [], 0, []
        for k in range(a.marks):
            t0 = time.time()
            ag.send("run", argv=[be.fix(sb, x) for x in ["python", "-c", mark, str(k)]])
            seen = False
            while time.time() - t0 < 30:
                try:
                    raw = be.read_here("spike/f1/state.json")
                    if raw and json.loads(raw).get("k") == k:
                        seen = True
                        break
                except Exception as e:
                    errs.append(type(e).__name__)
                time.sleep(0.25)
            if seen:
                lat.append(time.time() - t0)
            else:
                missed += 1
        say("F1a.in_to_visible_s", {**stats(lat), "missed": missed, "read_errors": sorted(set(errs))})
        try:
            parts = be.listdir_here("spike/f1/parts")
            say("F1a.parts_listed", {"n": len(parts), "of": a.marks})
        except Exception as e:
            say("F1a.parts_listed", f"{type(e).__name__}: {e}"[:200])

        section("F2 a file uploaded from this Mac while the sandbox runs: does the mount show it (no reload)?")
        src = tmp / "pushed.txt"
        src.write_text("pushed from the Mac\n")
        be.upload(src, "/spike/f2/pushed.txt")
        src.unlink()
        wait = (f"import os, time\np = {m + '/spike/f2/pushed.txt'!r}\nt = time.time()\n"
                f"while time.time() - t < {a.push_wait_s}:\n"
                "    if os.path.exists(p):\n        print(round(time.time() - t, 1)); break\n    time.sleep(1)\n"
                "else:\n    print('never')")  # fmt: skip
        rc, out, _ = ag.run(py(wait), timeout=a.push_wait_s + 60)
        say("F2.visible_in_sandbox_after_s", out, f"exit {rc}; 'never' = not within {a.push_wait_s} s")

        section("F3 stdin with bigger lines")
        for raw_kb in (256, 768):
            data = os.urandom(4 * MB)
            t0 = time.time()
            i = ag.n + 1
            step = raw_kb * 1024
            for off in range(0, len(data), step):
                be.write(sb, json.dumps({"id": i, "op": "sink", "data": data[off : off + step].hex(),
                                         "last": off + step >= len(data)}) + "\n")  # fmt: skip
            ag.n = i
            r = ag.wait(i, 600)
            say(f"F3.lines_{raw_kb}KB", {"intact": r is not None and r[0].get("sha") == hashlib.sha256(data).hexdigest(),
                                         "s": round(time.time() - t0, 1),
                                         "KB_per_s": round(4096 / max(time.time() - t0, 1e-3))})  # fmt: skip

        section(f"F4 {a.files:,} files: what listing them from here says")
        code = (f"import os\nd = {m + '/spike/many'!r}\n"
                f"for i in range({a.files}):\n    sub = os.path.join(d, str(i // 1000))\n"
                "    if i % 1000 == 0: os.makedirs(sub, exist_ok=True)\n"
                "    open(os.path.join(sub, f'{i}.txt'), 'w').write(str(i))")  # fmt: skip
        rc, out, took = ag.run(py(code))
        say("F4.write", {"exit": rc, "s": round(took, 1)})
        rc, _, took = ag.run(["sync", m])
        say("F4.sync", {"exit": rc, "s": round(took, 1)})
        rc, out, _ = ag.run(py(f"import os\nprint(sum(len(f) for _, _, f in os.walk({m + '/spike/many'!r})))"))
        say("F4.count_inside", out)
        for label in ("now", "after 60 s"):
            if label != "now":
                time.sleep(60)
            t0 = time.time()
            try:
                n = sum(1 for e in be.listdir_here("spike/many", recursive=True) if e[1] == "file")
                rec: Any = {"files": n, "s": round(time.time() - t0, 1)}
            except Exception as e:
                rec = f"{type(e).__name__}: {e}"[:300]
            try:
                subs = [e[0] for e in be.listdir_here("spike/many") if e[1] == "dir"]
                per = sum(sum(1 for e in be.listdir_here(f"spike/many/{d.rsplit('/', 1)[-1]}") if e[1] == "file")
                          for d in subs)  # fmt: skip
                each: Any = {"folders": len(subs), "files": per}
            except Exception as e:
                each = f"{type(e).__name__}: {e}"[:300]
            say(f"F4.listed_here_{label.replace(' ', '_')}", {"recursive": rec, "folder_by_folder": each})
        section("F5 stdin across handles (index restarts at 1 on a new handle)")
        res5: dict[str, Any] = {}
        for label, how in (("create_handle", "orig"), ("from_id_handle", "fresh"), ("create_handle_again", "orig"),
                           ("index_gap_of_5", "gap")):  # fmt: skip
            i = ag.n + 1
            ag.n = i
            try:
                be.write_how(sb, json.dumps({"id": i, "op": "echo", "data": label}) + "\n", how)
                r = ag.wait(i, 30)
                res5[label] = "arrived" if r else "not within 30 s"
            except Exception as e:
                res5[label] = f"{type(e).__name__}: {e}"[:160]
        say("F5.stdin_handles", res5)
    finally:
        be.terminate(sb)

    section("F7 a stdin write straight after create, before the process is up")
    sb = be.sandbox(timeout=900)
    try:
        t0 = time.time()
        try:
            be.write(sb, json.dumps({"id": 900, "op": "echo", "data": "early"}) + "\n")
            early: Any = "written"
        except Exception as e:
            early = f"{type(e).__name__}: {e}"[:160]
        ag = Agent(be, sb)
        r = ag.wait(900, 60)
        say("F7.early_write", {"write": early, "answered": bool(r), "agent_up_after_s": round(time.time() - t0, 1)})
    finally:
        be.terminate(sb)

    section("F8 the Volume mounted twice; sync of the small mount while 500 MB is dirty on the other")
    be.upload_text("/spike/sess/.keep", "keep\n")
    try:
        sb = be.sandbox(timeout=1800, extra=("/pp/sess", "/spike/sess"))
    except Exception as e:
        say("F8.two_mounts", f"refused: {type(e).__name__}: {e}"[:300])
        sb = None
    if sb is not None:
        try:
            ag = Agent(be, sb)
            rc, out, took = ag.run(py(write_code(f"{m}/spike/dirty.bin", a.dirty_mb * MB)))
            say("F8.dirty_write", {"exit": rc, "s": round(took, 1), "out": out[-120:]})
            rc, out, _ = ag.run(py("open('/pp/sess/small.txt', 'w').write('small\\n')"))
            rc, out, took = ag.run(["sync", "/pp/sess"])
            t1 = time.time()
            vis = visible_within(be, "spike/sess/small.txt", 6, 60, 0.5)
            say("F8.sync_small_mount", {"exit": rc, "sync_s": round(took, 1), "small_visible_s": vis,
                                        "dirty_visible_then": be.size_here("spike/dirty.bin") == a.dirty_mb * MB,
                                        "checked_after_s": round(time.time() - t1, 1)})  # fmt: skip
        finally:
            be.terminate(sb)

    section("F9 a big file written slowly without sync: does this Mac see it half-written?")
    sb = be.sandbox(timeout=1800)
    try:
        ag = Agent(be, sb)
        total = a.slow_mb * MB
        slow = (f"import os, time\np = {m + '/spike/slow.bin'!r}\n"
                f"with open(p, 'wb') as f:\n    for _ in range({a.slow_mb // 4}):\n"
                "        f.write(os.urandom(4 << 20)); f.flush(); time.sleep(1)\n")  # fmt: skip
        ag.send("bg", argv=[be.fix(sb, x) for x in py(slow)])
        sizes: list[int] = []
        t0 = time.time()
        while time.time() - t0 < a.slow_mb // 4 + 60:
            n = be.size_here("spike/slow.bin")
            if n is not None and (not sizes or sizes[-1] != n):
                sizes.append(n)
            if n == total:
                break
            time.sleep(1)
        partial = [x for x in sizes if 0 < x < total]
        say("F9.sizes_seen_here", {"distinct": len(sizes), "partial": len(partial), "examples": partial[:5],
                                   "full_seen": total in sizes})  # fmt: skip
    finally:
        be.terminate(sb)


# ---- main ---------------------------------------------------------------------------------------------------
def _stop(*_: Any) -> None:
    raise KeyboardInterrupt  # a SIGTERM cleans up like Ctrl-C


def main() -> int:
    import signal

    signal.signal(signal.SIGTERM, _stop)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fake", action="store_true", help="local processes instead of Modal (checks this script)")
    ap.add_argument("--stream-min", type=float, default=30.0, help="minutes of the stream (S3)")
    ap.add_argument("--no-download", action="store_true", help="skip streaming the big file home (A2)")
    ap.add_argument("--follow-up", action="store_true", help="only the follow-up checks F1–F4 (about 10 minutes)")
    a = ap.parse_args()
    a.big_mb = 4 if a.fake else 3 * 1024
    a.files = 2_000 if a.fake else 100_000
    a.upload_mb = 16 if a.fake else 256
    a.outputs_mb = 2 if a.fake else 50
    a.trips = 20 if a.fake else 200
    a.burst = 600 if a.fake else 6_000
    a.wait_s = 3.0 if a.fake else 60.0
    a.marks = 10 if a.fake else 60
    a.steady_s = 5 if a.fake else 180
    a.push_wait_s = 5 if a.fake else 180
    a.dirty_mb = 8 if a.fake else 500
    a.slow_mb = 8 if a.fake else 120
    if a.follow_up:
        a.steady_s = 10 if a.fake else 1800
    if a.fake:
        a.stream_min = min(a.stream_min, 0.2)

    tmp = Path(tempfile.mkdtemp(prefix="pp-modal-spike-"))
    install = secrets.token_hex(6)  # throwaway: never your PaperPath's install id
    if a.fake:
        be: Any = Fake(tmp / "fake")
    else:
        tid, sec = token()
        be = Real(tid, sec, install)
    print(f"Modal spike · throwaway install {install} · Volume paperpath-{install} · Queue pp-{install}-spike"
          f" · Modal SDK {__import__('modal').__version__} · Python {envs.PYTHON_VERSION}", flush=True)  # fmt: skip
    found.update(started_at=datetime.now(UTC).isoformat(timespec="seconds"), fake=a.fake, install=install)
    say("workspace", be.hello() or "?")
    print("  building the sandbox image (first time only, a minute or two)…", flush=True)
    be.prepare()
    t_all = time.time()
    try:
        if a.follow_up:
            section("F6 a V2 sandbox alive: is it found by tag with sandbox_v2 off?")
            say("F6.v2_listing", be.v2_listing())
            sf = threading.Thread(target=steady, args=(be, a), daemon=True)
            sf.start()  # F1b runs alongside the rest
            follow_up(be, a, tmp)
            section(f"F1b {a.steady_s / 60:g} minutes of a commit a second, read here every second: waiting for it")
            sf.join(a.steady_s + 600)
            say("F1b.steady", found.get("F1b.steady", "still running when the spike gave up on it"))
        else:
            st = threading.Thread(target=stream, args=(be, a.stream_min), daemon=True)
            st.start()  # S3 runs alongside the rest
            transport(be, a)  # first: the answers M9b-3 waits on
            volumes(be, a, tmp)
            section(f"S3 the stream ({a.stream_min:g} min): waiting for it to end")
            st.join(a.stream_min * 60 + 1200)
            say("S3.stream", found.get("S3.stream", "still running when the spike gave up on it"))
    except KeyboardInterrupt:
        print("\nStopped: cleaning up.", flush=True)
    finally:
        be.cleanup()
        for p in tmp.rglob("*.bin"):  # only files this script wrote, one by one
            p.unlink()
    secs = sum(min(time.time(), t + 3 * 3600) - t for t in started.values())
    rate = machines.modal_rates(machines.modal_machine(MACHINE))["per_s"]
    found.update(minutes=round((time.time() - t_all) / 60, 1), sandbox_seconds=round(secs), cost_at_most_usd=round(secs * rate, 3))
    out = Path.home() / ".paperpath" / "spikes" / f"modal-spike-{datetime.now().strftime('%Y%m%d-%H%M%S')}{'-follow-up' if a.follow_up else ''}{'-fake' if a.fake else ''}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, indent=2))
    print(f"\n{found['minutes']} min, about {secs:.0f} sandbox-seconds: at most ${found['cost_at_most_usd']:.2f} at the published rates.")
    print(f"Saved: {out}\nPaste that file (or this output) back to Claude.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
