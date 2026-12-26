# mypy: ignore-errors
# (runs inside a Modal sandbox as its main process, not in the app; tested end to end on FakeModal by
#  tests/backend/integration/test_kernels_modal.py and alone by tests/backend/unit/test_modal_bridge.py)
"""PaperPath's Modal bridge (docs/phases/M9b.md §9b.4a). The main process of a notebook session's sandbox:

    python _pp_mbridge.py <session folder on the sessions Volume> <that Volume's mount>

Modal's `exec` can't be relied on (it connects to the sandbox's own host, which some resolvers refuse), so
PaperPath reaches the kernel only through two things that go through api.modal.com:

- **in**: this process's stdin. One JSON line per message `{id, kind, ...}`; ids are applied strictly in
  order (later ones wait for the missing one, a repeated one is ignored), and the highest applied id is
  acknowledged in state.json. kinds: `execute {gen, seq, batch, cell_id, code}`, `ctl {op}`,
  `push {path, off, data (base64), last}`, `pull {}`.
- **out**: files on the sessions Volume, committed with `sync <mount>`. Each request's output file is
  copied as immutable numbered parts `out/g<gen>-s<seq>/p<n>.jsonl` (≤ 1 MB, written tmp + rename), and
  `state.json` says, per open request, how many parts and bytes there are and whether it is done.

The supervisor (`_pp_kernel.py`, unchanged) runs with its kernel folder on the sandbox's local disk; its
protocol is the one every other machine uses. Standard library only; stdin EOF doesn't end the bridge; the
bridge's own end ends the sandbox (after a last copy, a last pull of outputs/ and a last commit).
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

SESS = os.path.abspath(sys.argv[1])  # /pp/sess/<sid>
MOUNT = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(SESS)
SID = os.path.basename(SESS)
BOOT = os.path.join(SESS, "boot")
KD = ""  # the kernel folder on the sandbox's local disk, made fresh in boot()
sys.path.insert(0, BOOT)
import _pp_kcli as kcli  # noqa: E402

PART_MAX = 1024 * 1024
FAST_S = 1.0  # a cell's first 30 s: commit every second
FAST_FOR_S = 30.0
SLOW_S = 5.0  # then every 5 s, or sooner once 4 KB is waiting
SLOW_BYTES = 4096
BEAT_S = 10.0  # idle: a commit (state.json with bridge_at) this often
MANY_PARTS = 2000  # past this many parts a request's bytes are cut only in 64 KB pieces
OUTPUTS_MAX = 200 * 1024 * 1024
TICK_S = 0.2

msgs: queue.Queue = queue.Queue()
applied = 0
waiting: dict[int, dict] = {}  # id → message, until every lower id is applied
pulled = 0
executes: dict[tuple[int, int], str] = {}  # (gen, seq) → cell id, every execute applied
copied: dict[tuple[int, int], dict] = {}  # (gen, seq) → {parts, bytes, done, first, done_at}
pending_bytes = 0
last_commit = 0.0
dirty = True
outputs_seen: dict[str, tuple[int, int]] = {}


def log(s: str) -> None:
    sys.stderr.write(f"{time.strftime('%H:%M:%S')} bridge: {s}\n")
    sys.stderr.flush()


def atomic(path: str, data: bytes) -> None:
    kcli.atomic_write(path, data)


def commit() -> None:
    """Make what's written on the sessions Volume visible outside the sandbox (Modal commits on `sync`)."""
    global last_commit
    try:
        subprocess.run(["sync", MOUNT], timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"sync failed: {e}")
    last_commit = time.monotonic()


def supervisor_state() -> dict:
    return kcli.state(KD) or {"alive": True, "gen": 0, "ready": False, "busy": False}


# ---- in -------------------------------------------------------------------------------------------------
def reader() -> None:
    """stdin lines → the queue. EOF (or a broken stream) ends only this thread, never the bridge."""
    try:
        for line in sys.stdin.buffer:
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except ValueError:
                log("a line that isn't JSON was ignored")
                continue
            if isinstance(m, dict) and isinstance(m.get("id"), int) and not isinstance(m.get("id"), bool):
                msgs.put(m)
    except Exception as e:
        log(f"stdin ended: {type(e).__name__}")


def safe_rel(p: object) -> str | None:
    if not isinstance(p, str) or not p or p.startswith("/") or "\\" in p or "\x00" in p:
        return None
    parts = p.split("/")
    if any(x in ("", ".", "..") for x in parts):
        return None
    return p


def abort_done(gen: int, seq: int, cell_id: str | None) -> None:
    """A request the kernel will never run (its gen is over): its output file ends `aborted`."""
    p = os.path.join(kcli.gen_dir(KD, gen), "out", f"{seq}.jsonl")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if has_done(p):
        return
    line = {"t": "done", "status": "aborted", "execution_count": None, "seq": seq, "cell_id": cell_id}
    with open(p, "ab") as f:
        f.write(json.dumps(line).encode() + b"\n")


