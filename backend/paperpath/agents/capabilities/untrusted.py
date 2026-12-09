"""UntrustedContent: wraps tool results in data tags (prompt-injection defence).

The matching instruction text lives in specs/_fragments.yaml (`untrusted_content`), because every
prompt lives in YAML. Agents using this capability must list that fragment; the loader checks it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability

REQUIRED_FRAGMENT = "untrusted_content"


@dataclass
class UntrustedContent(AbstractCapability[Any]):
    async def after_tool_execute(
        self, ctx: RunContext[Any], *, call: Any, tool_def: Any, args: Any, result: Any
    ) -> Any:
        if isinstance(result, str):
            safe = result.replace("</tool_result>", "</tool_result_>")
            return f'<tool_result tool="{tool_def.name}">\n{safe}\n</tool_result>'
        return result
