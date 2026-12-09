"""In-process event bus: one ordered stream fanned out to SSE subscribers.

Events carry a monotonically increasing `seq`, so a client can tell the order and spot a gap. Each
subscriber has a bounded queue. A slow client loses its oldest events and gets a `{"type": "overflow"}`
marker, rather than slowing the publisher down.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

QUEUE_MAX = 1000


class EventBus:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue[dict[str, Any]]] = set()
        self._seq = itertools.count(1)

    def publish(self, type_: str, **data: Any) -> dict[str, Any]:
        ev = {"seq": next(self._seq), "type": type_, **data}
        for q in list(self._subs):
            if q.qsize() >= q.maxsize - 1:  # room for the overflow marker + this event
                while q.qsize() > q.maxsize - 2:
                    q.get_nowait()
                q.put_nowait({"seq": ev["seq"], "type": "overflow"})
            q.put_nowait(ev)
        return ev

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_MAX)
        self._subs.add(q)
        try:
            yield q
        finally:
            self._subs.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)