def has_done(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4096))
            tail = f.read()
    except FileNotFoundError:
        return False
    lines = tail.rstrip(b"\n").split(b"\n")
    try:
        return bool(lines) and json.loads(lines[-1]).get("t") == "done"
    except ValueError:
        return False


def apply(m: dict) -> None:
    global pulled, dirty
    kind = m.get("kind")
    if kind == "execute":
        req = {k: m.get(k) for k in ("seq", "batch", "cell_id", "code", "pkgs")}
        gen = m.get("gen")
        try:
            gen, seq = kcli._int(gen, "gen"), kcli._int(req["seq"], "seq")
        except ValueError:
            log("an execute with a bad gen or seq was ignored")
            return
        executes[(gen, seq)] = str(req.get("cell_id") or "")
        if gen != int(supervisor_state().get("gen", 0)):
            abort_done(gen, seq, req.get("cell_id"))  # an old gen: answered at once, never stranded
            return
        try:
            kcli.put(KD, gen, req)
        except ValueError as e:
            log(f"execute refused: {e}")
            abort_done(gen, seq, req.get("cell_id"))
    elif kind == "ctl":
        op = m.get("op")
        if op in kcli.CTL_OPS:  # named by id, zero-padded: filename order is id order
            atomic(os.path.join(KD, "ctl", f"{m['id']:012d}.json"), json.dumps({"op": op}).encode())
    elif kind == "push":
        rel = safe_rel(m.get("path"))
        if rel is None:
            log("a push with a bad path was ignored")
            return
        try:
            data = base64.b64decode(m.get("data") or "", validate=True)
            off = kcli._int(m.get("off", 0), "offset")
        except (ValueError, TypeError):
            log("a push with bad data was ignored")
            return
        dst = os.path.join(KD, "work", rel)
        part = os.path.join(KD, ".push", rel)
        os.makedirs(os.path.dirname(part), exist_ok=True)
        with open(part, "r+b" if off and os.path.exists(part) else "wb") as f:
            f.seek(off)
            f.write(data)
            f.truncate()
        if m.get("last"):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(part, dst)
    elif kind == "pull":
        pull_outputs()
        pulled = m["id"]
        dirty = True
    else:
        log(f"unknown message kind {kind!r} ignored")


def take_messages() -> bool:
    """Apply what arrived, strictly in id order. Returns whether anything was applied."""
    global applied
    got = False
    while True:
        try:
            m = msgs.get_nowait()
        except queue.Empty:
            break
        if m["id"] > applied:
            waiting.setdefault(m["id"], m)
    while applied + 1 in waiting:
        m = waiting.pop(applied + 1)
        try:
            apply(m)
        except Exception as e:
            log(f"message {m['id']} failed: {type(e).__name__}: {e}")
        applied += 1
        got = True
    return got


# ---- out ------------------------------------------------------------------------------------------------
def out_files() -> list[tuple[int, int, str]]:
    found = []
    try:
        gens = [n for n in os.listdir(KD) if n.startswith("gen-")]
    except FileNotFoundError:
        return []
    for g in gens:
        try:
            gen = int(g[4:])
            names = os.listdir(os.path.join(KD, g, "out"))
        except (ValueError, FileNotFoundError):
            continue
        for n in names:
            if n.endswith(".jsonl") and not n.startswith("."):
                with contextlib.suppress(ValueError):
                    found.append((gen, int(n[:-6]), os.path.join(KD, g, "out", n)))
    return found


def part_dir(gen: int, seq: int) -> str:
    return os.path.join(SESS, "out", f"g{gen}-s{seq}")


def copy_out(force: bool) -> tuple[int, bool]:
    """New bytes of every output file (up to its last newline) → parts. `force`: cut every waiting byte
    now (a commit is due). Returns (bytes waiting, whether a request finished)."""
    waiting_bytes, finished = 0, False
    now = time.monotonic()
    for gen, seq, path in out_files():
        c = copied.setdefault(
            (gen, seq), {"parts": 0, "bytes": 0, "done": False, "first": now, "done_at": None}
        )
        if c["done"]:
            continue
        try:
            with open(path, "rb") as f:
                f.seek(c["bytes"])
                data = f.read(kcli.MAX_REQUEST * 40)
        except FileNotFoundError:
            continue
        end = data.rfind(b"\n")
        if end < 0:
            continue
        data = data[: end + 1]
        done = has_done(path) and len(data) + c["bytes"] >= os.path.getsize(path)
        if not done and not force:
            waiting_bytes += len(data)
            continue
        if not done and c["parts"] >= MANY_PARTS and len(data) < 64 * 1024:
            waiting_bytes += len(data)
            continue
        d = part_dir(gen, seq)
        os.makedirs(d, exist_ok=True)
        for i in range(0, len(data), PART_MAX):
            atomic(os.path.join(d, f"p{c['parts']:06d}.jsonl"), data[i : i + PART_MAX])
            c["parts"] += 1
        c["bytes"] += len(data)
        if done:
            c["done"], c["done_at"] = True, time.time()
            atomic(
                os.path.join(d, "index.json"),
                json.dumps({"parts": c["parts"], "out_bytes": c["bytes"], "done": True}).encode(),
            )
            finished = True
    return waiting_bytes, finished


