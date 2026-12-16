"""Run agents through the factory with deterministic models (FunctionModel / TestModel)."""

from __future__ import annotations

import zlib

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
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
    assert tuple(row) == (
        "probe_tools",
        factory.definition("probe_tools").meta.version,
        "reader_qa",
        "fn",
        "ok",
    )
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


def _facts(year: int) -> dict:
    return {
        "title": "A fixture paper",
        "year": year,
        "authors": [{"name": "Ada Example"}],
        "key_contributions": ["first idea", "second idea"],
    }


def _output_caller(years: list[int], seen: list[list]):
    """Answers each request with an output-tool call carrying the next year; records, per request, the
    fields the validation errors sent back to the model named."""

    def fn(messages, info: AgentInfo):
        out = info.output_tools[0].name
        errors = [
            [tuple(e["loc"]) for e in p.content]
            for m in messages
            for p in getattr(m, "parts", [])
            if p.part_kind in ("tool-return", "retry-prompt")
            and p.tool_name == out
            and isinstance(p.content, list)
        ]
        seen.append(errors)
        year = years.pop(0) if len(years) > 1 else years[0]
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, _facts(year))])

    return fn


async def test_malformed_structured_output_is_retried_then_accepted(factory, db):
    seen: list[list] = []
    model = FunctionModel(_output_caller([3000, 2017], seen))  # year 3000 breaks the schema (le=2100)
    run = await factory.run("probe_structured", _deps(factory, "probe_structured"), model=model)
    assert isinstance(run.output, ProbePaperFacts) and run.output.year == 2017
    assert seen == [[], [[("year",)]]]  # the second request carried the year's validation error back
    with db.read() as c:
        rows = c.execute("SELECT id, status, error FROM agent_runs").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [(run.run_id, "ok", None)]


async def test_structured_output_that_never_validates_fails_and_is_recorded(factory, db):
    seen: list[list] = []
    model = FunctionModel(_output_caller([3000], seen))
    with pytest.raises(UnexpectedModelBehavior):
        await factory.run("probe_structured", _deps(factory, "probe_structured"), model=model)
    retries = factory.definition("probe_structured").raw["retries"]
    assert len(seen) == retries + 1  # the spec's retry budget, then give up
    with db.read() as c:
        status, error, agent = c.execute("SELECT status, error, agent FROM agent_runs").fetchone()
    assert (status, agent) == ("error", "probe_structured")
    assert error.startswith("UnexpectedModelBehavior")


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


async def test_streaming_delivers_every_delta_and_records_the_run(factory, db):
    async def streamer(messages, info):
        for w in ["one ", "two ", "three ", "four ", "five ", "six"]:
            yield w

    chunks = []
    model = FunctionModel(stream_function=streamer)
    async with factory.run_stream("probe_stream", _deps(factory, "probe_stream"), model=model) as s:
        async for delta in s.stream_text(delta=True):
            chunks.append(delta)
    assert "".join(chunks) == "one two three four five six"
    with db.read() as c:
        rows = c.execute("SELECT agent, status, error, output_tokens FROM agent_runs").fetchall()
    assert len(rows) == 1
    agent, status, error, out_tokens = rows[0]
    assert (agent, status, error) == ("probe_stream", "ok", None)
    assert out_tokens and out_tokens > 0  # usage of the streamed answer is kept


async def test_an_error_mid_stream_is_recorded_as_a_failed_run(factory, db):
    async def dies(messages, info):
        yield "partial "
        raise RuntimeError("connection reset")

    got = []
    with pytest.raises(RuntimeError, match="connection reset"):
        async with factory.run_stream(
            "probe_stream", _deps(factory, "probe_stream"), model=FunctionModel(stream_function=dies)
        ) as s:
            async for delta in s.stream_text(delta=True):
                got.append(delta)
    with db.read() as c:
        rows = c.execute("SELECT status, error FROM agent_runs").fetchall()
    assert len(rows) == 1 and rows[0][0] == "error" and "connection reset" in rows[0][1]


def _chat_factory(specs, db, fn):
    body = good(name="t_chat").replace("    output: text\n", "    output: text\n    conversation: thread\n")
    specs.write("t_chat", body)
    f = AgentFactory(
        StaticRouter(FunctionModel(fn)),
        specs_dir=specs.path,
        conversations=SqliteConversationStore(db),
        recorder=DbRunRecorder(db),
    )
    f.load_all()
    return f


def _user_texts(messages) -> list[str]:
    return [p.content for m in messages for p in getattr(m, "parts", []) if p.part_kind == "user-prompt"]


async def test_conversation_turns_persist_per_thread_only(specs, db):
    from paperpath.agents.deps import Input

    seen: list[list[str]] = []

    def echo(messages, info):
        seen.append(_user_texts(messages))
        return ModelResponse(parts=[TextPart(f"answer {len(seen)}")])

    f = _chat_factory(specs, db, echo)
    q = lambda s: ProbeDeps(input=Input(question=s))  # noqa: E731
    await f.run("t_chat", q("a1"), conversation_id="thread-a")
    await f.run("t_chat", q("b1"), conversation_id="thread-b")
    await f.run("t_chat", q("a2"), conversation_id="thread-a")
    assert seen[1] == ["<question>b1</question>"]  # thread b never sees thread a
    assert seen[2] == ["<question>a1</question>", "<question>a2</question>"]
    with pytest.raises(ValueError):
        await f.run("t_chat", ProbeDeps())  # needs a conversation id


