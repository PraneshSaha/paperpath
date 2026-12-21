"""The Modal spike (docs/phases/M9c.md §c.3 and docs/phases/M9b.md §9b.4). Run it yourself, with your own token:

    uv run python scripts/modal_spike.py              # the whole spike, about 45 minutes, well under $1
    uv run python scripts/modal_spike.py --stream-min 5   # a shorter streaming exec (B3)
    uv run python scripts/modal_spike.py --fake       # checks this script offline: local processes, no Modal

It measures; it doesn't pass or fail PaperPath. Each answer is printed as it comes and all of them are saved to
~/.paperpath/spikes/modal-spike-<time>.json at the end: paste that file (or the printed summary) back.

It uses the token saved in PaperPath (Preferences → Compute), or MODAL_TOKEN_ID / MODAL_TOKEN_SECRET. Everything
runs in a throwaway install (a fresh id, its own Volume `paperpath-<id>`, sandboxes tagged with that id), so it
never touches your real PaperPath's sandboxes or Volume. CPU-only sandboxes. At the end it terminates every
sandbox it started and deletes the throwaway Volume it created (by its exact name, printed first).

Volumes (M9c):
  A1 a small write: visible to this Mac without a commit? after `sync <mount>` inside the sandbox?
  A2 a 3 GB file: how long writing, `sync` and becoming visible here take; streaming it home (MB/s)
  A3 uncommitted writes when the sandbox is terminated through the API, and when it hits its timeout
  A4 100,000 files (PaperPath's per-volume cap) committed and listed
  A5 a sub-path, read-only mount: sees only its folder, refuses writes
  A6 uploading 256 MB from this Mac (MB/s)
Notebook sessions (M9b-3):
  B1 exec latency p50/p95 over 200 calls while the main process keeps every core busy; hangs
  B2 stdin: 1 MB through `cat` intact; 20 line round trips over one exec
  B3 one streaming exec for 30 minutes: lines received, the longest gap, how it ended (runs alongside A)
  B4 append + rename on the Volume: does this Mac ever read a torn state.json, does the log only grow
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
from paperpath.runners.modal_client import VOL, ModalClient  # noqa: E402

GB, MB = 1024**3, 1024**2
EXEC_GIVE_UP_S = 15.0  # as PaperPath's Stop: an exec that hasn't returned by then counts as hung
MACHINE = {"gpu": "", "cpu": 1.0, "memory_gib": 4}  # one core, 4 GiB: room to write 3 GB through the page cache
found: dict[str, Any] = {}
EXEC_DNS_S = 180  # how long exec retries an unreachable sandbox host
started: dict[str, float] = {}  # sandbox → created at, for the cost line


def say(key: str, value: Any, note: str = "") -> None:
    found[key] = value
    shown = json.dumps(value) if not isinstance(value, str) else value
    print(f"  {key}: {shown}" + (f"  ({note})" if note else ""), flush=True)


def section(title: str) -> None:
    print(f"\n{title}", flush=True)


# ---- what runs where: Modal, or (--fake) local processes ----------------------------------------------------
class Proc:
    """An exec: write stdin, read stdout, wait."""

    def write(self, data: bytes) -> None: ...
    def close_stdin(self) -> None: ...
    def lines(self) -> Any: ...
    def read(self) -> bytes: ...
    def wait(self) -> int: ...


class Real:
    def __init__(self, tid: str, sec: str, install: str) -> None:
        self.cl = ModalClient(tid, sec)
        self.m = self.cl.m
        self.install = install
        self.vol = self.cl.volume(install)
        self.image: Any = None

    def hello(self) -> str | None:
        return self.cl.hello()

    def prepare(self) -> None:
        self.image = self.cl.build_image([])

    def sandbox(self, argv: list[str], *, timeout: int, sub_path: str | None = None, read_only: bool = False) -> Any:
        v = self.vol.with_mount_options(sub_path=sub_path, read_only=read_only) if (sub_path or read_only) else self.vol
        cpu, mem = machines.modal_request(machines.modal_machine(MACHINE))
        sb = self.m.Sandbox.create(*argv, app=self.cl.app(), image=self.image, volumes={VOL: v}, workdir="/",
                                   tags={"paperpath": self.install, "spike": "1"}, timeout=timeout,
                                   cpu=(cpu, MACHINE["cpu"]), memory=(mem, MACHINE["memory_gib"] * 1024),
                                   client=self.cl.client)  # fmt: skip
        started[sb.object_id] = time.time()
        return sb

    def exec(self, sb: Any, argv: list[str], timeout: int = 600) -> Proc:
        # Exec talks straight to the sandbox's own host (task-….w.modal.host). Right after a create, that name may
        # not resolve yet (and macOS caches the miss), so retry for up to EXEC_DNS_S and record how long it took.
        t0, tries = time.time(), 0
        while True:
            try:
                p = sb.exec(*argv, timeout=timeout, text=False)
                break
            except Exception as e:
                if "ConnectionError" not in {c.__name__ for c in type(e).__mro__}:
                    raise
                tries += 1
                if time.time() - t0 > EXEC_DNS_S:
                    print(f"  exec still can't reach the sandbox after {EXEC_DNS_S} s: {e}\n"
                          "  Your DNS may be blocking *.w.modal.host (a Pi-hole, VPN or filter?).", flush=True)  # fmt: skip
                    raise
                time.sleep(min(2.0 * tries, 10.0))
        if tries:
            found.setdefault("exec_unreachable_waits_s", []).append(round(time.time() - t0, 1))
            print(f"  (exec reached the sandbox after {time.time() - t0:.0f} s and {tries} failed tries)", flush=True)

        class P(Proc):
            def write(self, data: bytes) -> None:
                p.stdin.write(data)
                p.stdin.drain()

            def close_stdin(self) -> None:
                p.stdin.write_eof()
                p.stdin.drain()

            def lines(self) -> Any:
                buf = b""
                for chunk in p.stdout:
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        yield line

            def read(self) -> bytes:
                return bytes(p.stdout.read())

            def wait(self) -> int:
                return int(p.wait())

        return P()

    def poll(self, sb: Any) -> int | None:
        return sb.poll()

    def terminate(self, sb: Any) -> None:
        sb.terminate()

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

    def read_here(self, path: str) -> bytes | None:
        return self.cl.read(self.install, path)

    def download(self, path: str, dst: Path) -> int:
        with dst.open("wb") as f:
            return int(self.vol.read_file_into_fileobj(path, f))

    def upload(self, src: Path, dest: str) -> None:
        with self.vol.batch_upload(force=True) as b:
            b.put_file(str(src), dest)

    def cleanup(self) -> str:
        name = f"paperpath-{self.install}"
        self.m.Volume.objects.delete(name, allow_missing=True, client=self.cl.client)
        return name


class Fake:
    """Local stand-ins: a sandbox is a process whose `/pp/vol` is a temp folder (paths are rewritten). Writes
    are visible at once (no commits): this only checks that the spike runs from start to end."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.vol = root / "vol"
        self.vol.mkdir(parents=True)
        self.procs: list[Any] = []

    def hello(self) -> str | None:
        return "fake"

    def prepare(self) -> None:
        return None

    def _argv(self, argv: list[str], base: Path) -> list[str]:
        return [sys.executable if a == "python" else a.replace(VOL, str(base)) for a in argv]

    def sandbox(self, argv: list[str], *, timeout: int, sub_path: str | None = None, read_only: bool = False) -> Any:
        base = self.vol / sub_path.strip("/") if sub_path else self.vol
        if argv is BUSY:  # one spinning core is enough to check the script; never all of this Mac's
            argv = ["python", "-c", "import time\nt = time.time()\nwhile True: pass"]
        base.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen(self._argv(argv, base), start_new_session=True)
        self.procs.append(p)
        p.base = base  # type: ignore[attr-defined]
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

    def exec(self, sb: Any, argv: list[str], timeout: int = 600) -> Proc:
        q = subprocess.Popen(self._argv(argv, sb.base), stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        class P(Proc):
            def write(self, data: bytes) -> None:
                assert q.stdin
                q.stdin.write(data)
                q.stdin.flush()

            def close_stdin(self) -> None:
                assert q.stdin
                q.stdin.close()

            def lines(self) -> Any:
                assert q.stdout
                for line in q.stdout:
                    yield line.rstrip(b"\n")

            def read(self) -> bytes:
                assert q.stdout
                return q.stdout.read()

            def wait(self) -> int:
                return q.wait(timeout)

        return P()

    def poll(self, sb: Any) -> int | None:
        return sb.poll()

    def terminate(self, sb: Any) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(sb.pid, 9)  # the whole sandbox, children too
        sb.wait()

    def mount(self) -> str:
        return VOL

    def size_here(self, path: str) -> int | None:
        p = self.vol / path
        return p.stat().st_size if p.is_file() else None

    def count_here(self, path: str) -> int:
        return sum(1 for p in (self.vol / path).rglob("*") if p.is_file())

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

    def cleanup(self) -> str:
        for p in self.procs:  # every "sandbox" this run started, children too
            if p.poll() is None:
                self.terminate(p)
        return str(self.vol)


# ---- helpers ------------------------------------------------------------------------------------------------
IDLE = ["python", "-c", "import time\nwhile True: time.sleep(60)"]
BUSY = ["python", "-c", "import os, multiprocessing as mp\n"
        "def spin():\n    while True: pass\n"
        "if __name__ == '__main__':\n    [mp.Process(target=spin).start() for _ in range(max(1, os.cpu_count() or 1))]\n"
        "    import time\n    while True: time.sleep(60)"]  # fmt: skip


def run(be: Any, sb: Any, code: str, timeout: int = 1800) -> tuple[int, str, float]:
    """A python snippet in the sandbox; (exit code, stdout, seconds)."""
    t0 = time.time()
    p = be.exec(sb, ["python", "-c", code], timeout=timeout)
    out = p.read().decode(errors="replace")
    return p.wait(), out.strip(), time.time() - t0


def sync(be: Any, sb: Any, path: str) -> tuple[int, float]:
    t0 = time.time()
    p = be.exec(sb, ["sync", path], timeout=1800)
    p.read()
    return p.wait(), time.time() - t0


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


def volumes(be: Any, a: argparse.Namespace, tmp: Path) -> None:
    m = be.mount()
    big = a.big_mb * MB
    sb = be.sandbox(IDLE, timeout=3 * 3600)
    try:
        section("A1 a small write: visible without a commit? after sync?")
        run(be, sb, write_code(f"{m}/spike/small.bin", 4096))
        say("A1.visible_without_commit_s", visible_within(be, "spike/small.bin", 4096, a.wait_s),
            f"polled for {a.wait_s:.0f} s; null = not visible")  # fmt: skip
        rc, took = sync(be, sb, m)
        say("A1.sync", {"exit": rc, "s": round(took, 1)})
        say("A1.visible_after_sync_s", visible_within(be, "spike/small.bin", 4096, 120), "null = sync didn't commit")

        section(f"A2 a {a.big_mb / 1024:.1f} GB file: write, sync, visible here, streamed home")
        rc, out, took = run(be, sb, write_code(f"{m}/spike/big.bin", big))
        say("A2.write_s", out if rc == 0 else f"exit {rc}: {out[-200:]}")
        rc, took = sync(be, sb, m)
        say("A2.sync", {"exit": rc, "s": round(took, 1)})
        say("A2.visible_after_sync_s", visible_within(be, "spike/big.bin", big, 900, 5), "null = not within 15 min")
        if be.size_here("spike/big.bin") == big and not a.no_download:
            dst = tmp / "big.bin"
            t0 = time.time()
            n = be.download("spike/big.bin", dst)
            took = time.time() - t0
            say("A2.download", {"bytes": n, "s": round(took, 1), "MB_per_s": round(n / MB / max(took, 1e-3), 1)})
            dst.unlink()  # the one file this script wrote here
    finally:
        be.terminate(sb)

    section("A3 uncommitted writes: terminate, and timeout")
    sb = be.sandbox(IDLE, timeout=3600)
    run(be, sb, write_code(f"{m}/spike/at-terminate.bin", 1 * MB))
    be.terminate(sb)
    say("A3.kept_after_terminate", visible_within(be, "spike/at-terminate.bin", MB, 90) is not None)
    sb = be.sandbox(IDLE, timeout=60)
    run(be, sb, write_code(f"{m}/spike/at-timeout.bin", 1 * MB))
    t0 = time.time()
    while be.poll(sb) is None and time.time() - t0 < 180:
        time.sleep(3)
    say("A3.timeout_ended_after_s", round(time.time() - started.get(getattr(sb, "object_id", str(getattr(sb, "pid", ""))), t0)))
    say("A3.kept_after_timeout", visible_within(be, "spike/at-timeout.bin", MB, 90) is not None)

    section(f"A4 {a.files:,} files committed and listed")
    sb = be.sandbox(IDLE, timeout=3600)
    try:
        code = (f"import os, time\nd = {m + '/spike/many'!r}\nt = time.time()\n"
                f"for i in range({a.files}):\n    sub = os.path.join(d, str(i // 1000))\n"
                "    if i % 1000 == 0: os.makedirs(sub, exist_ok=True)\n"
                "    open(os.path.join(sub, f'{i}.txt'), 'w').write(str(i))\n"
                "print(round(time.time() - t, 1))")  # fmt: skip
        rc, out, _ = run(be, sb, code)
        say("A4.write", {"exit": rc, "s": out[-200:]})
        rc, took = sync(be, sb, m)
        say("A4.sync", {"exit": rc, "s": round(took, 1)})
        t0 = time.time()
        n = be.count_here("spike/many")
        say("A4.listed_here", {"files": n, "of": a.files, "list_s": round(time.time() - t0, 1)})
    finally:
        be.terminate(sb)

    section("A5 a sub-path, read-only mount")
    try:
        sb = be.sandbox(IDLE, timeout=600, sub_path="/spike/many/0", read_only=True)
        try:
            code = (f"import os\nprint(len(os.listdir({m!r})))\n"
                    f"try:\n    open({m + '/x'!r}, 'w').write('no'); print('write ok')\n"
                    "except OSError as e:\n    print('write refused', e.errno)")  # fmt: skip
            rc, out, _ = run(be, sb, code)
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


# ---- B: exec -------------------------------------------------------------------------------------------------
def execs(be: Any, a: argparse.Namespace) -> None:
    m = be.mount()
    section(f"B1 exec latency over {a.execs} calls, every core busy")
    sb = be.sandbox(BUSY, timeout=3600)
    try:
        time.sleep(5)
        lat, hung, errors = [], 0, []
        for _ in range(a.execs):
            t0 = time.time()
            done, r = with_give_up(lambda: be.exec(sb, ["true"], timeout=60).wait(), EXEC_GIVE_UP_S)
            if not done:
                hung += 1
            elif isinstance(r, BaseException):
                errors.append(type(r).__name__)
            else:
                lat.append(time.time() - t0)
        q = statistics.quantiles(lat, n=20) if len(lat) >= 20 else []
        say("B1.latency_s", {"n": len(lat), "p50": round(statistics.median(lat), 3) if lat else None,
                             "p95": round(q[18], 3) if q else None, "max": round(max(lat), 3) if lat else None,
                             "hung": hung, "errors": sorted(set(errors))})  # fmt: skip

        section("B2 stdin")
        data = os.urandom(MB)
        p = be.exec(sb, ["cat"], timeout=120)
        back: dict[str, bytes] = {}
        rd = threading.Thread(target=lambda: back.update(b=p.read()), daemon=True)
        rd.start()  # read while writing: a full pipe would otherwise stall both ends
        for i in range(0, len(data), 64 * 1024):
            p.write(data[i : i + 64 * 1024])
        p.close_stdin()
        rd.join(120)
        got = back.get("b", b"")
        p.wait()
        say("B2.cat_1MB_intact", hashlib.sha256(got).hexdigest() == hashlib.sha256(data).hexdigest(), f"{len(got)} bytes back")
        p = be.exec(sb, ["python", "-u", "-c", "import sys\nfor line in sys.stdin:\n    print('ok', line.strip(), flush=True)"], timeout=300)  # fmt: skip
        it, rt = p.lines(), []
        for i in range(20):
            t0 = time.time()
            p.write(f"{i}\n".encode())
            ok, line = with_give_up(lambda: next(it), EXEC_GIVE_UP_S)
            if not ok or line != f"ok {i}".encode():
                say("B2.round_trip_broke_at", i, repr(line)[:80])
                break
            rt.append(time.time() - t0)
        p.close_stdin()
        say("B2.round_trip_s", {"n": len(rt), "p50": round(statistics.median(rt), 3) if rt else None,
                                "max": round(max(rt), 3) if rt else None})  # fmt: skip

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
        reads = {"ok": 0, "missing": 0, "torn": 0, "log_shrank": 0, "last_i": None}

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
        rc, _, took = run(be, sb, code, timeout=600)
        time.sleep(10)
        done.set()
        th.join(30)
        say("B4.reads_here", reads, f"the writer ran {took:.0f} s, exit {rc}")
    finally:
        be.terminate(sb)


def stream(be: Any, minutes: float) -> None:
    """B3, in its own sandbox and thread: one exec printing a line every 5 s for `minutes`."""
    every = 1.0 if minutes < 1 else 5.0
    n = int(minutes * 60 / every)
    sb = be.sandbox(IDLE, timeout=int(minutes * 60) + 900)
    got, gap, last = 0, 0.0, time.time()
    how = "ended"
    try:
        p = be.exec(sb, ["python", "-u", "-c", f"import time\nfor i in range({n}):\n    print(i, flush=True)\n    time.sleep({every})"],
                    timeout=int(minutes * 60) + 600)  # fmt: skip
        for _line in p.lines():
            now = time.time()
            gap, last, got = max(gap, now - last), now, got + 1
        how = f"ended, exit {p.wait()}"
    except Exception as e:
        how = f"{type(e).__name__}: {e}"[:200]
    finally:
        with contextlib.suppress(Exception):
            be.terminate(sb)
    found["B3.stream"] = {"minutes": minutes, "lines": got, "of": n, "longest_gap_s": round(gap, 1), "how": how}


# ---- main ---------------------------------------------------------------------------------------------------
def _stop(*_: Any) -> None:
    raise KeyboardInterrupt  # a SIGTERM cleans up like Ctrl-C


def main() -> int:
    import signal

    signal.signal(signal.SIGTERM, _stop)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fake", action="store_true", help="local processes instead of Modal (checks this script)")
    ap.add_argument("--stream-min", type=float, default=30.0, help="minutes of the streaming exec (B3)")
    ap.add_argument("--no-download", action="store_true", help="skip streaming the big file home (A2)")
    a = ap.parse_args()
    a.big_mb = 4 if a.fake else 3 * 1024
    a.files = 2_000 if a.fake else 100_000
    a.upload_mb = 16 if a.fake else 256
    a.execs = 20 if a.fake else 200
    a.wait_s = 3.0 if a.fake else 60.0
    if a.fake:
        a.stream_min = min(a.stream_min, 0.2)

    tmp = Path(tempfile.mkdtemp(prefix="pp-modal-spike-"))
    install = secrets.token_hex(6)  # throwaway: never your PaperPath's install id
    if a.fake:
        be: Any = Fake(tmp / "fake")
    else:
        tid, sec = token()
        be = Real(tid, sec, install)
    print(f"Modal spike · throwaway install {install} · Volume paperpath-{install}"
          f" · Modal SDK {__import__('modal').__version__} · Python {envs.PYTHON_VERSION}", flush=True)  # fmt: skip
    found.update(started_at=datetime.now(UTC).isoformat(timespec="seconds"), fake=a.fake, install=install)
    say("workspace", be.hello() or "?")
    be.prepare()
    t_all = time.time()
    st = threading.Thread(target=stream, args=(be, a.stream_min), daemon=True)
    st.start()  # B3 runs alongside the rest
    try:
        volumes(be, a, tmp)
        execs(be, a)
        section(f"B3 the streaming exec ({a.stream_min:g} min) — waiting for it to end")
        st.join(a.stream_min * 60 + 1200)
        say("B3.stream", found.get("B3.stream", "still running when the spike gave up on it"))
    except KeyboardInterrupt:
        print("\nStopped: cleaning up.", flush=True)
    finally:
        if a.fake:
            be.cleanup()
        else:
            with contextlib.suppress(Exception):
                for s in be.m.Sandbox.list(app_id=be.cl.app().app_id, tags={"paperpath": install}, client=be.cl.client):
                    s.terminate()
            name = f"paperpath-{install}"
            print(f"\nDeleting the throwaway Volume {name} (made by this run)…", flush=True)
            try:
                be.cleanup()
            except Exception as e:
                print(f"  couldn't ({type(e).__name__}); delete it with `modal volume delete {name}`", flush=True)
        for p in tmp.rglob("*.bin"):  # only files this script wrote, one by one
            p.unlink()
    secs = sum(min(time.time(), t + 3 * 3600) - t for t in started.values())
    rate = machines.modal_rates(machines.modal_machine(MACHINE))["per_s"]
    found.update(minutes=round((time.time() - t_all) / 60, 1), sandbox_seconds=round(secs), cost_at_most_usd=round(secs * rate, 3))
    out = Path.home() / ".paperpath" / "spikes" / f"modal-spike-{datetime.now().strftime('%Y%m%d-%H%M%S')}{'-fake' if a.fake else ''}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, indent=2))
    print(f"\n{found['minutes']} min, about {secs:.0f} sandbox-seconds: at most ${found['cost_at_most_usd']:.2f} at the published rates.")
    print(f"Saved: {out}\nPaste that file (or this output) back to Claude.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
