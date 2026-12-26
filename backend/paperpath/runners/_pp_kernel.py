# mypy: ignore-errors
# (runs inside the notebook environment, not the app, like the run wrapper in remote.py; tested by
#  tests/backend/unit/test_kernel_supervisor.py against a real kernel)
"""PaperPath kernel supervisor (docs/phases/M9b.md §9b.2). Copied into the kernel directory and started
detached (its own session) with the notebook environment's python:

    python _pp_kernel.py <kernel dir>        (reads <kernel dir>/config.json)

It starts ipykernel as a child in its own process group, runs the requests it finds in
gen-<n>/in/ one at a time, writes each one's messages to gen-<n>/out/<seq>.jsonl, and owns the idle
timer, the deadline, the heartbeat and state.json. PaperPath only ever writes request and control files;
it never signals this process or the kernel. Uses jupyter_client from the environment it runs in.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _pp_kcli as kcli

KDIR = os.path.abspath(sys.argv[1])
with open(os.path.join(KDIR, "config.json")) as _f:
    CFG = json.load(_f)
CWD = os.path.join(KDIR, CFG["cwd"])  # absolute (this Mac) or under the kernel dir (remote: "work")
IDLE_S = float(CFG.get("idle_s") or 0)
DEADLINE = float(CFG["deadline_at"]) if CFG.get("deadline_at") else None  # wall clock, epoch seconds
CLOCK = time.monotonic if CFG.get("clock", "monotonic") == "monotonic" else time.time
CELL_CAP = int(CFG.get("cell_cap") or 5 * 1024 * 1024)
FLUSH_S = 0.2
HEARTBEAT_S = float(CFG.get("heartbeat_s") or 10)
# packages installed into a running kernel (docs/phases/M9b.md §9b.13): `<kdir>/overlay`, first on the kernel's
# path; uv and its settings come from `pkgs.json` (written here), never from the kernel's env
GUARD_BIN = os.path.join(KDIR, "bin")
OVERLAY = os.path.join(KDIR, "overlay")
STARTUP = os.path.join(KDIR, "pp_startup.py")

lock = threading.RLock()
st = {
    "alive": True, "gen": 0, "ready": False, "busy": False, "seq": None, "done_seq": -1,
    "started_at": time.time(), "heartbeat": time.time(), "last_activity": time.time(),
    "idle_in_s": None, "end_reason": None, "ended_at": None, "error": None,
}  # fmt: skip
last_activity = CLOCK()
stop_requested = {"reason": None}
withdrawn: set[tuple[int, int]] = set()  # (gen, seq) of queued installs answered `aborted` by a withdraw


def save() -> None:
    with lock:
        st["heartbeat"] = time.time()
        st["idle_in_s"] = (IDLE_S - (CLOCK() - last_activity)) if IDLE_S and not st["busy"] else None
        kcli.atomic_write(os.path.join(KDIR, "state.json"), json.dumps(st).encode())


def touch() -> None:
    global last_activity
    with lock:
        last_activity = CLOCK()
        st["last_activity"] = time.time()


def log(msg: str) -> None:
    with open(os.path.join(KDIR, "log.txt"), "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")


def heartbeat() -> None:
    while st["alive"]:
        time.sleep(HEARTBEAT_S)
        if st["alive"]:
            save()


def kernel_env() -> dict:
    """Built from an allowlist, never inherited: no API keys reach the kernel."""
    keep = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.setdefault("LANG", "C.UTF-8")
    bindir = os.path.dirname(sys.executable)
    env["PATH"] = os.pathsep.join(
        [
            GUARD_BIN,
            os.path.join(OVERLAY, "bin"),
            bindir,
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
    )
    env["PYTHONPATH"] = OVERLAY  # the kernel and every Python it starts import what was installed live
    env["PYTHONUNBUFFERED"] = "1"
    env["MPLBACKEND"] = "module://matplotlib_inline.backend_inline"
    # "{kdir}" in a value is this kernel dir (a remote volume's path is relative to it)
    env.update({str(k): str(v).replace("{kdir}", KDIR) for k, v in (CFG.get("env") or {}).items()})
    return env


# ---- live installs (§9b.13) ------------------------------------------------------------------------
# The kernel's startup file (IPKernelApp.exec_files, so every start, Restart included): the overlay's .pth
# files, then `%pip`, `%uv pip`, `!pip …`, `x = !pip …` and `!python -m pip …` install through _pp_pkgs.
_STARTUP_SRC = """\
def _pp_live_installs():
    import importlib.util
    import sys

    kdir = %(kdir)r
    spec = importlib.util.spec_from_file_location("_pp_pkgs", kdir + "/_pp_pkgs.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_pp_pkgs"] = mod
    spec.loader.exec_module(mod)
    mod.startup(kdir, get_ipython())


