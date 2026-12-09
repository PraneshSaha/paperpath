"""Job kinds → handlers. A handler is `async def (ctx: JobContext) -> dict | None`."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from paperpath.jobs.worker import JobContext

Handler = Callable[["JobContext"], Coroutine[Any, Any, dict[str, Any] | None]]
HANDLERS: dict[str, Handler] = {}


def job(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


def load_builtin() -> None:
    from paperpath.jobs import handlers, library_jobs  # noqa: F401  (registers on import)
