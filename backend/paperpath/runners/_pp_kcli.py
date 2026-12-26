"""PaperPath kernel files (docs/phases/M9b.md §9b.2, §9b.4). Standard library only: the same file is
imported by the server on this Mac and copied next to the supervisor on remote machines, where it runs
as a CLI over ssh/exec (`python _pp_kcli.py put|get|state|poll|ctl <kernel dir> …`, bytes on stdin/stdout).
`poll` is the one call a follower makes per tick: the state plus every open request's new bytes.
`remove <kernels dir> <session id>` deletes an ended session's folder on a host, after checking the target;
`remove_overlay` (in-process on this Mac) deletes only an ended session's `overlay/` (§9b.13), the same way.

Layout of a kernel directory:
    state.json                 the supervisor's state (alive, gen, ready, busy, heartbeat, …)
    gen-<n>/in/<seq>.json      one request: {"seq", "batch", "cell_id", "code"}, or an install with "pkgs"
                               (a list of requirement lines) in place of code (§9b.13)
    gen-<n>/out/<seq>.jsonl    the request's messages, one JSON line each
    ctl/<n>.json               {"op": "interrupt" | "restart" | "shutdown" | "keepalive" | "withdraw"}
    overlay/                   packages installed into the running kernel (§9b.13)
Every write is atomic (tmp + rename); readers only take bytes up to the last newline.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
import time
from typing import Any

MAX_REQUEST = 256 * 1024
POLL_BYTES = 16 * 1024 * 1024  # one poll's output bytes (the first request's always come whole)
POLL_WANTS = 500
CTL_OPS = ("interrupt", "restart", "shutdown", "keepalive", "withdraw")
SID = re.compile(r"nbs-[0-9a-f]{12}")
REFUSED = 3  # `remove`'s exit code when it won't touch the target


def _int(v: object, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > 10**9:
        raise ValueError(f"bad {name}")
    return v


def atomic_write(path: str, data: bytes) -> None:
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def gen_dir(kdir: str, gen: int) -> str:
    return os.path.join(kdir, f"gen-{_int(gen, 'gen')}")


def encode(req: dict[str, Any]) -> bytes:
    """A request as written, refused over MAX_REQUEST (checked before anything is sent anywhere)."""
    _int(req.get("seq"), "seq")
    if req.get("pkgs") is not None:
        try:
            from paperpath.runners import _pp_pkgs as pkgs
        except ImportError:  # copied next to this file (a host, a sandbox, the supervisor)
            import _pp_pkgs as pkgs  # type: ignore[no-redef]
        lines = req["pkgs"]
        if not isinstance(lines, list) or not 0 < len(lines) <= pkgs.MAX_ITEMS:
            raise ValueError("bad pkgs")
        if not all(isinstance(x, str) and pkgs.is_req(x) for x in lines):
            raise ValueError("bad pkgs")
    data = json.dumps(req, ensure_ascii=True).encode()
    if len(data) > MAX_REQUEST:
        raise ValueError("A cell is limited to 256 KB of code.")
    return data


def put(kdir: str, gen: int, req: dict[str, Any]) -> None:
    """Write one execute request (seq from the request)."""
    data = encode(req)
    atomic_write(os.path.join(gen_dir(kdir, gen), "in", f"{_int(req['seq'], 'seq')}.json"), data)


def get(kdir: str, gen: int, seq: int, offset: int = 0) -> bytes:
    """A request's output bytes from `offset`, up to the last complete line."""
    p = os.path.join(gen_dir(kdir, gen), "out", f"{_int(seq, 'seq')}.jsonl")
    try:
        with open(p, "rb") as f:
            f.seek(_int(offset, "offset"))
            data = f.read()
    except FileNotFoundError:
        return b""
    end = data.rfind(b"\n")
    return data[: end + 1] if end >= 0 else b""


def state(kdir: str) -> dict[str, Any] | None:
    try:
        with open(os.path.join(kdir, "state.json"), "rb") as f:
            v = json.loads(f.read())
            return v if isinstance(v, dict) else None
    except (FileNotFoundError, ValueError):
        return None


def poll(kdir: str, wants: list[Any]) -> dict[str, Any]:
    """The state, and each wanted request's bytes from its offset ([gen, seq, offset] → [gen, seq, offset,
    bytes]), up to POLL_BYTES in all: what doesn't fit comes on the next poll."""
    if not isinstance(wants, list) or len(wants) > POLL_WANTS:
        raise ValueError("bad poll")
    out: list[list[Any]] = []
    room = POLL_BYTES
    for w in wants:
        if not isinstance(w, list) or len(w) != 3:
            raise ValueError("bad poll")
        gen, seq, off = (_int(x, "number") for x in w)
        data = get(kdir, gen, seq, off)
        if not data:
            continue
        if out and len(data) > room:
            break
        out.append([gen, seq, off, data])
        room -= len(data)
    return {"state": state(kdir), "out": out}


