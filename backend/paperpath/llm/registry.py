"""Providers + role routing → pydantic-ai Model (PLAN §3.1).

Four kinds:
* `api`        any pydantic-ai provider (anthropic, openai, xai, google, …) — generic, no per-vendor code
* `ollama`     local models via Ollama's OpenAI-compatible endpoint
* `codex`      ChatGPT/Codex subscription via pydantic-ai's OpenAICodexModel (reads ~/.codex/auth.json, never writes)
* `claude_code` Claude subscription via our ClaudeCodeModel (llm/claude_code.py)

Secrets live in the OS keyring (services/secrets.py); the DB stores only `secret_ref`.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import sqlite3
import tomllib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_ai.models import Model
from pydantic_ai.providers import infer_provider_class

from paperpath.services import secrets

ProviderKind = Literal["claude_code", "codex", "api", "ollama"]
DEFAULT_ROLE = "default"
ROLES = (
    "default",
    "path_builder",
    "path_topic",
    "path_concepts",
    "path_pedagogy",
    "reader_qa",
    "quiz",
    "grader",
    "impl",
    "socratic",
    "research",
)
# a role left unset goes to its parent, then to the default provider. The path builder's model steps
# can each have their own model; unset, they all use the Path builder's.
PARENT_ROLE = {"path_topic": "path_builder", "path_concepts": "path_builder", "path_pedagogy": "path_builder"}


def routed_id(routing: dict[str, str], role: str) -> str | None:
    """The provider id routed to a role, through its parent (None: the default provider)."""
    return routing.get(role) or (routing.get(PARENT_ROLE[role]) if role in PARENT_ROLE else None)


OLLAMA_DEFAULT_URL = "http://localhost:11434"

# pydantic-ai provider ids that are not "bring your own API key" chat providers
_NOT_API_KEY = {
    "openai-codex",
    "openai-chatgpt",
    "github-copilot",
    "gateway",
    "sentence-transformers",
    "voyageai",
    "elevenlabs",
    "openai-decisions",
    "google-decisions",
    "ollama",
    "litellm",
    "vllm",
    "bedrock",
    "bedrock-mantle",
    "google-cloud",
    "azure",
    "azure-responses",
    "openai-chat",
    "openai-responses",
}


class ProviderError(RuntimeError):
    pass


# Kinds that drive a consumer subscription login (claude.ai via the Claude Code CLI; ChatGPT via Codex).
# Anthropic's Agent SDK docs say third-party products may not offer claude.ai login without approval, and
# its Consumer Terms allow automated access only via an API key. OpenAI's position on ChatGPT-login reuse is
# unverified. So these stay available but are never the default and always carry this warning.
SUBSCRIPTION_KINDS = frozenset({"claude_code", "codex"})
TERMS_WARNING = {
    "claude_code": (
        "Uses your Claude subscription (claude.ai login) through the Claude Code CLI. Anthropic does not allow "
        "third-party apps to use claude.ai login without its approval, and its Consumer Terms permit automated "
        "access only with an API key. PaperPath has no such approval: use this at your own risk, for personal "
        "experiments. An Anthropic API key is the supported way."
    ),
    "codex": (
        "Uses your ChatGPT login through the Codex CLI. OpenAI's terms on third-party apps reusing that login "
        "have not been checked, and PaperPath has no approval from OpenAI: use this at your own risk. An OpenAI "
        "API key is the supported way."
    ),
}
TERMS_URL = "https://code.claude.com/docs/en/agent-sdk/overview"


class ProviderConfig(BaseModel):
    id: str = Field(default_factory=lambda: f"pv-{uuid.uuid4().hex[:10]}")
    kind: ProviderKind
    provider: str | None = None  # kind=api: pydantic-ai provider id
    name: str
    model: str | None = None
    base_url: str | None = None
    secret_ref: str | None = None
    capabilities: dict[str, Any] = {}
    is_default: bool = False

    @model_validator(mode="after")
    def _check(self) -> ProviderConfig:
        if self.kind == "api":
            if not self.provider:
                raise ValueError(
                    "kind=api needs `provider` (a pydantic-ai provider id, e.g. anthropic, openai, xai)"
                )
            if not self.model:
                raise ValueError("kind=api needs `model`")
        if self.kind == "ollama" and not self.model:
            raise ValueError("kind=ollama needs `model` (e.g. qwen3:1.7b)")
        return self


# ---- pydantic-ai provider catalogue (generated from the installed pydantic-ai, not hand-listed) ----
@dataclass(frozen=True)
class ApiProviderInfo:
    id: str
    installed: bool
    install_hint: str | None


@cache
def api_provider_catalogue() -> tuple[ApiProviderInfo, ...]:
    src = inspect.getsource(infer_provider_class)
    names: list[str] = []
    for case in re.findall(r"case (['\"][^:]+):", src):
        for n in re.findall(r"['\"]([a-z0-9_-]+)['\"]", case):
            if n not in names and n not in _NOT_API_KEY:
                names.append(n)
    out = []
    for n in names:
        try:
            infer_provider_class(n)
            out.append(ApiProviderInfo(n, True, None))
        except ImportError as e:
            hint = re.search(r"pydantic-ai-slim\[([a-z0-9_-]+)\]", str(e))
            out.append(
                ApiProviderInfo(n, False, f'uv add "pydantic-ai-slim[{hint.group(1) if hint else n}]"')
            )
        except Exception:
            continue
    return tuple(sorted(out, key=lambda p: (not p.installed, p.id)))


# ---- building models --------------------------------------------------------------------------
def codex_auth_path() -> Path:
    return Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "auth.json"


def codex_login_status() -> dict[str, Any]:
    """Which way the Codex CLI is logged in. Reads only non-secret fields of auth.json.

    pydantic-ai's OpenAICodexModel needs a ChatGPT-account login (OAuth `tokens`); an API-key login
    (`codex login --api-key`) is not a subscription and cannot drive it.
    """
    p = codex_auth_path()
    if not p.exists():
        return {
            "logged_in": False,
            "mode": None,
            "usable": False,
            "hint": "Run `codex login` and sign in with your ChatGPT account.",
        }
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {
            "logged_in": False,
            "mode": None,
            "usable": False,
            "hint": "~/.codex/auth.json is unreadable.",
        }
    has_tokens = isinstance(data.get("tokens"), dict)
    mode = "chatgpt" if has_tokens else ("apikey" if "OPENAI_API_KEY" in data else str(data.get("auth_mode")))
    hint = None
    if not has_tokens:
        hint = (
            "Codex is logged in with an API key, not a ChatGPT account, so there is no subscription to use. "
            "Run `codex logout && codex login` and choose ChatGPT, or add an OpenAI API-key provider instead."
        )
    return {"logged_in": True, "mode": mode, "usable": has_tokens, "hint": hint}


def codex_default_model() -> str | None:
    cfg = codex_auth_path().with_name("config.toml")
    try:
        model = tomllib.loads(cfg.read_text()).get("model")
        return model if isinstance(model, str) else None
    except (OSError, tomllib.TOMLDecodeError):
        return None


DEV_TEST_PROVIDER = "test"  # dev-only fake (pydantic-ai TestModel) for UI and e2e tests


def dev_mode() -> bool:
    from paperpath.config import get_settings

    return get_settings().dev


_FLAKED: set[str] = set()  # dev scenario hook state: "flaky" topics fail once per process


def _dev_fake_model(name: str) -> Model:
    """Dev-only stand-in that answers the provider-test probes correctly, so the UI's full-capability
    path can be exercised in e2e and scenario runs without a real key. Never available outside dev mode.

    For the reader Q&A agent it behaves like a small tutor: it attaches one section chip through
    `cite_reading`, then streams a Markdown answer (with math) word by word. A question containing
    "slowly" streams at ~4 words/s so Stop can be tested. A path build whose topic says "flaky" fails its
    pedagogy pass once, so failure and resume can be shown.
    """
    import asyncio
    import re

    from pydantic_ai.messages import (
        ModelMessage,
        ModelRequest,
        ModelResponse,
        RetryPromptPart,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    facts = {
        "title": "GridPool: Shared-Feature Region Pooling for Fast Object Detection",
        "year": 2016,
        "authors": [{"name": "Dev Fake"}],
        "key_contributions": ["fixed-size pooling over regions", "features shared across proposals"],
    }

    def last_user_text(messages: list[ModelMessage]) -> str:
        for m in reversed(messages):
            if isinstance(m, ModelRequest):
                for part in m.parts:
                    if isinstance(part, UserPromptPart):
                        c = part.content
                        return c if isinstance(c, str) else " ".join(x for x in c if isinstance(x, str))
        return ""

    def since_user(messages: list[ModelMessage]) -> list[Any]:
        out: list[Any] = []
        for m in reversed(messages):
            if isinstance(m, ModelRequest) and any(isinstance(p, UserPromptPart) for p in m.parts):
                break
            out.extend(m.parts)
        return out

    def qa_plan(messages: list[ModelMessage], info: AgentInfo) -> tuple[str, Any]:
        """('tool', args) to call cite_reading, or ('text', answer)."""
        recent = since_user(messages)
        cited = any(
            isinstance(p, ToolReturnPart | RetryPromptPart) and getattr(p, "tool_name", "") == "cite_reading"
            for p in recent
        )
        user = last_user_text(messages)
        if not cited:
            # "concept: <name>" in the question cites that concept (so Ask's concept chip can be tested)
            m = re.search(r"concept:\s*([^?<.]+)", user)
            if m:
                return "tool", {
                    "kind": "concept",
                    "target": m.group(1).strip(),
                    "reason": "the idea asked about",
                }
            return "tool", {"kind": "section", "target": "1", "reason": "where the idea is introduced"}
        q = re.findall(r"<question>(.*?)</question>", user, re.S)
        passage = re.findall(r"<passage[^>]*>(.*?)</passage>", user, re.S)
        question = (q[-1].strip() if q else "").replace("&#x27;", "'")
        quote = " ".join(passage[-1].split()[:8]) if passage else ""
        n_prev = sum(
            isinstance(m, ModelResponse) and any(isinstance(p, TextPart) for p in m.parts) for m in messages
        )
        lines = [f"**Dev answer {n_prev + 1}.** You asked: _{question or 'explain this'}_."]
        if quote:
            lines.append(f"The passage starting “{quote}…” is about pooling each region into a fixed grid.")
        lines.append(
            "Each region is split into $7 \\times 7$ cells and each cell is max-pooled, so every region gives "
            "the same output size:\n\n$$y_{ij} = \\max_{(u,v) \\in \\text{cell}_{ij}} x_{uv}$$"
        )
        lines.append(
            "- Shared features: one backbone pass per image.\n- Fixed output: any region size works."
        )
        # a pass review (M14 §14.1.8): paragraphs about an answer start with its marker
        ns = re.findall(r'<answer n="(\d+)">', user)
        if ns:
            about = re.match(r'<reply_about n="(\d+|pass)"/>\n', user)  # a linked reply (M14b)
            if about:
                mark = "[[pass]]" if about.group(1) == "pass" else f"[[A{about.group(1)}]]"
                lines.append(
                    f"{mark} On the answer you linked: fair push; check it against the method section."
                )
            lines.append(f"[[A{ns[0]}]] This answer holds up against the paper; what would change it?")
            if len(ns) > 1:
                lines.append(
                    f"[[A{ns[1]}]] Where in the paper does this come from? Look again at the method section."
                )
            lines.append("[[pass]] Across the pass, think about what the authors compare against.")
            if "<scorecard" in user:
                lines.append("Your scorecard is above; start with the lowest score.")
        if "slowly" in question.lower():
            lines.append(" ".join(["Still going."] * 20))
        return "text", "\n\n".join(lines)

    def _flaky_once(messages: list[ModelMessage]) -> bool:
        """Scenario hook: a pedagogy pass for a topic saying "flaky" fails the first time only."""
        reqs = [m for m in messages if isinstance(m, ModelRequest)]
        text = " ".join(
            [str(m.instructions or "") for m in reqs]
            + [str(getattr(part, "content", "")) for m in reqs for part in m.parts]
        ).lower()
        if "flaky" not in text or "flaky" in _FLAKED:
            return False
        _FLAKED.add("flaky")
        return True

    def structured_answer(messages: list[ModelMessage], info: AgentInfo) -> dict[str, Any]:
        """Scripted output for the path-builder agents (by schema title); the probe facts otherwise."""
        from paperpath.llm.dev_fakes import structured

        if info.output_tools:
            schema = info.output_tools[0].parameters_json_schema
        else:
            oo = info.model_request_parameters.output_object
            schema = oo.json_schema if oo is not None else {}
        title = schema.get("title")
        if title == "PathPlan" and _flaky_once(messages):
            raise RuntimeError("the dev model dropped the connection (scripted: topic says 'flaky')")
        text = last_user_text(messages)
        if title and title.startswith("Impl"):  # the exercise level and hint number live in the instructions
            reqs = [m for m in messages if isinstance(m, ModelRequest)]
            text = " ".join(str(m.instructions or "") for m in reqs) + "\n" + text
        return structured(title, text) or facts

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if any(t.name == "search_papers" for t in info.function_tools) and not any(
            isinstance(p, ToolReturnPart) and p.tool_name == "search_papers" for p in since_user(messages)
        ):  # the topic step searches once before answering, as a real model would
            from paperpath.llm.dev_fakes import topic

            return ModelResponse(
                parts=[
                    ToolCallPart("search_papers", {"query": topic(last_user_text(messages))["core_query"]})
                ]
            )
        if info.output_tools:
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, structured_answer(messages, info))]
            )
        if info.model_request_parameters.output_object is not None:
            return ModelResponse(parts=[TextPart(json.dumps(structured_answer(messages, info)))])
        if any(t.name == "cite_reading" for t in info.function_tools):
            kind, val = qa_plan(messages, info)
            if kind == "tool":
                return ModelResponse(parts=[ToolCallPart("cite_reading", val)])
            return ModelResponse(parts=[TextPart(val)])
        if (s := socratic(messages)) is not None:
            return ModelResponse(parts=[TextPart(s)])
        if (rr := research(messages, info)) is not None:
            return rr
        reqs = [m for m in messages if isinstance(m, ModelRequest)]
        if reqs and "Search the web for the research papers" in str(reqs[-1].instructions or ""):
            from paperpath.llm.dev_fakes import web_scout  # the web step answers in text

            return ModelResponse(parts=[TextPart(json.dumps(web_scout(last_user_text(messages))))])
        return ModelResponse(parts=[TextPart("pineapple")])

    def socratic(messages: list[ModelMessage]) -> str | None:
        """The Socratic opponent (its instructions name the role)."""
        from paperpath.llm.dev_fakes import socratic_turn

        reqs = [m for m in messages if isinstance(m, ModelRequest)]
        ins = str(reqs[-1].instructions or "") if reqs else ""
        if "Socratic opponent" not in ins:
            return None
        return socratic_turn(ins, last_user_text(messages))

    def research(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse | None:
        """A discussion agent or its summary (M10), keyed on the spec's marker, ahead of the search and
        cite branches. "use the journal" makes one journal_entries call first."""
        from paperpath.llm import dev_fakes as df

        reqs = [m for m in messages if isinstance(m, ModelRequest)]
        ins = str(reqs[-1].instructions or "") if reqs else ""
        user = last_user_text(messages)
        if df.SUMMARY_MARKER in ins:
            return ModelResponse(parts=[TextPart(df.discussion_summary(ins, user))])
        if df.FINDING_MARKER in ins:
            return ModelResponse(parts=[TextPart(df.finding_draft(user))])
        if df.RESEARCH_MARKER not in ins:
            return None
        got = [
            p
            for p in since_user(messages)
            if isinstance(p, ToolReturnPart) and p.tool_name == "journal_entries"
        ]
        if (
            not got
            and "use the journal" in user.lower()
            and any(t.name == "journal_entries" for t in info.function_tools)
        ):
            return ModelResponse(
                parts=[ToolCallPart("journal_entries", {"since": "2000-01-01", "until": "2100-01-01"})]
            )
        return ModelResponse(
            parts=[TextPart(df.research_turn(ins, user, str(got[-1].content) if got else None))]
        )

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        if (rr := research(messages, info)) is not None:
            for part in rr.parts:
                if isinstance(part, ToolCallPart):
                    yield {0: DeltaToolCall(name=part.tool_name, json_args=json.dumps(part.args))}
                    return
            text = "".join(p.content for p in rr.parts if isinstance(p, TextPart))
            delay = 0.2 if "Still thinking." in text else 0.01  # "slowly": time to press Stop
            for word in re.split(r"(?<= )", text):
                await asyncio.sleep(delay)
                yield word
            return
        if (sv := socratic(messages)) is not None:
            turns = re.findall(r'<turn speaker="Learner">(.*?)</turn>', last_user_text(messages), re.S)
            last = turns[-1] if turns else last_user_text(messages)
            delay = (
                0.25 if "slowly" in last else 0.02
            )  # "slowly" in the newest learner turn: time to press Stop
            for word in re.split(r"(?<= )", sv):
                await asyncio.sleep(delay)
                yield word
            return
        if any(t.name == "cite_reading" for t in info.function_tools):
            kind, val = qa_plan(messages, info)
            if kind == "tool":
                yield {0: DeltaToolCall(name="cite_reading", json_args=json.dumps(val))}
                return
            delay = 0.25 if "Still going." in val else 0.03
            for word in re.split(r"(?<= )", val):
                await asyncio.sleep(delay)
                yield word
            return
        r = respond(messages, info)
        for part in r.parts:
            if isinstance(part, TextPart):
                yield part.content

    if name.endswith("no-web"):  # dev hook: a fake provider without a web search (scenario runs)
        from pydantic_ai.profiles import ModelProfile

        return FunctionModel(
            respond,
            stream_function=stream,
            model_name=name,
            profile=ModelProfile(supported_native_tools=frozenset()),
        )
    return FunctionModel(respond, stream_function=stream, model_name=name)


def build_model(cfg: ProviderConfig) -> Model:
    if cfg.kind == "api" and cfg.provider == DEV_TEST_PROVIDER:
        if not dev_mode():
            raise ProviderError("the `test` provider exists only in dev mode (PAPERPATH_DEV=1)")
        return _dev_fake_model(cfg.model or "test")
    if cfg.kind == "api":
        assert cfg.provider and cfg.model
        try:
            cls = infer_provider_class(cfg.provider)
        except ImportError as e:
            raise ProviderError(f"{cfg.provider}: SDK not installed ({e})") from e
        except ValueError as e:
            raise ProviderError(f"unknown pydantic-ai provider {cfg.provider!r}") from e
        key = secrets.get_secret(cfg.secret_ref) if cfg.secret_ref else None
        if not key:
            raise ProviderError(f"{cfg.name}: no API key stored; add it in Preferences → Providers")
        kwargs: dict[str, Any] = {"api_key": key}
        if cfg.base_url:
            kwargs["base_url"] = cfg.base_url
        provider = cls(**kwargs)
        if cfg.provider == "deepseek":
            # infer_model gives DeepSeek a plain OpenAIChatModel, which can't send DeepSeek's server-side web tools
            from pydantic_ai.models.deepseek import DeepSeekChatModel

            return DeepSeekChatModel(cfg.model, provider=provider)
        from pydantic_ai.models import infer_model

        return infer_model(f"{cfg.provider}:{cfg.model}", provider_factory=lambda _name: provider)
    if cfg.kind == "ollama":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.ollama import OllamaProvider

        base = (cfg.base_url or OLLAMA_DEFAULT_URL).rstrip("/")
        assert cfg.model
        return OpenAIChatModel(cfg.model, provider=OllamaProvider(base_url=f"{base}/v1"))
    if cfg.kind == "codex":
        status = codex_login_status()
        if not status["usable"]:
            raise ProviderError(f"Codex: {status['hint']}")
        from pydantic_ai.models.openai_codex import OpenAICodexModel

        model = cfg.model or codex_default_model()
        if not model:
            raise ProviderError("Codex: set a model name (none in ~/.codex/config.toml)")
        return OpenAICodexModel(model)
    if cfg.kind == "claude_code":
        from paperpath.llm.claude_code import ClaudeCodeModel

        return ClaudeCodeModel(model_name=cfg.model)
    raise ProviderError(f"unknown provider kind {cfg.kind}")


# ---- persistence ------------------------------------------------------------------------------
def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row_to_cfg(r: sqlite3.Row) -> ProviderConfig:
    return ProviderConfig(
        id=r["id"],
        kind=r["kind"],
        provider=r["provider"],
        name=r["name"],
        model=r["model"],
        base_url=r["base_url"],
        secret_ref=r["secret_ref"],
        capabilities=json.loads(r["capabilities_json"] or "{}"),
        # rows saved before the subscription rule may still be flagged; they are never the default
        is_default=bool(r["is_default"]) and r["kind"] not in SUBSCRIPTION_KINDS,
    )


def list_providers(c: sqlite3.Connection) -> list[ProviderConfig]:
    return [_row_to_cfg(r) for r in c.execute("SELECT * FROM providers ORDER BY is_default DESC, name")]


def get_provider(c: sqlite3.Connection, provider_id: str) -> ProviderConfig | None:
    r = c.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
    return _row_to_cfg(r) if r else None


def upsert_provider(c: sqlite3.Connection, cfg: ProviderConfig) -> ProviderConfig:
    """Caller owns the transaction. Making one provider default clears the others.

    The first API-key or Ollama provider becomes the default automatically. Subscription kinds never do and
    can't be made default (see SUBSCRIPTION_KINDS); route individual roles to them instead.
    """
    if cfg.kind in SUBSCRIPTION_KINDS:
        cfg = cfg.model_copy(update={"is_default": False})  # also demotes rows saved before this rule
    elif (
        cfg.is_default
        or not c.execute("SELECT 1 FROM providers WHERE id != ? AND is_default = 1", (cfg.id,)).fetchone()
    ):
        c.execute("UPDATE providers SET is_default = 0 WHERE id != ?", (cfg.id,))
        cfg = cfg.model_copy(update={"is_default": True})
    now = _now()
    c.execute(
        "INSERT INTO providers(id, kind, provider, name, model, base_url, secret_ref, capabilities_json, is_default, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, "
        "provider=excluded.provider, name=excluded.name, model=excluded.model, base_url=excluded.base_url, "
        "secret_ref=excluded.secret_ref, capabilities_json=excluded.capabilities_json, "
        "is_default=excluded.is_default, updated_at=excluded.updated_at",
        (
            cfg.id,
            cfg.kind,
            cfg.provider,
            cfg.name,
            cfg.model,
            cfg.base_url,
            cfg.secret_ref,
            json.dumps(cfg.capabilities),
            int(cfg.is_default),
            now,
            now,
        ),
    )
    return cfg


def delete_provider(c: sqlite3.Connection, provider_id: str) -> None:
    cfg = get_provider(c, provider_id)
    from paperpath.services import prefs

    c.execute("DELETE FROM providers WHERE id = ?", (provider_id,))  # role_routing rows cascade
    if prefs.get_pref(c, "path_web_search_provider") == provider_id:
        prefs.put_pref(c, "path_web_search_provider", None)  # "Search with" goes back to Automatic
    if cfg and cfg.is_default:
        nxt = c.execute(
            "SELECT id FROM providers WHERE kind NOT IN ('claude_code', 'codex') ORDER BY created_at LIMIT 1"
        ).fetchone()
        if nxt:
            c.execute("UPDATE providers SET is_default = 1 WHERE id = ?", (nxt[0],))
    if cfg and cfg.secret_ref:
        secrets.delete_secret(cfg.secret_ref)


def get_routing(c: sqlite3.Connection) -> dict[str, str]:
    return {r[0]: r[1] for r in c.execute("SELECT role, provider_id FROM role_routing")}


def set_routing(c: sqlite3.Connection, routing: dict[str, str | None]) -> None:
    for role, pid in routing.items():
        if role not in ROLES:
            raise ProviderError(f"unknown role {role!r}; roles: {', '.join(ROLES)}")
        if pid is None:
            c.execute("DELETE FROM role_routing WHERE role = ?", (role,))
        else:
            if get_provider(c, pid) is None:
                raise ProviderError(f"unknown provider {pid!r}")
            c.execute(
                "INSERT INTO role_routing(role, provider_id) VALUES (?,?) "
                "ON CONFLICT(role) DO UPDATE SET provider_id = excluded.provider_id",
                (role, pid),
            )


# ---- routing ----------------------------------------------------------------------------------
def supports_web_search(cfg: ProviderConfig, model: Model) -> bool:
    """True when the model runs a provider-side web search (pydantic-ai's native WebSearchTool).

    API-key providers only: Anthropic, OpenAI (Responses), Google, Groq, xAI, DeepSeek's `deepseek-flash`, …
    as pydantic-ai's model profile reports. Ollama has none, and the subscription kinds are left out: their
    built-in tools stay switched off (claude_code.py).
    """
    if cfg.kind != "api":
        return False
    from pydantic_ai.native_tools import WebSearchTool

    return WebSearchTool in (model.profile.get("supported_native_tools") or ())


@dataclass(frozen=True)
class WebSearchInfo:
    """Who runs the path builder's web search, if anyone.

    `provider`/`model`/`provider_id` name the provider that searches. It is the routed one when that can
    search, else (`fallback`) another provider you added that can. `routed` names the routed provider.
    """

    available: bool
    provider: str  # display name of the provider that searches (or the routed one, when none can)
    model: str
    provider_id: str = ""
    fallback: bool = False  # a provider other than the routed one searches
    routed: str = ""  # "name (model)" of the provider routed to the role
    chosen: bool = False  # it searches because you picked it under "Search with"


class DbModelRouter:
    """role → (provider_id, Model). Reads routing on every call, so changes apply without a restart."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._cache: dict[tuple[str, str], Model] = {}

    def resolve(self, role: str) -> ProviderConfig:
        with self.db.read() as c:
            pid = routed_id(get_routing(c), role)
            cfg = get_provider(c, pid) if pid else None
            if cfg is None:
                r = c.execute(
                    "SELECT * FROM providers WHERE is_default = 1 AND kind NOT IN ('claude_code', 'codex')"
                ).fetchone()
                cfg = _row_to_cfg(r) if r else None
        if cfg is None:
            raise ProviderError("no AI provider configured: add one in Preferences → Providers")
        return cfg

    def for_role(self, role: str) -> tuple[str, Model]:
        cfg = self.resolve(role)
        return cfg.id, self._model(cfg)

    def _model(self, cfg: ProviderConfig) -> Model:
        key = (cfg.id, cfg.model_dump_json())
        if key not in self._cache:
            self._cache[key] = build_model(cfg)
        return self._cache[key]

    def model_for(self, provider_id: str) -> Model:
        with self.db.read() as c:
            cfg = get_provider(c, provider_id)
        if cfg is None:
            raise ProviderError(f"provider {provider_id} no longer exists")
        return self._model(cfg)

    def web_search_candidates(self) -> list[ProviderConfig]:
        """Every provider you added that has its own web search: default first, then in the order added."""
        with self.db.read() as c:
            rows = c.execute(
                "SELECT * FROM providers WHERE kind = 'api' ORDER BY is_default DESC, created_at"
            ).fetchall()
        out = []
        for r in rows:
            cfg = _row_to_cfg(r)
            try:
                m = self._model(cfg)
            except ProviderError:  # no key stored, SDK missing: not a candidate
                continue
            if supports_web_search(cfg, m):
                out.append(cfg)
        return out

    def web_search(self, role: str) -> WebSearchInfo:
        """Who runs the web search for `role` (no network call).

        The provider chosen under Preferences → Data sources → "Search with", if it can still search.
        Otherwise (Automatic): the routed provider when it has its own web search, else the first other
        provider you added that has one, default first. API-key providers only (see supports_web_search).
        """
        from paperpath.services import prefs

        try:
            routed = self.resolve(role)
            routed_model = self._model(routed)
        except ProviderError:
            return WebSearchInfo(False, "", "")
        label = f"{routed.name} ({routed.model})" if routed.model else routed.name
        with self.db.read() as c:
            chosen = prefs.get_pref(c, "path_web_search_provider")
        candidates = self.web_search_candidates()
        pick = next((cfg for cfg in candidates if cfg.id == chosen), None)
        picked = pick is not None
        if pick is None and supports_web_search(routed, routed_model):
            pick = routed
        if pick is None and candidates:
            pick = candidates[0]
        if pick is None:
            return WebSearchInfo(False, routed.name, routed.model or "", "", False, label)
        return WebSearchInfo(True, pick.name, pick.model or "", pick.id, pick.id != routed.id, label, picked)

    def invalidate(self) -> None:
        self._cache.clear()
