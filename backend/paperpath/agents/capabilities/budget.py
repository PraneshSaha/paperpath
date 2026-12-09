"""ToolCallBudget(max_calls): cap on tool calls per run.

Over budget, the call is NOT executed and the model gets a plain tool result telling it to answer now.
(Raising ModelRetry instead would count against the tool's retry limit and crash the run.) The run's
request_limit remains the hard stop for a model that ignores the message.

The Claude Code tool bridge (llm/tool_bridge.py) applies the same budget to tools run inside the CLI,
which pydantic-ai's usage limits cannot see.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability

EXHAUSTED = "Tool budget exhausted ({n} calls). Do not call any more tools; answer now with what you have."


@dataclass
class ToolCallBudget(AbstractCapability[Any]):
    max_calls: int = 12
    _used: int = field(default=0, init=False, repr=False)

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        return ToolCallBudget(max_calls=self.max_calls)  # fresh counter per run

    async def wrap_tool_execute(
        self, ctx: RunContext[Any], *, call: Any, tool_def: Any, args: Any, handler: Any
    ) -> Any:
        self._used += 1
        if self._used > self.max_calls:
            return EXHAUSTED.format(n=self.max_calls)
        return await handler(args)

    @property
    def used(self) -> int:
        return self._used
