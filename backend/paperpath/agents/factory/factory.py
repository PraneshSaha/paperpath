"""AgentFactory: the only way PaperPath builds and runs agents (PLAN §3.5).

    result = await factory.run("quiz_gen", deps)

Feature code never constructs `Agent(...)` itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
import zlib
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic_ai import Agent
from pydantic_ai.agent import AgentRunResult
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationStore
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage, UsageLimits

from paperpath.agents.deps import BaseDeps
from paperpath.agents.factory.definition import AgentDefinition
from paperpath.agents.factory.loader import SPECS_DIR, load_all
from paperpath.agents.factory.registry import TypeRegistry
from paperpath.agents.factory.render import compile_typed, render

# the discussion a run belongs to, for runs started inside it (a turn's web search): its token cap counts them
CURRENT_DISCUSSION: ContextVar[str | None] = ContextVar("current_discussion", default=None)

log = logging.getLogger(__name__)


class ModelRouter(Protocol):
    """Resolves a routing role to (provider_id, model). Implemented by llm/registry.py."""

    def for_role(self, role: str) -> tuple[str, Model]: ...


@dataclass
class StaticRouter:
    """One model for every role (tests, CLI previews)."""

    model: Model
    provider_id: str = "static"

    def for_role(self, role: str) -> tuple[str, Model]:
        return self.provider_id, self.model


class AgentRunRecorder(Protocol):
    async def record(self, row: dict[str, Any], trace: bytes | None) -> None: ...


class DbRunRecorder:
    """Writes agent_runs + a zlib-compressed trace into agent_run_traces (DB rule 4)."""

    def __init__(self, db: Any) -> None:
        self.db = db

    async def record(self, row: dict[str, Any], trace: bytes | None) -> None:
        comp = zlib.compress(trace, 6) if trace else None
        async with self.db.write() as c:
            keys = list(row)
            c.execute(
                f"INSERT INTO agent_runs ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                [row[k] for k in keys],
            )
            if comp is not None and trace is not None:
                c.execute(
                    "INSERT INTO agent_run_traces(run_id, trace_zlib, raw_bytes, created_at) VALUES (?,?,?,?)",
                    (row["id"], comp, len(trace), row["created_at"]),
                )


class NullRecorder:
    async def record(self, row: dict[str, Any], trace: bytes | None) -> None:
        return None


@dataclass(frozen=True)
class RenderedPrompt:
    agent_id: str
    version: int
    instructions: str
    user_message: str


@dataclass
class FactoryRun:
    """What `run()` returns: the pydantic-ai result plus our bookkeeping."""

    result: AgentRunResult[Any]
    run_id: str
    provider_id: str
    duration_ms: int
    saved_entries: list[Any] = field(default_factory=list)  # conversation entries this run added
    model_name: str = ""

    @property
    def output(self) -> Any:
        return self.result.output


class AgentFactory:
    def __init__(
        self,
        router: ModelRouter,
        *,
        specs_dir: Path = SPECS_DIR,
        types: TypeRegistry | None = None,
        conversations: ConversationStore | None = None,
        recorder: AgentRunRecorder | None = None,
    ) -> None:
        self.router = router
        self.specs_dir = specs_dir
        self.types = types or TypeRegistry()
        self.conversations = conversations
        self.recorder = recorder or NullRecorder()
        self.definitions: dict[str, AgentDefinition] = {}
        self._agents: dict[str, Agent[Any, Any]] = {}
        self._user_templates: dict[str, Any] = {}

    # -- loading -------------------------------------------------------------------------------
    def load_all(self) -> list[AgentDefinition]:
        """Parse + validate every spec. Raises AgentDefinitionError listing every problem."""
        self.definitions = load_all(self.specs_dir, self.types)
        self._agents.clear()
        self._user_templates.clear()
        return list(self.definitions.values())

    def definition(self, agent_id: str) -> AgentDefinition:
        try:
            return self.definitions[agent_id]
        except KeyError:
            raise KeyError(f"unknown agent {agent_id!r}; known: {sorted(self.definitions)}") from None

    def get(self, agent_id: str) -> Agent[Any, Any]:
        """Build (once) via Agent.from_spec. Templates are compiled against the deps type here."""
        if agent_id in self._agents:
            return self._agents[agent_id]
        d = self.definition(agent_id)
        output_type: Any = self.types.output_type(d.meta.output)
        agent: Agent[Any, Any] = Agent.from_spec(
            d.spec_for_build(),
            deps_type=self.types.deps_type(d.meta.deps),
            output_type=output_type,
            custom_capability_types=self.types.capabilities,
            defer_model_check=True,
        )
        self._agents[agent_id] = agent
        return agent

    def _user_message(self, d: AgentDefinition, deps: BaseDeps) -> str:
        if not d.meta.user_template:
            return ""
        if d.id not in self._user_templates:
            self._user_templates[d.id] = compile_typed(
                d.meta.user_template, self.types.deps_type(d.meta.deps), f"{d.id} user_template"
            )
        return render(self._user_templates[d.id], deps).strip()

    def _prepare(self, agent_id: str, deps: BaseDeps) -> tuple[AgentDefinition, Agent[Any, Any], str]:
        d = self.definition(agent_id)
        expected = self.types.deps_type(d.meta.deps)
        if not isinstance(deps, expected):
            raise TypeError(f"{agent_id} expects deps {expected.__name__}, got {type(deps).__name__}")
        deps.limits = d.meta.limits
        return d, self.get(agent_id), self._user_message(d, deps)

    def _limits(self, d: AgentDefinition, total_tokens: int | None = None) -> UsageLimits:
        return UsageLimits(request_limit=d.meta.limits.request_limit or 20, total_tokens_limit=total_tokens)

    # -- running -------------------------------------------------------------------------------
    async def run(
        self,
        agent_id: str,
        deps: BaseDeps,
        *,
        conversation_id: str | None = None,
        model: Model | None = None,
        provider_id: str | None = None,
        run_id: str | None = None,
        attachments: Sequence[Any] = (),
        event_stream_handler: Any = None,
        cancellation_token: Any = None,
        web_search: bool = False,
        follow_up: tuple[list[Any], str] | None = None,
        capabilities: Sequence[Any] = (),
        usage: RunUsage | None = None,
        total_tokens_limit: int | None = None,
        discussion_id: str | None = None,
    ) -> FactoryRun:
        """Run an agent to completion.

        `attachments` are extra user-content parts (e.g. a `BinaryContent` image) sent after the rendered
        user message. `event_stream_handler` receives pydantic-ai's stream events (text deltas, tool calls)
        while the full tool loop runs, which is how answers stream to the UI. `web_search` adds the provider's
        own web search (pydantic-ai's native WebSearchTool) for this run; check `web_search_for` first.
        `follow_up` = (earlier messages, a new user message): continue that exchange instead of starting
        over (used to tell a model that only announced a search to go ahead).
        `capabilities` are added to the spec's for this run only (a discussion agent's allowed tool groups);
        the spec's own (UntrustedContent, ToolCallBudget) still wrap them. `usage` is a RunUsage the caller
        owns: it keeps the tokens of a run that fails or is cancelled, and is what gets recorded.
        (Not with a conversation, which carries its own usage.) `total_tokens_limit` caps this run; `discussion_id` is recorded on the run (the discussion's cap).
        """
        d, agent, user_msg = self._prepare(agent_id, deps)
        if model is None:
            provider_id, model = self.router.for_role(d.meta.role)
        discussion_id = (
            discussion_id or CURRENT_DISCUSSION.get()
        )  # nested runs (a turn's web search) count too
        conversation = await self._load_conversation(d, conversation_id)
        run_id = run_id or str(uuid.uuid4())
        t0 = time.perf_counter()
        status, error, result = "ok", None, None
        # a conversation carries its own usage (pydantic-ai refuses both); runs without one count into ours
        if conversation is None and usage is None:
            usage = RunUsage()
        try:
            kwargs: dict[str, Any] = {
                "deps": deps,
                "model": model,
                "usage_limits": self._limits(d, total_tokens_limit),
            }
            if conversation is None:
                kwargs["usage"] = usage
            extra: list[Any] = list(capabilities)
            if conversation is not None:
                kwargs["conversation"] = conversation
            if event_stream_handler is not None:
                kwargs["event_stream_handler"] = event_stream_handler
            if cancellation_token is not None:
                kwargs["cancellation_token"] = cancellation_token
            if web_search:
                from pydantic_ai.capabilities import NativeTool
                from pydantic_ai.native_tools import WebSearchTool

                extra.append(NativeTool(WebSearchTool()))
            if extra:
                kwargs["capabilities"] = extra
            prompt: Any = [user_msg, *attachments] if attachments else (user_msg or None)
            if follow_up is not None:
                kwargs["message_history"], prompt = follow_up
            streamed = False
            if event_stream_handler is not None:

                async def tracked(ctx: Any, events: Any) -> None:
                    async def seen() -> Any:
                        nonlocal streamed
                        async for ev in events:
                            streamed = True
                            yield ev

                    await event_stream_handler(ctx, seen())

                kwargs["event_stream_handler"] = tracked
            try:
                result = await agent.run(prompt, **kwargs)
            except Exception as e:
                # one more try for a fixable provider error, unless part of an answer already reached the
                # screen (a second run would show it twice)
                if streamed or not worth_retrying(e):
                    raise
                log.warning("%s: %s; trying once more", agent_id, f"{type(e).__name__}: {e}"[:300])
                await asyncio.sleep(RETRY_PAUSE_S)
                result = await agent.run(prompt, **kwargs)  # the same usage object: both attempts count
            saved: list[Any] = []
            if conversation is not None and self.conversations is not None:
                saved = await self.conversations.save(result, scope=d.meta.conversation)
            return FactoryRun(
                result,
                run_id,
                provider_id or "?",
                int((time.perf_counter() - t0) * 1000),
                saved_entries=list(saved),
                model_name=str(getattr(model, "model_name", "") or ""),
            )
        except BaseException as e:
            status, error = _failed(e)
            raise
        finally:
            await self._record(
                d, run_id, provider_id, model, result, status, error, t0,
                usage=usage if conversation is None else None, discussion_id=discussion_id,
            )  # fmt: skip

    def web_search_for(self, agent_id: str) -> Any:
        """The router's WebSearchInfo for this agent's role, or None when the router can't tell."""
        fn = getattr(self.router, "web_search", None)
        return fn(self.definition(agent_id).meta.role) if fn is not None else None

    def model_for(self, provider_id: str) -> Model:
        """A specific provider's model (the web step's fallback provider), from the router."""
        return self.router.model_for(provider_id)  # type: ignore[attr-defined, no-any-return]

    @asynccontextmanager
    async def run_stream(
        self, agent_id: str, deps: BaseDeps, *, model: Model | None = None, provider_id: str | None = None
    ) -> AsyncIterator[Any]:
        d, agent, user_msg = self._prepare(agent_id, deps)
        if model is None:
            provider_id, model = self.router.for_role(d.meta.role)
        run_id = str(uuid.uuid4())
        t0 = time.perf_counter()
        status, error, result = "ok", None, None
        try:
            async with agent.run_stream(
                user_msg or None, deps=deps, model=model, usage_limits=self._limits(d)
            ) as stream:
                yield stream
                result = stream
        except BaseException as e:
            status, error = _failed(e)
            raise
        finally:
            await self._record(d, run_id, provider_id, model, result, status, error, t0)

    async def _load_conversation(
        self, d: AgentDefinition, conversation_id: str | None
    ) -> Conversation | None:
        if d.meta.conversation is None:
            if conversation_id is not None:
                raise ValueError(f"{d.id} is not a conversational agent")
            return None
        if conversation_id is None:
            raise ValueError(f"{d.id} needs a conversation_id")
        if self.conversations is None:
            raise RuntimeError("no ConversationStore configured")
        loaded = await self.conversations.load(conversation_id, scope=d.meta.conversation)
        return loaded or Conversation(conversation_id=conversation_id)

    async def _record(
        self,
        d: AgentDefinition,
        run_id: str,
        provider_id: str | None,
        model: Any,
        result: Any,
        status: str,
        error: str | None,
        t0: float,
        *,
        usage: RunUsage | None = None,
        discussion_id: str | None = None,
    ) -> None:
        if usage is None:
            usage = getattr(result, "usage", None) if result is not None else None
            if usage is not None and not isinstance(usage, RunUsage) and callable(usage):
                usage = usage()  # older/streamed result types expose usage() as a method
        trace = None
        if result is not None and hasattr(result, "all_messages"):
            try:
                trace = ModelMessagesTypeAdapter.dump_json(result.all_messages())
            except Exception:  # never let tracing break a run
                trace = json.dumps({"error": "trace serialisation failed"}).encode()
        row = {
            "id": run_id,
            "agent": d.id,
            "agent_version": d.meta.version,
            "role": d.meta.role,
            "provider_id": provider_id,
            "model": getattr(model, "model_name", str(model)),
            "status": status,
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
            "cost_usd": _reported_cost(result),
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "error": error,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if discussion_id is not None:
            row["discussion_id"] = discussion_id
        try:
            await self.recorder.record(row, trace)
        except Exception:
            log.exception("failed to record agent run %s", run_id)

    # -- review tooling ------------------------------------------------------------------------
    def render_preview(self, agent_id: str, deps: BaseDeps) -> RenderedPrompt:
        d, _agent, user_msg = self._prepare(agent_id, deps)
        dt = self.types.deps_type(d.meta.deps)
        parts = [
            render(compile_typed(t, dt, f"{agent_id} instructions"), deps).strip() for t in d.instructions
        ]
        return RenderedPrompt(agent_id, d.meta.version, "\n\n".join(parts), user_msg)


RETRY_PAUSE_S = 2.0


def _reported_cost(result: Any) -> float | None:
    """The cost a provider reported on its responses (Claude Code does), summed; None when none did."""
    if result is None or not hasattr(result, "all_messages"):
        return None
    try:
        costs = [
            float(c)
            for m in result.all_messages()
            if (c := (getattr(m, "provider_details", None) or {}).get("cost_usd")) is not None
        ]
    except Exception:
        return None
    return round(sum(costs), 6) if costs else None


def worth_retrying(e: BaseException) -> bool:
    """A provider error one more try can fix: an invalid or empty reply (seen live: DeepSeek sent a body
    with no id or choices), a timeout, overload, a 5xx or a rate limit. The SDKs already retry HTTP errors
    twice; this also covers replies that arrive and turn out broken. Not a bad key, missing access, a
    rejected or too-long request, a model whose output never validated, or a cancelled run."""
    import asyncio

    from pydantic_ai import RunCancelled
    from pydantic_ai import exceptions as x

    if isinstance(e, RunCancelled | asyncio.CancelledError) or type(e).__name__ == "JobCancelled":
        return False
    fixed = (x.ModelAuthenticationError, x.ModelNotFoundError, x.ModelRequestRejectedError, x.ModelQuotaExceededError,
             x.ModelContextWindowExceededError, x.ModelFeatureUnsupportedError, x.UsageLimitExceeded, x.UserError)  # fmt: skip
    if isinstance(e, fixed):
        return False
    # provider faults only: a model that kept failing output validation (UnexpectedModelBehavior) has had
    # its tries already, and a run that hit its tool budget would only hit it again
    return isinstance(e, x.ModelAPIError | TimeoutError | ConnectionError)


def _failed(e: BaseException) -> tuple[str, str | None]:
    """agent_runs status for a run that raised: a user's Stop is `cancelled`, not an error."""
    import asyncio

    from pydantic_ai import RunCancelled

    if isinstance(e, RunCancelled | asyncio.CancelledError):
        return "cancelled", None
    return "error", f"{type(e).__name__}: {e}"[:2000]
