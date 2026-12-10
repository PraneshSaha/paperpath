"""TensorBoard on demand (docs/phases/M5.md §1.7).

One `tensorboard` process per workspace, from the exercise env, on its own free port bound to 127.0.0.1,
showing that workspace's training logs. The page embeds it in a sandboxed iframe and sends a heartbeat
while it's visible; a process without one for IDLE_S is stopped, and all are stopped at shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from paperpath.runners.proc import Proc, scrubbed_env

log = logging.getLogger(__name__)
IDLE_S = 600.0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class Board:
    workspace_id: str
    port: int
    logdir: Path
    proc: Proc
    task: asyncio.Task[object]
    last_seen: float = field(default_factory=time.monotonic)
    lines: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


class TensorBoards:
    def __init__(self, idle_s: float = IDLE_S) -> None:
        self.boards: dict[str, Board] = {}
        self.idle_s = idle_s
        self._reaper: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def start(self, workspace_id: str, python: Path, logdir: Path) -> Board:
        async with self._lock:
            b = self.boards.get(workspace_id)
            if b is not None and not b.task.done():
                b.last_seen = time.monotonic()
                return b
            logdir.mkdir(parents=True, exist_ok=True)
            port = free_port()
            proc = Proc()
            lines: list[str] = []
            cmd = [str(python), "-m", "tensorboard.main", "--logdir", str(logdir), "--port", str(port),
                   "--host", "127.0.0.1", "--reload_interval", "5"]  # fmt: skip

            def keep(s: str) -> None:
                if len(lines) < 200:
                    lines.append(s)

            env = scrubbed_env(python.parent.parent)
            task: asyncio.Task[object] = asyncio.create_task(
                proc.run(cmd, cwd=logdir, env=env, timeout_s=86400, on_line=keep)
            )
            b = Board(workspace_id, port, logdir, proc, task, lines=lines)
            self.boards[workspace_id] = b
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.create_task(self._reap())
        await self._wait_ready(b)
        return b

    async def _wait_ready(self, b: Board, timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        async with httpx.AsyncClient(timeout=2.0) as client:
            while time.monotonic() < deadline:
                if b.task.done():
                    raise RuntimeError("TensorBoard exited: " + " ".join(b.lines[-5:])[:500])
                with contextlib.suppress(httpx.HTTPError):
                    if (await client.get(b.url)).status_code < 500:
                        return
                await asyncio.sleep(0.5)
        raise RuntimeError("TensorBoard didn't start within a minute.")

    def heartbeat(self, workspace_id: str) -> bool:
        b = self.boards.get(workspace_id)
        if b is None or b.task.done():
            return False
        b.last_seen = time.monotonic()
        return True

    def status(self, workspace_id: str) -> Board | None:
        b = self.boards.get(workspace_id)
        return b if b is not None and not b.task.done() else None

    async def stop(self, workspace_id: str) -> bool:
        b = self.boards.pop(workspace_id, None)
        if b is None:
            return False
        b.proc.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(b.task, 10)
        return True

    async def stop_all(self) -> None:
        for wid in list(self.boards):
            await self.stop(wid)
        if self._reaper is not None:
            self._reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reaper

    async def reap_once(self) -> list[str]:
        now = time.monotonic()
        idle = [w for w, b in self.boards.items() if b.task.done() or now - b.last_seen > self.idle_s]
        for w in idle:
            log.info("stopping idle TensorBoard for %s", w)
            await self.stop(w)
        return idle

    async def _reap(self) -> None:
        while self.boards:
            await asyncio.sleep(min(30.0, self.idle_s / 4))
            await self.reap_once()