async def test_a_failed_turn_is_not_persisted(specs, db):
    from paperpath.agents.deps import Input

    seen: list[list[str]] = []
    fail = {"on": False}

    def maybe(messages, info):
        seen.append(_user_texts(messages))
        if fail["on"]:
            raise RuntimeError("provider down")
        return ModelResponse(parts=[TextPart("ok")])

    f = _chat_factory(specs, db, maybe)
    await f.run("t_chat", ProbeDeps(input=Input(question="q1")), conversation_id="t")
    fail["on"] = True
    with pytest.raises(RuntimeError):
        await f.run("t_chat", ProbeDeps(input=Input(question="lost")), conversation_id="t")
    fail["on"] = False
    await f.run("t_chat", ProbeDeps(input=Input(question="q2")), conversation_id="t")
    assert seen[-1] == ["<question>q1</question>", "<question>q2</question>"]  # the failed turn left no trace
    with db.read() as c:
        statuses = [r[0] for r in c.execute("SELECT status FROM agent_runs ORDER BY rowid")]
    assert statuses == ["ok", "error", "ok"]


async def test_a_follow_up_continues_the_exchange_with_the_new_message(db):
    """follow_up=(earlier messages, text): the model sees the first exchange and then the new message, and
    the run is recorded like any other."""
    seen: list[list[str]] = []

    def model(messages, info: AgentInfo):
        texts = [str(getattr(p, "content", "")) for m in messages for p in getattr(m, "parts", [])]
        seen.append(texts)
        return ModelResponse(
            parts=[TextPart("I'll search for that." if len(seen) == 1 else '{"papers": []}')]
        )

    f = AgentFactory(StaticRouter(FunctionModel(model), provider_id="fn"), recorder=DbRunRecorder(db))
    f.load_all()
    deps = load_fixture(f.specs_dir, "path_web_scout", "default", "PathBuildDeps", f.types)
    first = await f.run("path_web_scout", deps)
    second = await f.run(
        "path_web_scout", deps, follow_up=(first.result.all_messages(), "Go ahead: search now.")
    )
    assert second.output == '{"papers": []}'
    later = seen[1]
    assert any("region-based object detection" in t for t in later)  # the first request is still there
    assert "I'll search for that." in later and later[-1] == "Go ahead: search now."  # then the nudge, last
    with db.read() as c:
        assert c.execute("SELECT count(*) FROM agent_runs WHERE agent = 'path_web_scout'").fetchone()[0] == 2


def _flaky(error, answer="ok"):
    """A model that raises `error` on its first call, then answers."""
    calls = {"n": 0}

    def model(messages, info: AgentInfo):
        calls["n"] += 1
        if calls["n"] == 1:
            raise error
        return ModelResponse(parts=[TextPart(answer)])

    return model, calls


async def test_a_provider_hiccup_gets_one_more_try_a_bad_key_does_not(db, monkeypatch):
    from pydantic_ai import exceptions as x

    from paperpath.agents.factory import factory as fac

    monkeypatch.setattr(fac, "RETRY_PAUSE_S", 0)

    def make(model):
        f = AgentFactory(StaticRouter(FunctionModel(model), provider_id="fn"), recorder=DbRunRecorder(db))
        f.load_all()
        return f, load_fixture(f.specs_dir, "path_web_scout", "default", "PathBuildDeps", f.types)

    # seen live: DeepSeek sent a body with no id, choices or model
    model, calls = _flaky(
        x.ModelInvalidResponseError("deepseek-flash", "4 validation errors for ChatCompletion")
    )
    f, deps = make(model)
    assert (await f.run("path_web_scout", deps)).output == "ok" and calls["n"] == 2

    model, calls = _flaky(x.ModelAuthenticationError("deepseek-flash", "invalid api key"))
    f, deps = make(model)
    with pytest.raises(x.ModelAuthenticationError):
        await f.run("path_web_scout", deps)
    assert calls["n"] == 1  # a bad key won't fix itself
    with db.read() as c:
        assert (
            c.execute("SELECT status FROM agent_runs ORDER BY created_at DESC LIMIT 1").fetchone()[0]
            == "error"
        )


async def test_no_second_try_once_part_of_an_answer_has_streamed(db, monkeypatch):
    """A retry after text reached the screen would show the answer twice."""
    from pydantic_ai import exceptions as x
    from pydantic_ai.models.function import DeltaToolCalls  # noqa: F401  (stream API present)

    from paperpath.agents.factory import factory as fac

    monkeypatch.setattr(fac, "RETRY_PAUSE_S", 0)
    calls = {"n": 0}

    async def stream(messages, info: AgentInfo):
        calls["n"] += 1
        yield "The answer begins"
        raise x.ModelInvalidResponseError("m", "cut off mid-stream")

    f = AgentFactory(
        StaticRouter(FunctionModel(stream_function=stream), provider_id="fn"), recorder=DbRunRecorder(db)
    )
    f.load_all()
    deps = load_fixture(f.specs_dir, "path_web_scout", "default", "PathBuildDeps", f.types)
    shown: list[str] = []

    async def on_events(ctx, events):
        async for ev in events:
            shown.append(type(ev).__name__)

    with pytest.raises(x.ModelInvalidResponseError):
        await f.run("path_web_scout", deps, event_stream_handler=on_events)
    assert shown and calls["n"] == 1
