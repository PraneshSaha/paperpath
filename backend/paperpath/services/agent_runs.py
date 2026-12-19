"""Shared plumbing for streamed agent runs: Ask, the Socratic debate and (M10) discussions.

One stream handler (text deltas batched on the bus), one pool of run slots (so long work never starves
Ask), one way to stop a run, and one plain sentence for whatever a run fails with (docs/phases/M10.md
§10.1). Each caller keeps its own events and its own records.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

FLUSH_S = 0.05  # stream deltas are batched about this often
MAX_RUNS = 4  # agent runs at once across Ask, Socratic and discussions; held per turn, never per message
CANCEL_WAIT_S = 2.0


def slots(rt: Any) -> asyncio.Semaphore:
    """The one pool of run slots for this runtime."""
    s: asyncio.Semaphore | None = rt.parts.get("agent_slots")
    if s is None:
        s = rt.parts["agent_slots"] = asyncio.Semaphore(MAX_RUNS)
    return s


class TextStream:
    """An event_stream_handler for factory.run that publishes the text as it's written:
    `bus.publish(event, text=<batch>, **ids)` about every FLUSH_S. `text` holds everything so far;
    `on_piece` (optional) sees each piece too, `on_event` every stream event (tool calls, results)."""

    def __init__(
        self,
        bus: Any,
        event: str,
        on_piece: Callable[[str], None] | None = None,
        on_event: Callable[[Any], None] | None = None,
        **ids: Any,
    ) -> None:
        self.bus, self.event, self.ids, self.on_piece, self.on_event = bus, event, ids, on_piece, on_event
        self.text = ""
        self._pending: list[str] = []
        self._last = time.perf_counter()

    def flush(self) -> None:
        if self._pending:
            self.bus.publish(self.event, text="".join(self._pending), **self.ids)
            self._pending.clear()
        self._last = time.perf_counter()

    async def __call__(self, _ctx: Any, events: Any) -> None:
        from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

        async for ev in events:
            if self.on_event is not None:
                self.on_event(ev)
            piece = ""
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                piece = ev.part.content
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                piece = ev.delta.content_delta
            if piece:
                self.text += piece
                if self.on_piece is not None:
                    self.on_piece(piece)
                self._pending.append(piece)
                if time.perf_counter() - self._last >= FLUSH_S:
                    self.flush()
        self.flush()


async def cancel(token: Any, task: asyncio.Task[Any] | None, wait_s: float = CANCEL_WAIT_S) -> None:
    """Stop a run: cancel its token, and its task too if it hasn't ended within wait_s (a subprocess
    provider may not see the token until its next event)."""
    token.cancel()
    if task is None or task.done():
        return
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=wait_s)
    except TimeoutError:
        task.cancel()
    except BaseException:
        pass


def is_cancelled(e: BaseException) -> bool:
    from pydantic_ai import RunCancelled

    return isinstance(e, RunCancelled | asyncio.CancelledError)


def error_message(e: BaseException) -> str:
    """Plain sentence for anything a run can fail with."""
    from pydantic_ai.exceptions import (
        ModelHTTPError,
        OutputTokenLimitExceeded,
        UnexpectedModelBehavior,
        UsageLimitExceeded,
    )

    from paperpath.llm.registry import ProviderError

    if isinstance(e, ProviderError):
        return str(e)
    if isinstance(e, UsageLimitExceeded):
        return "This question needed more steps than allowed. Try a narrower question."
    if isinstance(e, ModelHTTPError):
        if e.status_code in (401, 403):
            return "The AI provider refused the request. Check its API key in Preferences → AI providers."
        if e.status_code == 429:
            return "The AI provider is limiting requests right now. Try again in a minute."
        if e.status_code >= 500:
            return "The AI provider is having trouble right now. Try again shortly."
        return (
            "The AI provider couldn't handle this request. Try again, or pick another model in Preferences."
        )
    if isinstance(e, TimeoutError | asyncio.TimeoutError):
        return "The AI provider took too long to answer. Try again."
    if isinstance(e, ConnectionError | OSError) or type(e).__module__.startswith("httpx"):
        return "Couldn't reach the AI provider. Is it running? (For Ollama, start it with `ollama serve`.)"
    if isinstance(e, OutputTokenLimitExceeded):  # before its parent, UnexpectedModelBehavior
        return (
            "The model ran out of room before it finished answering. Try again, or ask a narrower question."
        )
    if isinstance(e, UnexpectedModelBehavior):
        return "The model gave an answer PaperPath couldn't use. Try again, or pick another model in Preferences."
    return "Something went wrong while answering. The details are in PaperPath's log."
