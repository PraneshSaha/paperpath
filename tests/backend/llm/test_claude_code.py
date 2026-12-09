"""ClaudeCodeModel against a fake claude-agent-sdk `query` (no CLI, no network)."""

from __future__ import annotations

import json

import claude_agent_sdk as sdk
import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.test import TestModel

from paperpath.agents.factory.factory import AgentFactory, StaticRouter
from paperpath.agents.factory.fixtures import load_fixture
from paperpath.llm.claude_code import ClaudeCodeModel, render_history


class FakeCLI:
    """Records options; calls bridged tools as a script says; returns a ResultMessage."""

    def __init__(self, tool_script=(), structured=None, text="done", is_error=False):
        self.tool_script, self.structured, self.text, self.is_error = (
            list(tool_script),
            structured,
            text,
            is_error,
        )
        self.options = None
        self.prompt = None
        self.tool_results: list[dict] = []

    def install(self, monkeypatch):
        monkeypatch.setattr(sdk, "create_sdk_mcp_server", lambda name, tools: {"name": name, "tools": tools})
        monkeypatch.setattr(sdk, "query", self.query)

    async def query(self, *, prompt, options):
        self.options, self.prompt = options, prompt
        tools = {t.name: t for t in (options.mcp_servers.get("paperpath") or {}).get("tools", [])}
        for name, args in self.tool_script:
            self.tool_results.append(await tools[name].handler(args))
        yield sdk.AssistantMessage(content=[sdk.TextBlock(text=self.text)], model="claude-test")
        yield sdk.ResultMessage(
            subtype="error_during_execution" if self.is_error else "success",
            duration_ms=5,
            duration_api_ms=4,
            is_error=self.is_error,
            num_turns=1,
            session_id="sess-1",
            total_cost_usd=0.001,
            usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100},
            result=self.text,
            structured_output=self.structured,
        )


@pytest.fixture
def factory(tmp_path):
    f = AgentFactory(StaticRouter(TestModel()))
    f.load_all()
    return f


def _model(tmp_path):
    return ClaudeCodeModel(cwd=tmp_path)


async def test_lockdown_options(factory, tmp_path, monkeypatch):
    cli = FakeCLI(text="pineapple")
    cli.install(monkeypatch)
    from paperpath.agents.deps import Input, ProbeDeps

    run = await factory.run(
        "probe_ping", ProbeDeps(input=Input(question="pineapple")), model=_model(tmp_path)
    )
    assert run.output == "pineapple"
    o = cli.options
    assert (
        o.tools == [] and o.setting_sources == [] and o.strict_mcp_config and o.permission_mode == "dontAsk"
    )
    assert o.allowed_tools == [] and o.mcp_servers == {} and o.output_format is None
    assert o.cwd == str(tmp_path) and "Repeat that word" in o.system_prompt
    assert cli.prompt == "<question>pineapple</question>"
    assert run.result.usage.input_tokens == 110 and run.result.usage.cache_read_tokens == 100


async def test_tool_bridge_and_native_output(factory, tmp_path, monkeypatch):
    out = {
        "title": "GridPool",
        "year": 2016,
        "authors": [{"name": "Mira Okafor"}],
        "key_contributions": ["x", "y"],
    }
    cli = FakeCLI(
        tool_script=[("get_page_text", {"page": 1}), ("get_page_text", {"page": "nope"})], structured=out
    )
    cli.install(monkeypatch)
    deps = load_fixture(factory.specs_dir, "probe_structured", "default", "ProbeDeps", factory.types)
    run = await factory.run("probe_structured", deps, model=_model(tmp_path))
    assert run.output.year == 2016
    assert cli.options.output_format["type"] == "json_schema"
    assert "mcp__paperpath__get_page_text" in cli.options.allowed_tools
    ok, bad = cli.tool_results
    assert not ok["is_error"] and ok["content"][0]["text"].startswith('<tool_result tool="get_page_text">')
    assert bad["is_error"]  # invalid args → retry text back to Claude, not a crash
    kinds = [p.part_kind for m in run.result.all_messages() for p in m.parts]
    assert kinds.count("builtin-tool-call") == 2 and kinds.count("builtin-tool-return") == 2


async def test_cli_error_raises(factory, tmp_path, monkeypatch):
    FakeCLI(is_error=True, text="boom").install(monkeypatch)
    from paperpath.agents.deps import Input, ProbeDeps

    with pytest.raises(Exception, match="claude CLI error"):
        await factory.run("probe_ping", ProbeDeps(input=Input(question="x")), model=_model(tmp_path))


def test_render_history_replay():
    msgs = [
        ModelRequest(parts=[UserPromptPart("first q")]),
        ModelResponse(parts=[TextPart("first a")]),
        ModelRequest(parts=[UserPromptPart("second q")]),
    ]
    s = render_history(msgs)
    assert s.index("first q") < s.index("first a") < s.index("second q") and "last <user> turn" in s
    assert render_history(msgs[:1]) == "first q"
    json.dumps(s)


async def test_streaming_text_deltas(factory, tmp_path, monkeypatch):
    cli = FakeCLI(text="Sharing one map is fast.")

    async def query(*, prompt, options):
        cli.options = options
        yield sdk.StreamEvent(uuid="u", session_id="s", event={"type": "message_start"})
        for chunk in ("Sharing one ", "map is fast."):
            yield sdk.StreamEvent(
                uuid="u",
                session_id="s",
                event={
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": chunk},
                },
            )
        async for m in FakeCLI.query(cli, prompt=prompt, options=options):
            yield m

    cli.install(monkeypatch)
    monkeypatch.setattr(sdk, "query", query)
    deps = load_fixture(factory.specs_dir, "probe_stream", "default", "ProbeDeps", factory.types)
    chunks = []
    async with factory.run_stream("probe_stream", deps, model=_model(tmp_path)) as stream:
        async for t in stream.stream_text(delta=True, debounce_by=None):
            chunks.append(t)
    assert cli.options.include_partial_messages
    assert "".join(chunks) == "Sharing one map is fast." and len(chunks) >= 2
