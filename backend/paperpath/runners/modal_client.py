"""Modal (docs/phases/M9a.md §9.3): the published rates, the one adapter every Modal call goes through, and
how its errors read.

- `modal` is imported lazily, inside the adapter: the app starts (and runs everything else) without it.
- One client per token (`Client.from_credentials`); every SDK call that takes `client=` gets it, so a run
  never falls back to whatever `~/.modal.toml` says (tests/backend/unit/test_modal_client.py checks both).
- The adapter is synchronous; the backend (services/remote_runs.ModalBackend) calls it in a thread.
- Everything a run leaves lives on the install's Volume (`paperpath-<install id>`), mounted at /pp/vol:
  log, state, report and outputs survive the sandbox ending and a closed laptop.
- A notebook session's sandbox mounts the install's sessions Volume (`paperpath-<install id>-sessions`) at
  /pp/sess instead (a Volume can't be mounted twice, spike F8; its own Volume means the bridge's `sync`
  commits only session files). Its requests go over the main process's stdin (docs/phases/M9b.md §9b.4a).
- Every sandbox is a V1 sandbox (`sandbox_v2` off, set once here): its main process's stdin goes through
  api.modal.com, not the sandbox's own host, which some resolvers refuse (§9b.4a).
- FakeModal (runners/fake_modal.py) implements the same methods for tests and scenario runs.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from paperpath.runners import envs, remote

log = logging.getLogger(__name__)

APP = "paperpath"
VOL = "/pp/vol"  # where the install's Volume is mounted in a sandbox
SESS = "/pp/sess"  # where the install's sessions Volume is mounted in a notebook session's sandbox
_REMOVABLE = re.compile(r"^(runs/(run|val)-[0-9a-f]{12}|nbs-[0-9a-f]{12})$")
MARGIN_S = 120  # the sandbox's own timeout is the run's plus this; the wrapper stops the run first
GRACE_S = 60  # a sandbox ends right after its main process: bill at most this past the command's end

# Modal's published per-second rates (modal.com/pricing), checked on the date below. A test fails once
# `as_of` is more than 120 days old, so the table gets looked at again.
# CPU and memory: the list rates are $0.0000131/core/s and $0.00000222/GiB/s; sandboxes are priced "at the
# rate of non-preemptible Functions", a 3x multiplier (confirmed on the page 2026-12-18). Modal's docs say
# GPU sandboxes can be preempted, so their CPU and memory may cost less: 3x errs high, never low.
# GPU ids are the `gpu=` strings Modal's GPU guide documents (tests/backend/unit/test_modal_client.py).
NON_PREEMPTIBLE = 3.0
MODAL_RATES: dict[str, Any] = {
    "as_of": "2026-12-18",
    "gpu_s": {
        "": 0.0,  # CPU only
        "T4": 0.000150,
        "L4": 0.000206,
        "A10": 0.000275,
        "L40S": 0.000553,
        "A100-40GB": 0.000608,
        "A100-80GB": 0.000747,
        "RTX-PRO-6000": 0.000942,
        "H100": 0.001192,
        "H200": 0.001386,
        "B200": 0.002081,
        "B300": 0.002497,
    },
    "cpu_core_s": 0.0000131 * NON_PREEMPTIBLE,
    "mem_gib_s": 0.00000222 * NON_PREEMPTIBLE,
}
GPU_NAMES = {"": "CPU only", "T4": "T4", "L4": "L4", "A10": "A10", "L40S": "L40S", "A100-40GB": "A100 40 GB",
             "A100-80GB": "A100 80 GB", "RTX-PRO-6000": "RTX PRO 6000", "H100": "H100", "H200": "H200",
             "B200": "B200", "B300": "B300"}  # fmt: skip
GPU_MEMORY_GB = {"": 0, "T4": 16, "L4": 24, "A10": 24, "L40S": 48, "A100-40GB": 40, "A100-80GB": 80,
                 "RTX-PRO-6000": 96, "H100": 80, "H200": 141, "B200": 180, "B300": 288}  # fmt: skip


def gpu_options() -> list[dict[str, Any]]:
    """Each GPU with its own hourly rate (the GPU alone: CPU and memory are priced by the machine)."""
    return [
        {"id": g, "name": GPU_NAMES[g], "memory_gb": GPU_MEMORY_GB[g], "rate_hr": round(p * 3600, 4)}
        for g, p in MODAL_RATES["gpu_s"].items()
    ]


class ModalError(remote.RemoteError):
    """A Modal call failed; the message is a sentence for the learner, never the SDK's raw text."""


