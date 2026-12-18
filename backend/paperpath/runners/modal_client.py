"""Modal (docs/phases/M9a.md §9.3): the published rates, the one adapter every Modal call goes through, and
how its errors read.

- `modal` is imported lazily, inside the adapter: the app starts (and runs everything else) without it.
- One client per token (`Client.from_credentials`); every SDK call that takes `client=` gets it, so a run
  never falls back to whatever `~/.modal.toml` says (tests/backend/unit/test_modal_client.py checks both).
- The adapter is synchronous; the backend (services/remote_runs.ModalBackend) calls it in a thread.
- Everything a run leaves lives on the install's Volume (`paperpath-<install id>`), mounted at /pp/vol:
  log, state, report and outputs survive the sandbox ending and a closed laptop.
- FakeModal (runners/fake_modal.py) implements the same methods for tests and scenario runs.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from paperpath.runners import envs, remote

log = logging.getLogger(__name__)

APP = "paperpath"
VOL = "/pp/vol"  # where the install's Volume is mounted in a sandbox
CPU = 2.0  # cores: request = limit, so the estimate is what's billed (Fable 19)
MEMORY_MIB = 8192
MARGIN_S = 120  # the sandbox's own timeout is the run's plus this; the wrapper stops the run first
GRACE_S = 60  # a sandbox ends right after its main process: bill at most this past the command's end

# Modal's published per-second rates (modal.com/pricing), checked on the date below. A test fails once
# `as_of` is more than 120 days old, so the table gets looked at again.
# CPU and memory: the list rates are $0.0000131/core/s and $0.00000222/GiB/s; sandboxes are
# non-preemptible, which Modal bills at 3x the list rate. The estimate uses the 3x figures, so it can only
# err high, never low (an unconfirmed reading of the page; see docs/phases/M9a.md §9.6).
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
        "H100": 0.001192,
    },
    "cpu_core_s": 0.0000131 * NON_PREEMPTIBLE,
    "mem_gib_s": 0.00000222 * NON_PREEMPTIBLE,
}
GPU_NAMES = {"": "CPU only", "T4": "T4", "L4": "L4", "A10": "A10", "L40S": "L40S",
             "A100-40GB": "A100 40 GB", "A100-80GB": "A100 80 GB", "H100": "H100"}  # fmt: skip


def rate_per_s(gpu: str) -> float:
    """GPU (count 1) + the sandbox's 2 cores and 8 GiB, per second."""
    if gpu not in MODAL_RATES["gpu_s"]:
        raise ValueError(f"Modal doesn't offer {gpu!r} here.")
    return float(
        MODAL_RATES["gpu_s"][gpu]
        + CPU * MODAL_RATES["cpu_core_s"]
        + (MEMORY_MIB / 1024) * MODAL_RATES["mem_gib_s"]
    )


def gpu_options() -> list[dict[str, Any]]:
    return [
        {"id": g, "name": GPU_NAMES[g], "rate_hr": round(rate_per_s(g) * 3600, 4)}
        for g in MODAL_RATES["gpu_s"]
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


def signal(cl: Adapter, sandbox_id: str, argv: list[str], wait_s: float = 20.0) -> None:
    """Run a command that may end the sandbox, like Stop's SIGTERM to the wrapper (the main process). Modal
    cuts the exec stream when the sandbox ends under it and the SDK raises that as a connection error: if
    the sandbox then ends within wait_s, the signal was delivered. Found by the live smoke run (M9a-3)."""
    try:
        cl.exec(sandbox_id, argv)
    except ModalError:
        t0 = time.monotonic()
        while time.monotonic() - t0 < wait_s:
            with contextlib.suppress(ModalError):
                if cl.poll(sandbox_id) is not None:
                    return
            time.sleep(0.5)
        raise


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
               timeout: int, gpu: str | None) -> str: ...  # fmt: skip
    def find(self, tags: dict[str, str] | None) -> list[SandboxInfo]: ...
    def poll(self, sandbox_id: str) -> int | None: ...
    def exec(self, sandbox_id: str, argv: list[str]) -> None: ...
    def terminate(self, sandbox_id: str) -> None: ...
    def read(self, install: str, path: str) -> bytes | None: ...
    def listdir(self, install: str, path: str) -> list[tuple[str, int]]: ...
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


class ModalClient:
    """The real adapter: one `modal.Client` from your token, passed to every call."""

    python = "/usr/local/bin/python"  # debian_slim's

    def __init__(self, token_id: str, token_secret: str) -> None:
        with mapped():
            import modal

            self.m = modal
            self.client = modal.Client.from_credentials(token_id, token_secret)
        self._app: Any = None
        self._vols: dict[str, Any] = {}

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
               timeout: int, gpu: str | None) -> str:  # fmt: skip
        with mapped():
            sb = self.m.Sandbox.create(
                *args, app=self.app(), image=image, volumes={VOL: self.volume(install)}, workdir=workdir,
                tags=tags, timeout=timeout, gpu=gpu or None, cpu=(CPU, CPU), memory=(MEMORY_MIB, MEMORY_MIB),
                client=self.client,
            )  # fmt: skip
            return str(sb.object_id)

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

    def terminate(self, sandbox_id: str) -> None:
        with mapped():
            self._sb(sandbox_id).terminate()

    def read(self, install: str, path: str) -> bytes | None:
        with mapped():
            try:
                return b"".join(self.volume(install).read_file(path))
            except Exception as e:
                if "NotFoundError" in {c.__name__ for c in type(e).__mro__} or "FileNotFoundError" in {
                    c.__name__ for c in type(e).__mro__
                }:
                    return None
                raise

    def listdir(self, install: str, path: str) -> list[tuple[str, int]]:
        with mapped():
            try:
                entries = self.volume(install).listdir(path, recursive=True)
            except Exception as e:
                if "NotFoundError" in {c.__name__ for c in type(e).__mro__}:
                    return []
                raise
            return [(e.path, int(e.size)) for e in entries if getattr(e.type, "name", "") == "FILE"]

    def remove(self, install: str, path: str) -> None:
        """Only ever a run's own folder on the Volume (`runs/<run id>`), after its results are pulled."""
        remote.check_run(path.removeprefix("runs/"))
        with contextlib.suppress(Exception):  # best effort: a leftover folder costs cents of storage
            self.volume(install).remove_file(path, recursive=True)