_pp_live_installs()
del _pp_live_installs
"""


def install_guards() -> None:
    """Once per supervisor (restarts reuse them): the empty overlay, `pkgs.json` (uv, the overlay, uv's
    allowlisted settings from config.json and from this process's env), the `bin/pip*` shims (reached only
    from a subprocess or `%%bash`: they say to use `%pip`), and the kernel's startup file."""
    import _pp_pkgs as pkgs

    os.makedirs(os.path.join(OVERLAY, "bin"), exist_ok=True)
    env = pkgs.uv_env_from(dict(os.environ), {str(k): str(v) for k, v in (CFG.get("uv_env") or {}).items()})
    uv = CFG.get("uv") or ""
    if not (uv and os.path.isfile(uv)):
        import shutil

        uv = shutil.which("uv") or uv
    kcli.atomic_write(
        os.path.join(KDIR, "pkgs.json"), json.dumps({"uv": uv, "overlay": OVERLAY, "env": env}).encode()
    )
    os.makedirs(GUARD_BIN, exist_ok=True)
    shim = f"#!/bin/sh\necho {_sh_quote(pkgs.USE_PIP)} >&2\nexit 1\n"
    for name in ("pip", "pip3", f"pip3.{sys.version_info.minor}"):
        path = os.path.join(GUARD_BIN, name)
        with open(path, "w") as f:
            f.write(shim)
        os.chmod(path, 0o755)
    with open(STARTUP, "w") as f:
        f.write(_STARTUP_SRC % {"kdir": KDIR})


def _sh_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


# ---- the kernel -----------------------------------------------------------------------------------
km = None
kc = None


def start_kernel() -> None:
    global km, kc
    from jupyter_client import KernelManager

    g = kcli.gen_dir(KDIR, st["gen"])
    os.makedirs(os.path.join(g, "in"), exist_ok=True)
    os.makedirs(os.path.join(g, "out"), exist_ok=True)
    km = KernelManager(kernel_name="python3", connection_file=os.path.join(g, "kernel.json"))
    km.start_kernel(cwd=CWD, env=kernel_env(), extra_arguments=[f"--IPKernelApp.exec_files={STARTUP}"])
    kc = km.client()
    kc.start_channels()
    kc.wait_for_ready(timeout=120)
    with lock:
        st["ready"] = True
    touch()
    save()
    log(f"kernel ready, gen {st['gen']}")


def kill_kernel() -> None:
    global km, kc
    with lock:
        st["ready"] = False
    try:
        if kc is not None:
            kc.stop_channels()
    except Exception:
        pass
    try:
        if km is not None:
            km.shutdown_kernel(now=True)
    except Exception:
        pass
    km = kc = None


def kernel_alive() -> bool:
    try:
        return km is not None and km.is_alive()
    except Exception:
        return False


# ---- control ----------------------------------------------------------------------------------------
def take_ctl() -> list[str]:
    d = os.path.join(KDIR, "ctl")
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json") and not n.startswith("."))
    except FileNotFoundError:
        return []
    ops = []
    for n in names:
        p = os.path.join(d, n)
        try:
            with open(p) as f:
                op = json.load(f).get("op")
        except (OSError, ValueError):
            op = None
        with contextlib.suppress(OSError):
            os.unlink(p)
        if op in kcli.CTL_OPS:
            ops.append(op)
    return ops