def message(e: BaseException) -> str:
    """Modal SDK exceptions → sentences (like RunPod's). Matched by class name, so this works without
    importing modal and for the fake's stand-ins."""
    names = {c.__name__ for c in type(e).__mro__}
    if "AuthError" in names or "PermissionDeniedError" in names:
        return "Modal didn't accept the token. Check the token ID and secret in Preferences → Compute."
    if "ResourceExhaustedError" in names:
        return "Modal is out of that GPU right now, or your workspace hit one of its limits. Try another GPU or later."
    if "NotFoundError" in names:
        return "Modal couldn't find that sandbox or file (it may have ended already)."
    if "SandboxTimeoutError" in names or "TimeoutError" in names:
        return "Modal took too long to answer."
    if "ConnectionError" in names and "w.modal.host" in str(e):  # exec only: the sandbox's own host (§9b.4a)
        return (
            "Couldn't reach the sandbox's own address on Modal (task-….w.modal.host): your network's DNS "
            "doesn't resolve it. Stop ends the sandbox through Modal's API instead."
        )
    if "ConnectionError" in names or "OSError" in names or "GRPCError" in names:
        return "Couldn't reach Modal. Check your internet connection."
    if "InvalidError" in names:
        return "Modal refused the request: a setting (GPU, time limit or package list) isn't valid there."
    if "RemoteError" in names or "ExecutionError" in names:
        return (
            "Building the image on Modal failed: a package in the list may not exist or not install on Linux."
        )
    return "Modal returned an error."


@contextlib.contextmanager
def mapped() -> Iterator[None]:
    try:
        yield
    except ModalError:
        raise
    except Exception as e:  # SDK errors only reach the learner as sentences (Fable 38)
        log.info("Modal SDK error: %s", type(e).__name__)  # the class, never the text, for diagnosis
        raise ModalError(message(e)) from None


def stop_argv(rid: str) -> list[str]:
    """SIGTERM to a run's wrapper (its pid file is on the Volume): the wrapper stops the command, writes
    state.json and exits, which ends the sandbox."""
    return ["sh", "-c", f"kill -TERM $(cat {VOL}/runs/{remote.check_run(rid)}/wrapper.pid)"]


EXEC_WAIT_S = 15.0  # the longest Stop waits on its exec before relying on the terminate fallback


def signal(
    cl: Adapter, sandbox_id: str, argv: list[str], wait_s: float = 20.0, exec_wait_s: float | None = None
) -> bool:
    """Run a command that may end the sandbox, like Stop's SIGTERM to the wrapper (the main process).
    Returns whether it was delivered as far as we can tell; never blocks for longer than exec_wait_s + wait_s.

    Found by the live smoke runs (M9a-3, M9a-4): Modal cuts the exec stream when the sandbox ends under it,
    and the SDK raises that as a connection error (so: if the sandbox then ends within wait_s, the signal
    was delivered); and exec, which goes straight to the sandbox's worker, can hang for the whole run
    without the command ever running. So the exec runs in a thread and is given up on after exec_wait_s:
    the caller then ends the sandbox through Modal's API (Sandbox.terminate), which doesn't need it."""
    out: dict[str, BaseException | None] = {}

    def go() -> None:
        try:
            cl.exec(sandbox_id, argv)
            out["err"] = None
        except BaseException as e:  # handed to the caller's thread
            out["err"] = e

    th = threading.Thread(target=go, name="modal-signal", daemon=True)
    th.start()
    limit = EXEC_WAIT_S if exec_wait_s is None else exec_wait_s
    th.join(limit)
    if th.is_alive():
        log.warning(
            "Modal exec didn't return within %.0f s; ending the sandbox through the API instead", limit
        )
        return False
    err = out.get("err")
    if err is None:
        return True
    if not isinstance(err, ModalError):
        raise err
    t0 = time.monotonic()
    while time.monotonic() - t0 < wait_s:
        with contextlib.suppress(ModalError):
            if cl.poll(sandbox_id) is not None:
                return True
        time.sleep(0.5)
    raise err


