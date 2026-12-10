"""Subprocesses for exercise code (PLAN §8.3, docs/phases/M5.md §1.4).

Not a security sandbox: a per-run directory, a scrubbed environment (no API keys, tokens or PAPERPATH_*
settings), a wall-clock timeout, and a process group so Stop and timeouts kill everything it started.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

# the only variables a run inherits; everything else (keys, tokens, our own settings) stays out
_KEEP = ("HOME", "LANG", "LC_ALL", "TMPDIR", "USER", "LOGNAME", "SHELL")
_SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def scrubbed_env(venv: Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    env.setdefault("LANG", "en_US.UTF-8")
    env["PATH"] = (f"{venv / 'bin'}:" if venv else "") + _SYSTEM_PATH
    if venv:
        env["VIRTUAL_ENV"] = str(venv)
    env.update(
        PYTHONHASHSEED="0",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUNBUFFERED="1",
        MPLBACKEND="Agg",
        TOKENIZERS_PARALLELISM="false",
    )
    env.update(extra or {})
    return env


@dataclass
class ProcResult:
    returncode: int | None
    timed_out: bool
    cancelled: bool
    seconds: float

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.cancelled


class Proc:
    """One running command. `cancel()` kills its whole process group."""

    def __init__(self) -> None:
        self.process: asyncio.subprocess.Process | None = None
        self._cancelled = asyncio.Event()

    def cancel(self) -> None:
        self._cancelled.set()
        self._kill()

    def _kill(self) -> None:
        p = self.process
        if p is None or p.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if sys.platform == "win32":  # pragma: no cover - the project supports macOS/Linux
                p.kill()
            else:
                os.killpg(p.pid, signal.SIGKILL)

    async def run(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout_s: float,
        on_line: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> ProcResult:
        t0 = time.monotonic()
        self.process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,  # its own process group: killpg reaches its children too
        )
        assert self.process.stdout is not None
        stream = self.process.stdout

        async def pump() -> None:
            while True:
                raw = await stream.readline()
                if not raw:
                    return
                if on_line is not None:
                    r = on_line(raw.decode("utf-8", "replace").rstrip("\n"))
                    if asyncio.iscoroutine(r):
                        await r

        timed_out = False
        reader = asyncio.create_task(pump())
        waiter = asyncio.create_task(self.process.wait())
        stopper = asyncio.create_task(self._cancelled.wait())
        try:
            done, _ = await asyncio.wait(
                {waiter, stopper}, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED
            )
            if waiter not in done:
                timed_out = not self._cancelled.is_set()
                self._kill()
                await self.process.wait()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reader, 5)
        except asyncio.CancelledError:
            self._kill()
            raise
        finally:
            for t in (reader, waiter, stopper):
                if not t.done():
                    t.cancel()
        return ProcResult(self.process.returncode, timed_out, self._cancelled.is_set(), time.monotonic() - t0)


DEVICE_PROBE = (
    "import importlib.util as u\n"
    "d='cpu'\n"
    "if u.find_spec('torch'):\n"
    "    import torch\n"
    "    d='cuda' if torch.cuda.is_available() else 'mps' if getattr(torch.backends,'mps',None) and torch.backends.mps.is_available() else 'cpu'\n"
    "print(d)\n"
)


async def detect_device(python: Path, cwd: Path) -> str:
    """cuda → mps → cpu, as torch in that env sees it; cpu when the env has no torch."""
    out: list[str] = []
    r = await Proc().run(
        [str(python), "-c", DEVICE_PROBE],
        cwd=cwd,
        env=scrubbed_env(python.parent.parent),
        timeout_s=60,
        on_line=out.append,
    )
    d = out[-1].strip() if out else ""
    return d if r.ok and d in ("cuda", "mps", "cpu") else "cpu"
