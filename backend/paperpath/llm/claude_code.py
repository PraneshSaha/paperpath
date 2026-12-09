"""ClaudeCodeModel: a pydantic-ai Model driven by the local `claude` CLI via claude-agent-sdk (Spike A).

How one pydantic-ai request maps onto one Claude Code turn:

* **Lockdown.** No built-in Claude Code tools (`tools=[]`), no user/project settings, no external MCP
  (`strict_mcp_config`), `dontAsk` permissions, and a fixed empty working directory. The CLI can only call
  the tools PaperPath hands it.
* **Tool bridge.** The agent's function tools are exposed through an in-process MCP server. When Claude
  calls one, the handler runs it through pydantic-ai's own ToolManager for the current run, so arg
  validation, retries, ToolCallBudget and UntrustedContent all still apply. The CLI runs its own
  tool loop inside a single `request()`. pydantic-ai sees a single response, and the tool calls are recorded
  as NativeToolCallPart/NativeToolReturnPart for traces.
* **Native output.** Structured output uses the CLI's `output_format` (JSON schema), which the CLI
  validates before it returns.
* **History by replay.** Earlier turns are rendered into the prompt rather than resumed from CLI
  sessions, so PaperPath's ConversationStore stays the single source of truth.
* At most `MAX_CONCURRENT` CLI processes at once.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from pydantic_ai._instrumentation import get_instructions  # private; same helper FunctionModel uses
from pydantic_ai.exceptions import ModelRetry, ToolFailed, UnexpectedModelBehavior
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    ModelResponseStreamEvent,
    NativeToolCallPart,
    NativeToolReturnPart,
    RetryFeedbackPart,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import RunContext, ToolDefinition
from pydantic_ai.usage import RequestUsage

MAX_CONCURRENT = 2
MCP_SERVER = "paperpath"
_semaphore: asyncio.Semaphore | None = None


def _sem() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(MAX_CONCURRENT)
    return _semaphore


def default_cwd() -> Path:
    from paperpath.config import get_settings

    p = get_settings().home / "claude-cwd"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class _Turn:
    parts: list[ModelResponsePart] = field(default_factory=list)


def render_history(messages: Sequence[ModelMessage]) -> str:
    """Flatten the pydantic-ai history into one prompt. The last request's user text is the question."""
    convo: list[str] = []
    for m in messages:
        if isinstance(m, ModelRequest):
            for p in m.parts:
                if isinstance(p, UserPromptPart):
                    text = (
                        p.content
                        if isinstance(p.content, str)
                        else " ".join(c for c in p.content if isinstance(c, str))
                    )
                    convo.append(f"<user>\n{text}\n</user>")
                elif isinstance(p, RetryFeedbackPart):
                    convo.append(f"<user>\nYour previous answer was rejected: {p.model_response()}\n</user>")
        elif isinstance(m, ModelResponse):
            text = "".join(p.content for p in m.parts if isinstance(p, TextPart))
            if text:
                convo.append(f"<assistant>\n{text}\n</assistant>")
    if len(convo) == 1:
        return convo[0].removeprefix("<user>\n").removesuffix("\n</user>")
    return "The conversation so far is below; reply to the last <user> turn only.\n\n" + "\n\n".join(convo)