def removable(path: str) -> str:
    """Only ever a run's folder on the install's Volume (`runs/<run id>`) or a session's folder on the
    sessions Volume (`nbs-…`) is removed."""
    if not _REMOVABLE.fullmatch(path):
        raise ValueError("not a run's or a session's folder")
    return path


@dataclass
class SandboxInfo:
    id: str
    tags: dict[str, str]
    returncode: int | None  # None while it runs


class Adapter(Protocol):
    """What PaperPath asks of Modal. The real one below and runners/fake_modal.FakeModal implement it."""

    python: str

    def hello(self) -> str | None: ...
    def build_image(self, packages: list[str]) -> Any: ...
    def upload(self, install: str, local_dir: Path, dest: str, exclude: tuple[str, ...] = ()) -> None: ...
    def create(self, *, install: str, image: Any, args: list[str], workdir: str, tags: dict[str, str],
               timeout: int, gpu: str | None, cpu: tuple[float, float], memory: tuple[int, int],
               session: bool = False) -> str: ...  # fmt: skip
    def find(self, tags: dict[str, str] | None) -> list[SandboxInfo]: ...
    def poll(self, sandbox_id: str) -> int | None: ...
    def exec(self, sandbox_id: str, argv: list[str]) -> None: ...
    def stdin_write(self, sandbox_id: str, data: bytes, index: int | None) -> int: ...
    def terminate(self, sandbox_id: str) -> None: ...
    def read(self, install: str, path: str, max_bytes: int | None = None) -> bytes | None: ...
    def listdir(self, install: str, path: str) -> list[tuple[str, int]]: ...
    def top(self, install: str, path: str) -> list[str]: ...
    def remove(self, install: str, path: str) -> None: ...


# the SDK methods and keywords ModalClient uses; tests/backend/unit/test_modal_client.py checks each
# against the installed modal with inspect.signature (Fable 23)
USES: dict[str, tuple[str, ...]] = {
    "Client.from_credentials": ("token_id", "token_secret"),
    "Client.hello": (),
    "Workspace.from_context": ("client",),
    "App.lookup": ("create_if_missing", "client"),
    "Image.debian_slim": ("python_version",),
    "Image.uv_pip_install": (),
    "Image.build": ("app",),
    "Volume.from_name": ("create_if_missing", "client"),
    "Volume.batch_upload": ("force",),
    "Volume.read_file": ("path",),
    "Volume.listdir": ("path", "recursive"),
    "Volume.remove_file": ("path", "recursive"),
    "Sandbox.create": (
        "app",
        "image",
        "volumes",
        "workdir",
        "tags",
        "timeout",
        "gpu",
        "cpu",
        "memory",
        "client",
    ),
    "Sandbox.list": ("app_id", "tags", "client"),
    "Sandbox.from_id": ("sandbox_id", "client"),
    "Sandbox.poll": (),
    "Sandbox.exec": ("timeout",),
    "Sandbox.terminate": (),
    "Sandbox.get_tags": (),
}


# where Image.uv_pip_install puts uv in an image (modal `_image.py`, UV_ROOT): a session kernel installs
# packages into itself with it (docs/phases/M9b.md §9b.13)
IMAGE_UV = "/.uv/uv"


