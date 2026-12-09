"""Run agents through the factory with deterministic models (FunctionModel / TestModel)."""

from __future__ import annotations

import zlib

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from tests.backend.agents.conftest import good

from paperpath.agents.deps import ProbeDeps
from paperpath.agents.factory.factory import AgentFactory, DbRunRecorder, StaticRouter
from paperpath.agents.factory.fixtures import load_fixture
from paperpath.agents.outputs import ProbePaperFacts
from paperpath.db.conversations import SqliteConversationStore


def _deps(factory, agent_id):
    return load_fixture(factory.specs_dir, agent_id, "default", "ProbeDeps", factory.types)


def _reader(messages, info: AgentInfo):
    """Calls get_outline, then get_page_text(2), then answers using what came back."""
    returns = [p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)]
    if not returns:
        return ModelResponse(parts=[ToolCallPart("get_outline", {})])
    if len(returns) == 1:
        return ModelResponse(parts=[ToolCallPart("get_page_text", {"page": 2})])
    page = returns[-1].content
    return ModelResponse(
        parts=[TextPart(f"From page 2: {'6 x 6 grid' in page} | wrapped: {'<tool_result' in page}")]
    )


@pytest.fixture()
def factory(db):
    f = AgentFactory(
        StaticRouter(FunctionModel(_reader), provider_id="fn"),
        recorder=DbRunRecorder(db),
        conversations=SqliteConversationStore(db),
    )
    f.load_all()
    return f


async def test_tool_roundtrip_and_untrusted_wrapping(factory, db):
    run = await factory.run("probe_tools", _deps(factory, "probe_tools"))
    assert run.output == "From page 2: True | wrapped: True"
    with db.read() as c:
        row = c.execute("SELECT agent, agent_version, role, provider_id, status FROM agent_runs").fetchone()
        trace = c.execute("SELECT trace_zlib, raw_bytes FROM agent_run_traces").fetchone()
    assert tuple(row) == ("probe_tools", 1, "reader_qa", "fn", "ok")
    assert len(zlib.decompress(trace[0])) == trace[1] and b"get_page_text" in zlib.decompress(trace[0])


async def test_tool_budget_stops_runaway_tool_loops(factory, db):
    calls = {"n": 0}

    def greedy(messages, info):
        returns = [p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)]
        if returns and "budget exhausted" in str(returns[-1].content):
            return ModelResponse(parts=[TextPart("stopping")])
        calls["n"] += 1
        return ModelResponse(parts=[ToolCallPart("get_outline", {})])

    run = await factory.run("probe_tools", _deps(factory, "probe_tools"), model=FunctionModel(greedy))
    assert run.output == "stopping"
    assert calls["n"] == 7  # 6 allowed + the one refused


async def test_structured_output_with_testmodel(factory):
    run = await factory.run(
        "probe_structured", _deps(factory, "probe_structured"), model=TestModel(call_tools=[])
    )
    assert isinstance(run.output, ProbePaperFacts)


async def test_failed_run_is_recorded(factory, db):
    def boom(messages, info):
        raise RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        await factory.run("probe_ping", ProbeDeps(), model=FunctionModel(boom))
    with db.read() as c:
        status, err = c.execute("SELECT status, error FROM agent_runs").fetchone()
    assert status == "error" and "provider down" in err


async def test_wrong_deps_type_rejected(factory):
    from paperpath.agents.deps import BaseDeps

    with pytest.raises(TypeError):
        await factory.run("probe_ping", BaseDeps())


async def test_streaming(factory):
    async def streamer(messages, info):
        for w in ["one ", "two ", "three ", "four ", "five ", "six"]:
            yield w

    chunks = []
    model = FunctionModel(stream_function=streamer)
    async with factory.run_stream("probe_stream", _deps(factory, "probe_stream"), model=model) as s:
        async for delta in s.stream_text(delta=True):
            chunks.append(delta)
    assert "".join(chunks) == "one two three four five six"


async def test_conversational_agent_persists_turns(specs, db):
    body = good(name="t_chat").replace("    output: text\n", "    output: text\n    conversation: thread\n")
    specs.write("t_chat", body)

    def echo(messages, info):
        return ModelResponse(parts=[TextPart(f"turn with {len(messages)} messages")])

    f = AgentFactory(
        StaticRouter(FunctionModel(echo)), specs_dir=specs.path, conversations=SqliteConversationStore(db)
    )
    f.load_all()
    from paperpath.agents.deps import Input

    r1 = await f.run("t_chat", ProbeDeps(input=Input(question="q1")), conversation_id="thread-1")
    r2 = await f.run("t_chat", ProbeDeps(input=Input(question="q2")), conversation_id="thread-1")
    assert r1.output == "turn with 1 messages" and r2.output == "turn with 3 messages"
    with pytest.raises(ValueError):
        await f.run("t_chat", ProbeDeps())  # needs a conversation id