class ClaudeCodeModel(Model):
    def __init__(
        self,
        model_name: str | None = None,
        *,
        cwd: Path | None = None,
        cli_path: str | None = None,
        max_turns: int = 12,
        settings: ModelSettings | None = None,
    ) -> None:
        profile = ModelProfile(
            supports_tools=True,
            supports_json_schema_output=True,
            default_structured_output_mode="native",
            supports_image_input=False,
            supports_document_input=False,
            supports_audio_input=False,
            supports_video_input=False,
        )
        super().__init__(settings=settings, profile=profile)
        self._model_name = model_name
        self._cwd = cwd
        self._cli_path = cli_path
        self.max_turns = max_turns

    @property
    def model_name(self) -> str:
        return self._model_name or "claude-code"

    @property
    def system(self) -> str:
        return "anthropic"

    # -- tool bridge -----------------------------------------------------------------------------
    def _bridge(self, tools: list[ToolDefinition], turn: _Turn) -> list[Any]:
        from claude_agent_sdk import SdkMcpTool
        from pydantic_ai._run_context import get_current_run_context

        ctx = get_current_run_context()
        if tools and (ctx is None or ctx.tool_manager is None):
            raise UnexpectedModelBehavior("ClaudeCodeModel tools need an active agent run")

        def make(td: ToolDefinition) -> Any:
            async def handler(args: dict[str, Any]) -> dict[str, Any]:
                assert ctx is not None and ctx.tool_manager is not None
                call = ToolCallPart(td.name, args)
                turn.parts.append(
                    NativeToolCallPart(
                        td.name, args, tool_call_id=call.tool_call_id, provider_name="claude_code"
                    )
                )
                is_error = False
                # Nested dispatch: raw errors go back to Claude as tool errors. With wrapping on, pydantic-ai
                # would mark this run step as failed and re-issue the whole model request.
                try:
                    validated = await ctx.tool_manager.validate_tool_call(call, wrap_validation_errors=False)
                    result = await ctx.tool_manager.execute_tool_call(validated, wrap_validation_errors=False)
                    text = result if isinstance(result, str) else json.dumps(result, default=str)
                except ValidationError as e:
                    is_error, text = True, f"Invalid arguments: {e.errors(include_url=False)}"
                except (ModelRetry, ToolFailed) as e:
                    is_error, text = True, str(e)
                turn.parts.append(
                    NativeToolReturnPart(
                        td.name, text, tool_call_id=call.tool_call_id, provider_name="claude_code"
                    )
                )
                return {"content": [{"type": "text", "text": text}], "is_error": is_error}

            schema = td.parameters_json_schema or {"type": "object", "properties": {}}
            schema = {"type": "object", "properties": {}, **schema}
            return SdkMcpTool(
                name=td.name, description=td.description or td.name, input_schema=schema, handler=handler
            )

        return [make(td) for td in tools]

    # -- one CLI session ---------------------------------------------------------------------------
    def _options(
        self, messages: list[ModelMessage], params: ModelRequestParameters, tools: list[Any], stream: bool
    ) -> Any:
        from claude_agent_sdk import ClaudeAgentOptions, create_sdk_mcp_server

        if params.output_tools:
            raise UnexpectedModelBehavior("ClaudeCodeModel uses native structured output, not output tools")
        opts = ClaudeAgentOptions(
            tools=[],
            allowed_tools=[f"mcp__{MCP_SERVER}__{t.name}" for t in tools],
            mcp_servers={MCP_SERVER: create_sdk_mcp_server(MCP_SERVER, tools=tools)} if tools else {},
            strict_mcp_config=True,
            setting_sources=[],
            permission_mode="dontAsk",
            cwd=str(self._cwd or default_cwd()),
            cli_path=self._cli_path,
            model=self._model_name,
            system_prompt=get_instructions(messages, params) or "",
            max_turns=self.max_turns,
            include_partial_messages=stream,
        )
        if params.output_mode == "native" and params.output_object is not None:
            opts.output_format = {"type": "json_schema", "schema": params.output_object.json_schema}
        return opts

    async def _session(
        self, messages: list[ModelMessage], params: ModelRequestParameters, *, stream: bool
    ) -> AsyncGenerator[tuple[str, Any]]:
        """Yield ("text_delta", (msg_key, str)) | ("part", NativeTool*Part) | ("model", name) | ("done", response)."""
        from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, query

        turn = _Turn()
        tools = self._bridge(list(params.function_tools), turn)
        opts = self._options(messages, params, tools, stream)
        structured = opts.output_format is not None
        result: ResultMessage | None = None
        model_used: str | None = None
        texts: list[str] = []
        emitted = 0
        msg_no = 0
        async with _sem():
            async for m in query(prompt=render_history(messages), options=opts):
                while emitted < len(turn.parts):  # tool calls/returns made by the bridge since last message
                    yield "part", turn.parts[emitted]
                    emitted += 1
                if isinstance(m, StreamEvent):
                    ev = m.event
                    if ev.get("type") == "message_start":
                        msg_no += 1
                    elif (
                        not structured
                        and ev.get("type") == "content_block_delta"
                        and (ev.get("delta") or {}).get("type") == "text_delta"
                    ):
                        yield "text_delta", (f"msg{msg_no}-{ev.get('index', 0)}", ev["delta"]["text"])
                elif isinstance(m, AssistantMessage):
                    if model_used is None:
                        model_used = m.model
                        yield "model", m.model
                    texts.extend(b.text for b in m.content if isinstance(b, TextBlock))
                elif isinstance(m, ResultMessage):
                    result = m
        while emitted < len(turn.parts):
            yield "part", turn.parts[emitted]
            emitted += 1
        if result is None:
            raise UnexpectedModelBehavior("claude CLI ended without a result")
        if result.is_error:
            raise UnexpectedModelBehavior(
                f"claude CLI error ({result.subtype}): {(result.result or '')[:500]}"
            )
        if structured:
            if result.structured_output is None:
                raise UnexpectedModelBehavior("claude CLI returned no structured output")
            final = json.dumps(result.structured_output)
        else:
            final = result.result if result.result is not None else (texts[-1] if texts else "")
        u = result.usage or {}
        usage = RequestUsage(
            input_tokens=int(u.get("input_tokens") or 0)
            + int(u.get("cache_read_input_tokens") or 0)
            + int(u.get("cache_creation_input_tokens") or 0),
            output_tokens=int(u.get("output_tokens") or 0),
            cache_read_tokens=int(u.get("cache_read_input_tokens") or 0),
            cache_write_tokens=int(u.get("cache_creation_input_tokens") or 0),
        )
        yield (
            "done",
            ModelResponse(
                parts=[*turn.parts, TextPart(final)],
                usage=usage,
                model_name=model_used or self.model_name,
                provider_name="claude_code",
                provider_details={
                    "session_id": result.session_id,
                    "cost_usd": result.total_cost_usd,
                    "num_turns": result.num_turns,
                    "duration_ms": result.duration_ms,
                },
            ),
        )

    # -- pydantic-ai Model API -------------------------------------------------------------------
    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        _settings, params = self.prepare_request(model_settings, model_request_parameters)
        async for kind, value in self._session(messages, params, stream=False):
            if kind == "done":
                assert isinstance(value, ModelResponse)
                return value
        raise UnexpectedModelBehavior("claude CLI session ended early")  # pragma: no cover

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        _settings, params = self.prepare_request(model_settings, model_request_parameters)
        gen = self._session(messages, params, stream=True)
        try:
            yield ClaudeCodeStreamedResponse(
                model_request_parameters=params, _model_name=self.model_name, _session=gen
            )
        finally:
            await gen.aclose()


