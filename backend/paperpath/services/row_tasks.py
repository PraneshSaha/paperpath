"""Tasks that own one running row each (M14 pass scores, M16 mechanism suggestions).

A row is claimed `running` in a write transaction (a partial unique index allows one per subject), its task
runs outside the job queue and always leaves it done or failed in a `finally`, boot marks leftovers failed
(each service's `sweep_interrupted`) and shutdown cancels the tasks here (`stop_all`).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import Any


def tasks(rt: Any, kind: str) -> dict[str, asyncio.Task[None]]:
    t: dict[str, asyncio.Task[None]] = rt.parts.setdefault(f"{kind}_tasks", {})
    return t


def spawn(rt: Any, kind: str, row_id: str, coro: Coroutine[Any, Any, None]) -> None:
    """Start the row's task, forgotten when it ends."""
    ts = tasks(rt, kind)
    task = asyncio.create_task(coro, name=f"{kind}-{row_id}")
    ts[row_id] = task
    task.add_done_callback(lambda t: ts.pop(row_id, None) if ts.get(row_id) is t else None)


async def wait(rt: Any, kind: str, row_id: str, timeout: float) -> None:
    """Wait for the row's task (shielded: the waiter giving up never stops it)."""
    t = tasks(rt, kind).get(row_id)
    if t is not None and not t.done():
        with contextlib.suppress(asyncio.TimeoutError, Exception):
            await asyncio.wait_for(asyncio.shield(t), timeout)


async def cancel(rt: Any, kind: str, row_id: str) -> bool:
    """Cancel the row's task and wait for its `finally`. True when one was running."""
    t = tasks(rt, kind).get(row_id)
    if t is None or t.done():
        return False
    t.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await t
    return True


async def stop_all(rt: Any, kind: str) -> None:
    for rid in list(tasks(rt, kind)):
        await cancel(rt, kind, rid)
