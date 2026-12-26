"""A local stand-in for Modal (docs/phases/M9a.md §9.3, Fable 23), implementing modal_client.Adapter for
tests and scenario runs (dev mode with PAPERPATH_MODAL_FAKE=<folder>).

It keeps the behaviours that matter:
- a sandbox's main process is a session leader (so the wrapper's `os.setsid()` fails, as it can on Modal);
- the Volume is a folder that outlives every sandbox; nothing else of a sandbox is kept;
- the sandbox's hard timeout kills its whole process group with SIGKILL, so no state.json is written;
- creating a sandbox blocks for a moment;
- `find` lists only running sandboxes, by tags; another install's sandboxes are there too.
- a notebook session's sandbox (`session=True`) mounts the sessions Volume at /pp/sess as its own copy, made
  at create: what it writes reaches the Volume (what PaperPath reads) only on `sync <mount>` (a `sync` on
  its PATH copies changed files, each tmp + rename), and `drop_commits(n)` makes the next n commits vanish;
  an upload after create isn't seen inside (spike F2). Its main process's stdin is a pipe: a write under an
  index the sandbox has seen is dropped silently, a gap is fine (spike F5), and a writer this adapter didn't
  create starts at the kept index + 1 000, as the real one does.

The token must be TOKEN_ID / TOKEN_SECRET. CALLS records every call (tests assert on it). Sandboxes live
in a module-level registry, so they survive the app restarting inside one test process.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from paperpath.runners import _pp_pkgs as pkgs
from paperpath.runners.modal_client import SESS, VOL, ModalError, SandboxInfo, message, removable

TOKEN_ID = "ak-fake-test"
TOKEN_SECRET = "as-fake-test"
BAD_PACKAGE = "no-such-package-pp"  # an image with this fails to build, like a typo would on Modal
CALLS: list[dict[str, Any]] = []
EXEC_HANGS = False  # like the live M9a-4 smoke run: exec never reaches the sandbox and blocks until it ends
STDIN_FAILS = 0  # the next n stdin writes fail (the write doesn't reach the sandbox)

SYNC = """#!{python}
# the fake `sync <mount>`: a session sandbox's changed files onto the Volume PaperPath reads (a commit)
import os, shutil, sys
live, committed, drop = os.environ["PP_FAKE_LIVE"], os.environ["PP_FAKE_COMMITTED"], os.environ["PP_FAKE_DROP"]
try:
    n = int(open(drop).read() or 0)
except (OSError, ValueError):
    n = 0
if n > 0:
    open(drop, "w").write(str(n - 1))
    sys.exit(0)
for dp, dns, fns in os.walk(live):
    for f in fns:
        if f.startswith(".") and f.endswith(".tmp"):
            continue
        src = os.path.join(dp, f)
        dst = os.path.join(committed, os.path.relpath(src, live))
        try:
            st = os.stat(src)
            if os.path.exists(dst) and os.stat(dst).st_size == st.st_size and os.stat(dst).st_mtime_ns == st.st_mtime_ns:
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + ".commit.tmp"
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
        except FileNotFoundError:
            continue