@dataclass
class ClaudeCodeStreamedResponse(StreamedResponse):
    """Text streams as it is generated. When a message ends in a tool call, its preamble text stays
    as its own TextPart. Because the final answer is the CLI's `result`, the run's final output is the
    authoritative text."""

    _model_name: str = "claude-code"
    _session: AsyncIterator[tuple[str, Any]] | None = None
    _timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    _final: ModelResponse | None = None

    async def _get_event_iterator(self) -> AsyncIterator[ModelResponseStreamEvent]:
        assert self._session is not None
        streamed_any = False
        async for kind, value in self._session:
            if kind == "text_delta":
                key, text = value
                streamed_any = True
                for ev in self._parts_manager.handle_text_delta(vendor_part_id=key, content=text):
                    yield ev
            elif kind == "part":
                yield self._parts_manager.handle_part(
                    vendor_part_id=f"tool-{value.tool_call_id}-{value.part_kind}", part=value
                )
            elif kind == "model":
                self._model_name = value
            elif kind == "done":
                self._final = value
                self._usage = value.usage
                self.provider_details = value.provider_details
                if not streamed_any:  # structured output (or a CLI that sent no deltas): one final chunk
                    final = value.parts[-1]
                    assert isinstance(final, TextPart)
                    for ev in self._parts_manager.handle_text_delta(
                        vendor_part_id="final", content=final.content
                    ):
                        yield ev

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def provider_name(self) -> str:
        return "claude_code"

    @property
    def provider_url(self) -> None:
        return None

    @property
    def timestamp(self) -> datetime:
        return self._timestamp
