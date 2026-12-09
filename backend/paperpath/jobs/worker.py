"""Single job worker task: runs queued jobs one at a time, resumable via job_steps, cancellable."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any

from paperpath.jobs import queue
from paperpath.jobs.events import EventBus
from paperpath.jobs.registry import HANDLERS

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    pass


@dataclass
class JobContext:
    job_id: str
    kind: str
    payload: dict[str, Any]
    db: Any
    bus: EventBus
    runtime: Any = None
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)

    def check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise JobCancelled

    async def progress(self, fraction: float, stage: str | None = None) -> None:
        self.check_cancelled()
        async with self.db.write() as c:
            queue.set_status(
                c, self.job_id, "running", progress=round(fraction, 4), **({"stage": stage} if stage else {})
            )
        self.bus.publish("job.progress", job_id=self.job_id, progress=round(fraction, 4), stage=stage)

    async def log(self, message: str, level: str = "info", **data: Any) -> None:
        async with self.db.write() as c:
            eid = queue.add_event(c, self.job_id, level, message, data or None)
        self.bus.publish("job.log", job_id=self.job_id, id=eid, level=level, message=message)

    async def step(self, name: str, fn: Any) -> Any:
        """Checkpoint: run `await fn()` once; on resume, return the saved output instead."""
        with self.db.read() as c:
            done = queue.step_output(c, self.job_id, name)
        if done is not None:
            await self.log(f"step {name}: resumed from checkpoint")
            return done
        self.check_cancelled()
        out = await fn()
        async with self.db.write() as c:
            queue.save_step(c, self.job_id, name, out)
        return out


class Worker:
    def __init__(self, db: Any, bus: EventBus, runtime: Any = None, poll_s: float = 1.0) -> None:
        self.db, self.bus, self.runtime, self.poll_s = db, bus, runtime, poll_s
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._current: JobContext | None = None
        self._current_task: asyncio.Task[Any] | None = None

    async def start(self) -> None:
        async with self.db.write() as c:
            resumed = queue.requeue_interrupted(c)
        for jid in resumed:
            log.info("job %s was interrupted; it will resume", jid)
        self._task = asyncio.create_task(self._loop(), name="paperpath-worker")

    async def stop(self) -> None:
        if self._current is not None:
            self._current.cancelled.set()  # leave it `running`: the next boot resumes it
        for t in (self._current_task, self._task):
            if t is not None:
                t.cancel()
        for t in (self._current_task, self._task):
            if t is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t

    def notify(self) -> None:
        self._wake.set()

    async def cancel(self, job_id: str) -> bool:
        if self._current is not None and self._current.job_id == job_id:
            self._current.cancelled.set()
            if self._current_task is not None:
                self._current_task.cancel()
            return True
        async with self.db.write() as c:
            j = queue.get(c, job_id)
            if j and j["status"] == "queued":
                queue.set_status(c, job_id, "cancelled")
                self.bus.publish("job.status", job_id=job_id, status="cancelled")
                return True
        return False

    async def _loop(self) -> None:
        while True:
            with self.db.read() as c:
                j = queue.next_queued(c)
            if j is None:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self.poll_s)
                continue
            await self.run_one(j)

    async def run_one(self, j: dict[str, Any]) -> None:
        jid = j["id"]
        ctx = JobContext(jid, j["kind"], j.get("payload") or {}, self.db, self.bus, self.runtime)
        handler = HANDLERS.get(j["kind"])
        async with self.db.write() as c:
            queue.set_status(c, jid, "running")
        self.bus.publish("job.status", job_id=jid, status="running", kind=j["kind"])
        if handler is None:
            await self._finish(jid, "failed", error=f"no handler for job kind {j['kind']!r}")
            return
        self._current = ctx
        self._current_task = asyncio.create_task(handler(ctx))
        try:
            result = await self._current_task
            await self._finish(jid, "succeeded", result=result or {}, progress=1.0)
        except (JobCancelled, asyncio.CancelledError):
            if ctx.cancelled.is_set() and self._task is not None and not self._task.cancelling():
                await self._finish(jid, "cancelled")
            else:
                raise  # server shutdown: stays `running`, resumed on next boot
        except Exception as e:
            log.exception("job %s failed", jid)
            await self._finish(jid, "failed", error=f"{type(e).__name__}: {e}"[:2000])
        finally:
            self._current = None
            self._current_task = None

    async def _finish(self, jid: str, status: str, **fields: Any) -> None:
        async with self.db.write() as c:
            queue.set_status(c, jid, status, **fields)
        self.bus.publish("job.status", job_id=jid, status=status, error=fields.get("error"))