# ---- requests ---------------------------------------------------------------------------------------
class Out:
    """One request's output file: JSON lines, capped per cell (the cell keeps running past the cap)."""

    def __init__(self, gen: int, req: dict) -> None:
        self.seq, self.cell = req["seq"], req.get("cell_id")
        self.path = os.path.join(kcli.gen_dir(KDIR, gen), "out", f"{self.seq}.jsonl")
        self.f = open(self.path, "ab")  # noqa: SIM115 (held for the cell's run, closed by close())
        self.written = 0
        self.capped = False

    def emit(self, obj: dict) -> None:
        obj.update(seq=self.seq, cell_id=self.cell)
        line = json.dumps(obj, ensure_ascii=True).encode() + b"\n"
        if obj["t"] != "done":
            if self.capped:
                return
            if self.written + len(line) > CELL_CAP:
                self.capped = True
                note = {
                    "t": "stream",
                    "name": "stderr",
                    "text": "\n[PaperPath: output over the cap; the cell keeps running]\n",
                }
                note.update(seq=self.seq, cell_id=self.cell)
                line = json.dumps(note).encode() + b"\n"
        self.written += len(line)
        self.f.write(line)
        self.f.flush()

    def close(self) -> None:
        self.f.close()


def pending(gen: int) -> list[dict]:
    d = os.path.join(kcli.gen_dir(KDIR, gen), "in")
    try:
        names = [n for n in os.listdir(d) if n.endswith(".json") and not n.startswith(".")]
    except FileNotFoundError:
        return []
    out = []
    for n in names:
        try:
            seq = int(n[:-5])
        except ValueError:
            continue
        if seq > st["done_seq"]:
            try:
                with open(os.path.join(d, n)) as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda r: r["seq"])


def abort(gen: int, req: dict) -> None:
    if (gen, req["seq"]) not in withdrawn:  # a withdrawn install has its answer already
        o = Out(gen, req)
        o.emit({"t": "done", "status": "aborted", "execution_count": None})
        o.close()
    with lock:
        st["done_seq"] = max(st["done_seq"], req["seq"])


def withdraw(gen: int) -> None:
    """The notice's second click: every install still queued (not the one running) ends `aborted` now; the
    main loop skips it when its turn comes."""
    for req in pending(gen):
        if req.get("pkgs") is not None and req["seq"] != st["seq"] and (gen, req["seq"]) not in withdrawn:
            o = Out(gen, req)
            o.emit({"t": "done", "status": "aborted", "execution_count": None})
            o.close()
            withdrawn.add((gen, req["seq"]))


def code_of(gen: int, req: dict) -> tuple[str, bool]:
    """What the kernel runs, and whether it goes into its history. An install's lines go to a file the kernel
    reads; its code is fixed (integers only), never built from them (§9b.13)."""
    if req.get("pkgs") is None:
        return req.get("code", ""), True
    kcli.atomic_write(
        os.path.join(KDIR, "pkgs-in", f"{int(gen)}-{int(req['seq'])}.json"), json.dumps(req["pkgs"]).encode()
    )
    return f"import _pp_pkgs; _pp_pkgs.queued({int(gen)}, {int(req['seq'])})", False