def ctl(kdir: str, op: str) -> None:
    if op not in CTL_OPS:
        raise ValueError("bad control")
    d = os.path.join(kdir, "ctl")
    os.makedirs(d, exist_ok=True)
    atomic_write(os.path.join(d, f"{time.time_ns()}.json"), json.dumps({"op": op}).encode())


def remove(kernels: str, sid: str) -> str:
    """Delete `<kernels>/<sid>` ("removed", or "gone" when it isn't there). Refuses (ValueError) unless the
    id is a session id, `kernels` is a real folder named `kernels`, and the target resolves to exactly
    `<kernels>/<sid>`: a real folder there, not a link out of it. shutil.rmtree never follows links inside."""
    if not SID.fullmatch(sid):
        raise ValueError(f"not a session id: {sid!r}")
    if not kernels or os.path.basename(os.path.normpath(kernels)) != "kernels":
        raise ValueError(f"not a kernels folder: {kernels!r}")
    root = os.path.realpath(kernels)
    if os.path.basename(root) != "kernels" or not os.path.isdir(root) or os.path.dirname(root) == root:
        raise ValueError(f"not a kernels folder: {root!r}")
    target = os.path.join(root, sid)
    if not os.path.lexists(target):
        return "gone"
    if os.path.islink(target) or not os.path.isdir(target):
        raise ValueError(f"not a session folder: {target!r}")
    if os.path.realpath(target) != target or os.path.dirname(os.path.realpath(target)) != root:
        raise ValueError(f"resolves outside {root!r}: {target!r}")
    shutil.rmtree(target)
    return "removed"


def remove_overlay(kernels: str, sid: str) -> str:
    """Delete `<kernels>/<sid>/overlay` ("removed", or "gone"), with `remove`'s checks: a session id, a real
    `kernels` folder, a real session folder in it, and the overlay a real folder resolving to exactly that
    path (never a link out). shutil.rmtree on the literal path, no shell."""
    if not SID.fullmatch(sid):
        raise ValueError(f"not a session id: {sid!r}")
    if not kernels or os.path.basename(os.path.normpath(kernels)) != "kernels":
        raise ValueError(f"not a kernels folder: {kernels!r}")
    root = os.path.realpath(kernels)
    if os.path.basename(root) != "kernels" or not os.path.isdir(root) or os.path.dirname(root) == root:
        raise ValueError(f"not a kernels folder: {root!r}")
    folder = os.path.join(root, sid)
    if not os.path.lexists(folder):
        return "gone"
    if os.path.islink(folder) or not os.path.isdir(folder) or os.path.realpath(folder) != folder:
        raise ValueError(f"not a session folder: {folder!r}")
    target = os.path.join(folder, "overlay")
    if not os.path.lexists(target):
        return "gone"
    if os.path.islink(target) or not os.path.isdir(target) or os.path.realpath(target) != target:
        raise ValueError(f"not an overlay folder: {target!r}")
    shutil.rmtree(target)
    return "removed"


def main(argv: list[str]) -> int:
    cmd, kdir = argv[0], argv[1]
    if cmd == "remove":
        try:
            sys.stdout.write(remove(kdir, argv[2]))
        except ValueError as e:
            sys.stderr.write(f"refused: {e}\n")
            return REFUSED
        return 0
    if cmd == "put":  # a JSON list of requests on stdin
        for req in json.loads(sys.stdin.buffer.read()):
            put(kdir, int(argv[2]), req)
    elif cmd == "get":
        sys.stdout.buffer.write(get(kdir, int(argv[2]), int(argv[3]), int(argv[4]) if len(argv) > 4 else 0))
    elif cmd == "state":
        sys.stdout.write(json.dumps(state(kdir)))
    elif cmd == "poll":  # [[gen, seq, offset], …] on stdin; the bytes come back base64
        r = poll(kdir, json.loads(sys.stdin.buffer.read() or b"[]"))
        r["out"] = [[g, q, o, base64.b64encode(d).decode()] for g, q, o, d in r["out"]]
        sys.stdout.write(json.dumps(r))
    elif cmd == "ctl":
        ctl(kdir, argv[2])
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