"""


class AuthError(Exception):
    """Stands in for modal.exception.AuthError (message() matches by class name)."""


class NotFoundError(Exception):
    pass


class RemoteError(Exception):
    """Stands in for a failed image build."""


class _Sb:
    def __init__(self, sid: str, tags: dict[str, str], proc: subprocess.Popen[bytes], timeout: int) -> None:
        self.id, self.tags, self.proc = sid, tags, proc
        self.rc: int | None = None
        self.timed_out = False
        self.last_index = 0  # the highest stdin index the sandbox has taken
        threading.Thread(target=self._watch, args=(timeout,), daemon=True).start()

    def _watch(self, timeout: int) -> None:
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.timed_out = True
            self.kill()
            self.proc.wait()
        self.rc = self.proc.returncode

    def kill(self) -> None:
        with contextlib.suppress(OSError):
            os.killpg(self.proc.pid, signal.SIGKILL)


SANDBOXES: dict[str, _Sb] = {}


class FakeModal:
    python = sys.executable  # the "image": this venv (has pytest and numpy)

    def __init__(self, root: Path, token_id: str, token_secret: str) -> None:
        if (token_id, token_secret) != (TOKEN_ID, TOKEN_SECRET):
            raise ModalError(message(AuthError()))
        self.root = root
        self._w: dict[str, int] = {}  # sandbox id → this client's next stdin index

    def _vol(self, install: str) -> Path:
        return self.root / "volumes" / f"paperpath-{install}"

    def _map(self, s: str, install: str, live: Path | None = None) -> str:
        if live is not None and s.startswith(SESS):
            return str(live) + s[len(SESS) :]
        return str(self._vol(install)) + s[len(VOL) :] if s.startswith(VOL) else s

    def drop_commits(self, n: int) -> None:
        """The next n `sync`s in any session sandbox commit nothing (a lost commit)."""
        (self.root / "drop-commits").write_text(str(n))

    def hello(self) -> str | None:
        CALLS.append({"op": "hello"})
        return "fake-workspace"

    def build_image(self, packages: list[str]) -> Any:
        CALLS.append({"op": "build_image", "packages": list(packages)})
        if BAD_PACKAGE in packages:
            raise ModalError(message(RemoteError()))
        return {"packages": list(packages)}

    def upload(self, install: str, local_dir: Path, dest: str, exclude: tuple[str, ...] = ()) -> None:
        CALLS.append({"op": "upload", "dest": dest})
        for p in sorted(local_dir.rglob("*")):
            rel = p.relative_to(local_dir).as_posix()
            if p.is_file() and not p.is_symlink() and rel not in exclude:
                t = self._vol(install) / dest / rel
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_bytes(p.read_bytes())

    def create(self, *, install: str, image: Any, args: list[str], workdir: str, tags: dict[str, str],
               timeout: int, gpu: str | None, cpu: tuple[float, float], memory: tuple[int, int],
               session: bool = False) -> str:  # fmt: skip
        CALLS.append({"op": "create", "args": args, "workdir": workdir, "tags": dict(tags), "timeout": timeout,
                      "gpu": gpu, "image": image, "cpu": cpu, "memory": memory, "session": session})  # fmt: skip
        # Modal's rules: a reservation within its limit, at least 0.125 core and 128 MiB (Fable 13)
        if not (0.125 <= cpu[0] <= cpu[1] and 128 <= memory[0] <= memory[1]):
            raise ModalError(message(type("InvalidError", (Exception,), {})("bad cpu/memory")))
        time.sleep(0.3)  # Modal takes a moment to schedule a sandbox
        sid = "sb-" + uuid.uuid4().hex[:12]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        # uv settings from this process (a test points uv at a wheel folder, offline; Modal's own sandboxes
        # have none): what a session kernel's live installs use (docs/phases/M9b.md §9b.13)
        env.update(pkgs.uv_env_from(dict(os.environ)))
        live = None
        if session:  # the sessions Volume as this sandbox sees it: a copy made now, committed by `sync`
            committed = self._vol(f"{install}-sessions")
            committed.mkdir(parents=True, exist_ok=True)
            live = self.root / f"{sid}.sess"
            shutil.copytree(committed, live)
            bin_ = self.root / "bin"
            bin_.mkdir(exist_ok=True)
            (bin_ / "sync").write_text(SYNC.replace("{python}", sys.executable))
            (bin_ / "sync").chmod(0o755)
            env.update(PATH=f"{bin_}:{env['PATH']}", PP_FAKE_LIVE=str(live), PP_FAKE_COMMITTED=str(committed),
                       PP_FAKE_DROP=str(self.root / "drop-commits"), PP_KDIR_ROOT=str(self.root / f"{sid}.local"))  # fmt: skip
        cwd = self._map(workdir, install, live)
        Path(cwd).mkdir(parents=True, exist_ok=True)
        env["HOME"] = cwd
        out = open(self.root / f"{sid}.out", "wb")  # noqa: SIM115 - the sandbox's own stdout
        proc = subprocess.Popen(
            [self._map(a, install, live) for a in args], cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE if session else subprocess.DEVNULL, start_new_session=True,  # leads its session
            env=env,
        )  # fmt: skip
        SANDBOXES[sid] = _Sb(sid, dict(tags), proc, timeout)
        if session:
            self._w[sid] = 1
        return sid

    def find(self, tags: dict[str, str] | None) -> list[SandboxInfo]:
        CALLS.append({"op": "find", "tags": tags})
        return [
            SandboxInfo(s.id, dict(s.tags), None)
            for s in SANDBOXES.values()
            if s.proc.poll() is None and all(s.tags.get(k) == v for k, v in (tags or {}).items())
        ]

    def _get(self, sid: str) -> _Sb:
        s = SANDBOXES.get(sid)
        if s is None:
            raise ModalError(message(NotFoundError()))
        return s

    def poll(self, sandbox_id: str) -> int | None:
        s = self._get(sandbox_id)
        rc = s.proc.poll()
        return None if rc is None else rc

    def exec(self, sandbox_id: str, argv: list[str]) -> None:
        CALLS.append({"op": "exec", "argv": argv})
        s = self._get(sandbox_id)
        if s.proc.poll() is not None:
            raise ModalError(message(NotFoundError()))
        if EXEC_HANGS:  # the command never runs; the stream breaks when the sandbox ends
            while s.proc.poll() is None:
                time.sleep(0.1)
            raise ModalError(message(ConnectionError("stream terminated")))
        install = s.tags.get("paperpath", "")
        subprocess.run([a.replace(VOL, str(self._vol(install))) for a in argv], timeout=30, check=False)
        # like Modal: a command that ends the main process ends the sandbox, and the exec stream attached to
        # it is cut, which the SDK raises as a connection error (found by the live smoke run, M9a-3)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.0:
            if s.proc.poll() is not None:
                raise ModalError(message(ConnectionError("stream terminated")))
            time.sleep(0.05)

    def stdin_write(self, sandbox_id: str, data: bytes, index: int | None) -> int:
        global STDIN_FAILS
        CALLS.append({"op": "stdin_write", "id": sandbox_id, "bytes": len(data)})
        s = self._get(sandbox_id)
        at = self._w.get(sandbox_id)
        if at is None:  # a writer this adapter didn't create: from the kept index + 1 000
            at = int(index or 0) + 1000
        if STDIN_FAILS > 0:
            STDIN_FAILS -= 1
            self._w[sandbox_id] = at
            raise ModalError(message(ConnectionError("stdin write failed")))
        if s.proc.poll() is not None or s.proc.stdin is None:
            raise ModalError(message(NotFoundError()))
        if at > s.last_index:  # a repeated index is dropped without a word (spike F5)
            s.last_index = at
            try:
                s.proc.stdin.write(data)
                s.proc.stdin.flush()
            except (BrokenPipeError, ValueError):
                raise ModalError(message(NotFoundError())) from None
        self._w[sandbox_id] = at + 1
        return at + 1

    def terminate(self, sandbox_id: str) -> None:
        CALLS.append({"op": "terminate", "id": sandbox_id})
        s = SANDBOXES.get(sandbox_id)
        if s is not None:
            s.kill()

    def read(self, install: str, path: str, max_bytes: int | None = None) -> bytes | None:
        p = self._vol(install) / path
        if not p.is_file() or (max_bytes is not None and p.stat().st_size > max_bytes):
            return None
        return p.read_bytes()

    def top(self, install: str, path: str) -> list[str]:
        d = self._vol(install) / path
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def listdir(self, install: str, path: str) -> list[tuple[str, int]]:
        base = self._vol(install)
        d = base / path
        if not d.is_dir():
            return []
        return [
            (p.relative_to(base).as_posix(), p.stat().st_size) for p in sorted(d.rglob("*")) if p.is_file()
        ]

    def remove(self, install: str, path: str) -> None:
        """Moves the run's or session's folder aside (the fake never deletes recursively)."""
        removable(path)
        CALLS.append({"op": "remove", "install": install, "path": path})
        p = self._vol(install) / path
        if p.is_dir():
            p.rename(p.with_name(p.name + ".removed"))