def run(gen: int, req: dict) -> tuple[str, str | None]:
    """Run one request. Returns (status, control op that cut it short or None)."""
    out = Out(gen, req)
    with lock:
        st["busy"], st["seq"] = True, req["seq"]
    save()
    code, history = code_of(gen, req)
    msg_id = kc.execute(code, store_history=history, allow_stdin=False, stop_on_error=False)
    bufs: dict[str, str] = {}
    last_flush = time.monotonic()
    count = None
    status = "ok"
    cut = None

    def flush() -> None:
        nonlocal last_flush
        for name, text in bufs.items():
            if text:
                out.emit({"t": "stream", "name": name, "text": text})
        bufs.clear()
        last_flush = time.monotonic()

    while True:
        for op in take_ctl():
            if op == "interrupt":
                try:
                    km.interrupt_kernel()
                except Exception as e:
                    log(f"interrupt failed: {e}")
            elif op == "keepalive":
                touch()
            elif op == "withdraw":
                withdraw(gen)
            elif op in ("restart", "shutdown") and cut is None:
                cut = op
        if cut or stop_requested["reason"] or (DEADLINE and time.time() > DEADLINE):
            flush()
            status = "aborted"
            break
        try:
            msg = kc.get_iopub_msg(timeout=0.1)
        except queue.Empty:
            if bufs and time.monotonic() - last_flush > FLUSH_S:
                flush()
            if not kernel_alive():
                flush()
                out.emit(
                    {
                        "t": "error",
                        "ename": "KernelDied",
                        "evalue": "The kernel stopped unexpectedly.",
                        "traceback": [],
                    }
                )
                status = "error"
                break
            continue
        if msg.get("parent_header", {}).get("msg_id") != msg_id:
            continue
        t, c = msg["msg_type"], msg["content"]
        if t == "stream":
            bufs[c.get("name", "stdout")] = bufs.get(c.get("name", "stdout"), "") + c.get("text", "")
            if sum(len(v) for v in bufs.values()) > 64 * 1024 or time.monotonic() - last_flush > FLUSH_S:
                flush()
        elif t == "execute_input":
            count = c.get("execution_count")
        elif t in ("display_data", "execute_result"):
            flush()
            out.emit({"t": "display", "kind": t, "data": c.get("data", {})})
        elif t == "clear_output":
            flush()
            out.emit({"t": "clear"})
        elif t == "error":
            flush()
            out.emit(
                {
                    "t": "error",
                    "ename": c.get("ename", ""),
                    "evalue": c.get("evalue", ""),
                    "traceback": c.get("traceback", []),
                }
            )
            status = "error"
        elif t == "status" and c.get("execution_state") == "idle":
            flush()
            break
    if status != "aborted":
        try:
            end = time.monotonic() + 3
            while time.monotonic() < end:
                r = kc.get_shell_msg(timeout=0.5)
                if r.get("parent_header", {}).get("msg_id") == msg_id:
                    status = r["content"].get("status", status)
                    count = r["content"].get("execution_count", count)
                    break
        except queue.Empty:
            pass
    out.emit(
        {
            "t": "done",
            "status": status if status in ("ok", "error", "aborted") else "error",
            "execution_count": count,
        }
    )
    out.close()
    with lock:
        st["busy"], st["seq"] = False, None
        st["done_seq"] = max(st["done_seq"], req["seq"])
    touch()
    save()
    return status, cut


def restart() -> None:
    for req in pending(st["gen"]):
        abort(st["gen"], req)
    kill_kernel()
    with lock:
        st["gen"] += 1
        st["done_seq"] = -1
    save()
    start_kernel()


def end(reason: str) -> None:
    for req in pending(st["gen"]):
        abort(st["gen"], req)
    kill_kernel()
    with lock:
        st.update(alive=False, ready=False, busy=False, end_reason=reason, ended_at=time.time())
    save()
    log(f"ended: {reason}")
    sys.exit(0)


def on_term(*_: object) -> None:
    stop_requested["reason"] = "stopped"


def main() -> None:
    with contextlib.suppress(OSError):
        os.setsid()  # leave PaperPath's session: closing PaperPath doesn't reach us
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    save()
    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        install_guards()
    except Exception as e:  # live installs that can't be set up never stop the kernel
        log(f"live installs not set up: {e}")
    try:
        start_kernel()
    except Exception as e:
        with lock:
            st["error"] = f"{type(e).__name__}: {e}"[:500]
        log(f"kernel start failed: {e}")
        end("crashed")
    aborted_batches: set[str] = set()
    while True:
        for op in take_ctl():
            if op == "keepalive":
                touch()
                save()
            elif op == "withdraw":
                withdraw(st["gen"])
            elif op == "restart":
                restart()
                aborted_batches.clear()
            elif op == "shutdown":
                end("stopped")
        if stop_requested["reason"]:
            end(stop_requested["reason"])
        if DEADLINE and time.time() > DEADLINE:
            end("deadline")
        if not kernel_alive():
            end("crashed")
        for req in pending(st["gen"]):
            if (st["gen"], req["seq"]) in withdrawn:
                abort(st["gen"], req)
                continue
            if req.get("batch") in aborted_batches:
                abort(st["gen"], req)
                continue
            status, cut = run(st["gen"], req)
            if status != "ok" and req.get("batch"):
                aborted_batches.add(req["batch"])  # a batch stops at its first error (as Jupyter does)
            if cut == "restart":
                restart()
                aborted_batches.clear()
                break
            if cut == "shutdown":
                end("stopped")
            if stop_requested["reason"]:
                end(stop_requested["reason"])
            if DEADLINE and time.time() > DEADLINE:
                end("deadline")
        if IDLE_S and not st["busy"] and CLOCK() - last_activity > IDLE_S:
            end("idle")
        time.sleep(0.1)


if __name__ == "__main__":
    main()