class ModalClient:
    """The real adapter: one `modal.Client` from your token, passed to every call."""

    python = "/usr/local/bin/python"  # debian_slim's

    def __init__(self, token_id: str, token_secret: str) -> None:
        # V1 sandboxes, set once and never toggled (Fable R3-7): modal reads it at every create and list
        os.environ["MODAL_SANDBOX_V2"] = "0"
        with mapped():
            import modal

            self.m = modal
            self.client = modal.Client.from_credentials(token_id, token_secret)
        self._app: Any = None
        self._vols: dict[str, Any] = {}
        self._stdin: dict[
            str, Any
        ] = {}  # sandbox id → its one stdin writer (R3-1: a new handle restarts at 1)
        self._stdin_lock = threading.Lock()

    def hello(self) -> str | None:
        with mapped():
            self.client.hello()
        try:  # the workspace's name, for "Token works · workspace <name>"
            ws = self.m.Workspace.from_context(client=self.client)
            ws.hydrate()
            return str(ws.name) if ws.name else None
        except Exception:
            return None

    def app(self) -> Any:
        if self._app is None:
            with mapped():
                self._app = self.m.App.lookup(APP, create_if_missing=True, client=self.client)
        return self._app

    def volume(self, install: str) -> Any:
        if install not in self._vols:
            with mapped():
                self._vols[install] = self.m.Volume.from_name(
                    f"paperpath-{install}", create_if_missing=True, client=self.client
                )
        return self._vols[install]

    def build_image(self, packages: list[str]) -> Any:
        """debian_slim + the run's packages, built now (a visible step, before any sandbox exists).
        Modal caches it: the same list builds once."""
        with mapped():
            img = self.m.Image.debian_slim(python_version=envs.PYTHON_VERSION)
            if packages:
                img = img.uv_pip_install(*packages)
            return img.build(app=self.app())

    def upload(self, install: str, local_dir: Path, dest: str, exclude: tuple[str, ...] = ()) -> None:
        with mapped(), self.volume(install).batch_upload(force=True) as b:
            for p in sorted(local_dir.rglob("*")):
                rel = p.relative_to(local_dir).as_posix()
                if p.is_file() and not p.is_symlink() and rel not in exclude:
                    b.put_file(str(p), f"/{dest}/{rel}")

    def create(self, *, install: str, image: Any, args: list[str], workdir: str, tags: dict[str, str],
               timeout: int, gpu: str | None, cpu: tuple[float, float], memory: tuple[int, int],
               session: bool = False) -> str:  # fmt: skip
        """cpu: (cores reserved, cores at most); memory: (MiB reserved, MiB at most). Modal bills the greater of
        the reservation and use (docs/phases/M9a.md §9.10.3). `session`: a notebook session's sandbox, with the
        sessions Volume at /pp/sess (and not the install's Volume); its stdin writer is kept."""
        vols: dict[str | os.PathLike[Any], Any] = (
            {SESS: self.volume(f"{install}-sessions")} if session else {VOL: self.volume(install)}
        )
        with mapped():
            sb = self.m.Sandbox.create(
                *args, app=self.app(), image=image, volumes=vols, workdir=workdir,
                tags=tags, timeout=timeout, gpu=gpu or None, cpu=cpu, memory=memory,
                client=self.client,
            )  # fmt: skip
            sid = str(sb.object_id)
        if session:
            with self._stdin_lock:
                self._stdin[sid] = sb.stdin
        return sid

    def find(self, tags: dict[str, str] | None) -> list[SandboxInfo]:
        with mapped():
            out = []
            for sb in self.m.Sandbox.list(app_id=self.app().app_id, tags=tags, client=self.client):
                out.append(SandboxInfo(str(sb.object_id), dict(sb.get_tags() or {}), sb.poll()))
            return out

    def _sb(self, sandbox_id: str) -> Any:
        return self.m.Sandbox.from_id(sandbox_id=sandbox_id, client=self.client)

    def poll(self, sandbox_id: str) -> int | None:
        with mapped():
            rc = self._sb(sandbox_id).poll()
            return None if rc is None else int(rc)

    def exec(self, sandbox_id: str, argv: list[str]) -> None:
        with mapped():
            self._sb(sandbox_id).exec(*argv, timeout=30).wait()

    def stdin_write(self, sandbox_id: str, data: bytes, index: int | None) -> int:
        """Send bytes to the sandbox's main process (≤ 2 MB a call). Returns the writer's next index, which the
        caller keeps. Modal drops a write whose index it has seen (spike F5), and a gap is fine: a writer this
        process didn't create (PaperPath restarted) starts at the kept index + 1 000. A failed write keeps its
        index, so the same bytes can go again under it."""
        with self._stdin_lock:
            w = self._stdin.get(sandbox_id)
            if w is None:
                with mapped():
                    w = self._sb(sandbox_id).stdin
                    _writer(w)._index = int(index or 0) + 1000
                self._stdin[sandbox_id] = w
            impl = _writer(w)
            at = int(impl._index)
            try:
                with mapped():
                    w.write(data)
                    w.drain()
            except ModalError:
                impl._index = at
                raise
            return int(impl._index)

    def terminate(self, sandbox_id: str) -> None:
        with mapped():
            self._sb(sandbox_id).terminate()
        with self._stdin_lock:
            self._stdin.pop(sandbox_id, None)

    def read(self, install: str, path: str, max_bytes: int | None = None) -> bytes | None:
        """A file on the Volume, or None when it isn't there (or, with `max_bytes`, is larger: reading stops
        there, Fable R3-6)."""
        with mapped():
            try:
                if max_bytes is None:
                    return b"".join(self.volume(install).read_file(path))
                out = bytearray()
                for chunk in self.volume(install).read_file(path):
                    out += chunk
                    if len(out) > max_bytes:
                        return None
                return bytes(out)
            except Exception as e:
                if "NotFoundError" in {c.__name__ for c in type(e).__mro__} or "FileNotFoundError" in {
                    c.__name__ for c in type(e).__mro__
                }:
                    return None
                raise

    def listdir(self, install: str, path: str) -> list[tuple[str, int]]:
        """Every file under `path`, walked folder by folder: a recursive listing of a large folder (100 000
        files) fails on Modal every time with "Connection lost" (the user's follow-up spike, F4)."""
        vol = self.volume(install)
        out: list[tuple[str, int]] = []
        todo = [path]
        with mapped():
            while todo:
                d = todo.pop()
                try:
                    entries = vol.listdir(d)
                except Exception as e:
                    if "NotFoundError" in {c.__name__ for c in type(e).__mro__}:
                        continue
                    raise
                for ent in entries:
                    kind = getattr(ent.type, "name", "")
                    if kind == "FILE":
                        out.append((ent.path, int(ent.size)))
                    elif kind == "DIRECTORY":
                        todo.append(ent.path)
        return sorted(out)

    def top(self, install: str, path: str) -> list[str]:
        """The names directly in a folder (one non-recursive listing; for the sweep of session folders)."""
        with mapped():
            try:
                entries = self.volume(install).listdir(path)
            except Exception as e:
                if "NotFoundError" in {c.__name__ for c in type(e).__mro__}:
                    return []
                raise
        return sorted(str(ent.path).rstrip("/").rsplit("/", 1)[-1] for ent in entries)

    def remove(self, install: str, path: str) -> None:
        """Only ever a run's folder (`runs/<run id>`) or a session's (`nbs-…`, on the sessions Volume), after
        what it holds is home."""
        removable(path)
        with contextlib.suppress(Exception):  # best effort: a leftover folder costs cents of storage
            self.volume(install).remove_file(path, recursive=True)


def _writer(w: Any) -> Any:
    """The SDK's stdin writer behind its synchronous wrapper (`_StreamWriterThroughServer` on V1), whose
    `_index` is the next write's index; tests/backend/unit/test_modal_client.py checks it's still there."""
    from modal._utils.async_utils import synchronizer

    return synchronizer._translate_in(w)._impl  # type: ignore[no-untyped-call]