def abort_stranded() -> None:
    """An execute applied for a gen that's over, whose file never got its `done` (a restart raced it)."""
    gen = int(supervisor_state().get("gen", 0))
    for (g, q), cell in list(executes.items()):
        if g < gen:
            abort_done(g, q, cell)
            executes.pop((g, q), None)
        elif g == gen and q <= int(supervisor_state().get("done_seq", -1)):
            executes.pop((g, q), None)


def pull_outputs() -> None:
    """work/outputs/ → <session>/outputs/ (changed files only, each tmp + rename; over 200 MB stays)."""
    src = os.path.join(KD, "work", "outputs")
    dst = os.path.join(SESS, "outputs")
    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
        for n in fns:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                continue
            rel = os.path.relpath(p, src)
            try:
                st = os.stat(p)
            except FileNotFoundError:
                continue
            if st.st_size > OUTPUTS_MAX or outputs_seen.get(rel) == (st.st_size, st.st_mtime_ns):
                continue
            t = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(t), exist_ok=True)
            tmp = os.path.join(os.path.dirname(t), f".{os.path.basename(t)}.{os.getpid()}.tmp")
            shutil.copyfile(p, tmp)
            os.replace(tmp, t)
            outputs_seen[rel] = (st.st_size, st.st_mtime_ns)


def write_state(sup: dict) -> None:
    now = time.time()
    seqs = []
    for (g, q), c in sorted(copied.items()):
        if c["done"] and c["done_at"] and now - c["done_at"] > 600:
            continue  # older finished ones: their index.json says it
        seqs.append({"gen": g, "seq": q, "parts": c["parts"], "out_bytes": c["bytes"], "done": c["done"]})
    seqs = seqs[-200:]
    body = {"bridge_at": now, "in_applied": applied, "pulled": pulled, "seqs": seqs, "state": sup}
    atomic(os.path.join(SESS, "state.json"), json.dumps(body).encode())


# ---- the main loop --------------------------------------------------------------------------------------
def boot() -> subprocess.Popen:
    global KD
    root = os.environ.get("PP_KDIR_ROOT") or tempfile.gettempdir()
    os.makedirs(root, exist_ok=True)
    KD = os.path.join(tempfile.mkdtemp(prefix=f"pp-{SID}-", dir=root), "k")  # always a new folder
    shutil.copytree(BOOT, KD)
    os.makedirs(os.path.join(KD, "work", "outputs"), exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(os.path.join(KD, "state.json"))
    out = open(os.path.join(KD, "supervisor.out"), "ab")  # noqa: SIM115
    return subprocess.Popen([sys.executable, os.path.join(KD, "_pp_kernel.py"), KD], cwd=KD,
                            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)  # fmt: skip


def main() -> None:
    global dirty
    os.makedirs(SESS, exist_ok=True)
    sup_proc = boot()
    write_state(supervisor_state())  # readiness: PaperPath sends nothing before it sees bridge_at
    commit()
    threading.Thread(target=reader, daemon=True).start()
    while True:
        if take_messages():
            dirty = True
        abort_stranded()
        sup = supervisor_state()
        ended = sup.get("alive") is False or sup_proc.poll() is not None
        now = time.monotonic()
        live = [c for c in copied.values() if not c["done"]]
        fast = any(now - c["first"] < FAST_FOR_S for c in live)
        since = now - last_commit
        waiting_bytes, finished = copy_out(force=False)
        due = ended or dirty or (waiting_bytes and (
            (fast and since >= FAST_S) or since >= SLOW_S or (waiting_bytes >= SLOW_BYTES and since >= FAST_S)))  # fmt: skip
        _, also = copy_out(force=bool(due))
        finished = finished or also
        if ended:
            break
        if due or finished or since >= BEAT_S:
            write_state(sup)
            commit()
            dirty = False
        time.sleep(TICK_S)
    # the kernel has ended: the last bytes, outputs/, the final state, one last commit; then the sandbox ends
    for _ in range(3):
        abort_stranded()
        copy_out(force=True)
    pull_outputs()
    sup = supervisor_state()
    if sup.get("alive") is not False:  # the supervisor died without saying so
        sup = {
            **sup,
            "alive": False,
            "ready": False,
            "busy": False,
            "end_reason": "crashed",
            "ended_at": time.time(),
        }
    write_state(sup)
    commit()
    log(f"ended: {sup.get('end_reason')}")


if __name__ == "__main__":
    main()
