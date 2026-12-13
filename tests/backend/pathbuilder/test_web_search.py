"""The path builder's searches: the topic step's database tools, and the web step (provider web search).

The web step runs only when the routed provider has its own web search. DeepSeek can't combine its web
tools with any other tool (including an output tool), so the web agent uses prompted output: the request
test below checks the exact body DeepSeek would receive.
"""

from __future__ import annotations

import json

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.deepseek import DeepSeekChatModel
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.native_tools import WebSearchTool
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from tests.backend.pathbuilder.test_build_pipeline import Agents, Bus, _build, _make, db, factory  # noqa: F401

from paperpath.agents.deps import Input, PathBuildDeps
from paperpath.agents.factory.factory import AgentFactory, StaticRouter
from paperpath.agents.outputs import WebScoutOut, parse_web_scout
from paperpath.jobs.handlers import web_scout
from paperpath.llm.registry import ProviderConfig, WebSearchInfo, supports_web_search
from paperpath.pathbuilder.pipeline import BuildOptions, WebScout
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.seeds import resolve_web_papers

TOPIC = "R-CNN and how object detection got fast"


def _ds(model: str) -> DeepSeekChatModel:
    return DeepSeekChatModel(model, provider=DeepSeekProvider(api_key="sk-fake-test"))


def _cfg(kind: str = "api", provider: str = "deepseek", model: str = "deepseek-flash") -> ProviderConfig:
    return ProviderConfig(kind=kind, provider=provider, name="DeepSeek", model=model)  # type: ignore[arg-type]


# ---- which providers can search ----------------------------------------------------------------------
def test_web_search_support_follows_the_model_profile():
    assert supports_web_search(_cfg(), _ds("deepseek-flash"))
    assert not supports_web_search(_cfg(model="deepseek-v4-pro"), _ds("deepseek-v4-pro"))
    anth = AnthropicModel("claude-sonnet-5-5", provider=AnthropicProvider(api_key="sk-ant-fake"))
    assert supports_web_search(_cfg(provider="anthropic", model="claude-sonnet-5-5"), anth)
    # Ollama and the subscription kinds never search, whatever the model class says
    assert not supports_web_search(_cfg(kind="ollama", provider="", model="qwen3:1.7b"), anth)
    assert not supports_web_search(_cfg(kind="claude_code", provider="", model="haiku"), anth)


# ---- the exact request DeepSeek receives -------------------------------------------------------------
async def test_deepseek_web_request_has_only_the_web_tool_and_no_json_schema():
    sent: list[dict] = []
    answer = {
        "papers": [{"title": "Fast R-CNN", "year": 2015, "arxiv_id": "1504.08083", "why": "on every list"}],
        "note": "one list",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "Here is what I found:\n```json\n" + json.dumps(answer) + "\n```",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    client = AsyncOpenAI(
        api_key="sk-fake-test",
        base_url="https://api.deepseek.com",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    model = DeepSeekChatModel("deepseek-flash", provider=DeepSeekProvider(openai_client=client))
    f = AgentFactory(StaticRouter(model))
    f.load_all()
    deps = PathBuildDeps(
        input=Input.model_validate(
            {
                "question": TOPIC,
                "title": "R-CNN",
                "core_query": "region-based object detection",
                "subtopics": ["two-stage"],
                "landmarks": [],
            }
        )
    )
    out = parse_web_scout((await f.run("path_web_scout", deps, web_search=True)).output)
    assert isinstance(out, WebScoutOut) and out.papers[0].arxiv_id == "1504.08083"
    body = sent[0]
    assert body["tools"] == [
        {"type": "deepseek_web_search"}
    ]  # nothing else beside it (DeepSeek rejects that)
    assert "tool_choice" not in body or body["tool_choice"] in (None, "auto")
    # DeepSeek: "response_format: only `text` is supported together with `deepseek_web_search`" (a real
    # build hit this with json_object), so no response_format at all
    assert body.get("response_format") in (None, {"type": "text"})
    assert "web_search_options" not in body


# ---- the factory adds the web tool only when asked ---------------------------------------------------
async def test_factory_adds_web_search_only_for_web_runs():
    seen: list[AgentInfo] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info)
        return ModelResponse(parts=[TextPart(json.dumps({"papers": [], "note": ""}))])

    f = AgentFactory(StaticRouter(FunctionModel(respond)))
    f.load_all()
    deps = PathBuildDeps(
        input=Input.model_validate(
            {"question": TOPIC, "title": "t", "core_query": "q", "subtopics": ["s"], "landmarks": []}
        )
    )
    await f.run("path_web_scout", deps, web_search=True)
    await f.run("path_web_scout", deps)
    on, off = seen
    assert [type(t) for t in on.model_request_parameters.native_tools] == [WebSearchTool]
    assert off.model_request_parameters.native_tools == []
    # prompted output: no function tools and no output tool next to the web search
    assert on.function_tools == [] and on.output_tools == []
    assert on.model_request_parameters.output_object is None  # plain text: no response_format


# ---- the job decides whether the step runs -----------------------------------------------------------
class _F:
    def __init__(self, info):
        self.info = info

    def web_search_for(self, agent_id):
        return self.info


def test_web_step_is_skipped_with_a_reason():
    flash = WebSearchInfo(True, "DeepSeek", "deepseek-flash", "pv-flash", False, "DeepSeek (deepseek-flash)")
    off = web_scout(_F(flash), lambda: None, enabled=False)
    assert off.run is None and off.reason.strip()
    none = WebSearchInfo(False, "Ollama", "qwen3:1.7b", "", False, "Ollama (qwen3:1.7b)")
    cant = web_scout(_F(none), lambda: None, enabled=True)
    assert cant.run is None and "Ollama (qwen3:1.7b)" in cant.reason  # names the provider that can't
    unknown = web_scout(_F(None), lambda: None, enabled=True)  # a router that can't tell: skip, don't guess
    assert unknown.run is None and unknown.reason.strip()
    on = web_scout(_F(flash), lambda: None, enabled=True)
    assert on.run is not None and on.provider == "DeepSeek (deepseek-flash)" and on.for_routed == ""
    via = WebSearchInfo(
        True, "deepseek", "deepseek-flash", "pv-flash", True, "deepseek-pro (deepseek-v4-pro)"
    )
    fb = web_scout(_F(via), lambda: None, enabled=True)
    assert fb.provider == "deepseek (deepseek-flash)" and fb.for_routed == "deepseek-pro (deepseek-v4-pro)"


# ---- the router: which provider searches -------------------------------------------------------------
@pytest.fixture()
def router(tmp_path, memory_keyring):
    from paperpath.db import Database
    from paperpath.llm.registry import DbModelRouter

    d = Database.open(tmp_path / "r.db", strict=True)
    yield d, DbModelRouter(d)
    d.close()


async def _add(d, **kw):
    from paperpath.llm import registry
    from paperpath.services import secrets

    cfg = ProviderConfig(**kw)
    if cfg.kind == "api":
        cfg.secret_ref = f"provider:{cfg.id}"
        secrets.set_secret(cfg.secret_ref, "sk-fake-test")
    async with d.write() as c:
        return registry.upsert_provider(c, cfg)


async def _route(d, pid):
    from paperpath.llm import registry

    async with d.write() as c:
        registry.set_routing(c, {"path_builder": pid})


async def test_a_provider_that_cant_search_borrows_one_that_can(router):
    """The user's setup: deepseek-v4-pro writes the path, deepseek-flash (the default) searches for it."""
    d, r = router
    flash = await _add(d, kind="api", provider="deepseek", name="deepseek", model="deepseek-flash")
    pro = await _add(d, kind="api", provider="deepseek", name="deepseek-pro", model="deepseek-v4-pro")
    await _route(d, pro.id)
    info = r.web_search("path_builder")
    assert info.available and info.fallback and info.provider_id == flash.id
    assert (info.provider, info.model, info.routed) == (
        "deepseek",
        "deepseek-flash",
        "deepseek-pro (deepseek-v4-pro)",
    )
    assert isinstance(r.model_for(info.provider_id), DeepSeekChatModel)
    # routed to flash itself: no fallback
    await _route(d, flash.id)
    info = r.web_search("path_builder")
    assert info.available and not info.fallback and info.provider_id == flash.id


async def test_no_provider_that_can_search_means_skip(router):
    d, r = router
    pro = await _add(d, kind="api", provider="deepseek", name="deepseek-pro", model="deepseek-v4-pro")
    await _add(d, kind="ollama", name="Ollama", model="qwen3.5:4b")
    await _route(d, pro.id)
    info = r.web_search("path_builder")
    assert not info.available and info.routed == "deepseek-pro (deepseek-v4-pro)"


async def test_the_default_provider_is_preferred_as_the_fallback(router):
    d, r = router
    pro = await _add(d, kind="api", provider="deepseek", name="deepseek-pro", model="deepseek-v4-pro")
    await _add(d, kind="api", provider="anthropic", name="Claude", model="claude-sonnet-5-5")
    flash = await _add(d, kind="api", provider="deepseek", name="deepseek", model="deepseek-flash")
    async with d.write() as c:
        c.execute("UPDATE providers SET is_default = (id = ?)", (flash.id,))
    await _route(d, pro.id)
    assert r.web_search("path_builder").provider_id == flash.id  # default first, not the first added


async def test_the_fallback_run_goes_to_the_searching_provider():
    """The web step runs on the borrowed provider's model; the rest of the build stays on the routed one."""
    calls = []

    class F:
        def web_search_for(self, agent_id):
            return WebSearchInfo(
                True, "deepseek", "deepseek-flash", "pv-flash", True, "deepseek-pro (deepseek-v4-pro)"
            )

        def model_for(self, pid):
            return f"model:{pid}"

        async def run(self, agent_id, deps, **kw):
            calls.append((agent_id, kw))

            class R:
                output = '{"papers": [], "note": ""}'  # the scout answers in text

            return R()

    w = web_scout(F(), lambda: None, enabled=True)
    await w.run(PathBuildDeps())
    assert calls == [
        ("path_web_scout", {"web_search": True, "model": "model:pv-flash", "provider_id": "pv-flash"})
    ]


# ---- the build ------------------------------------------------------------------------------------
def _web_row(database, pid):
    with database.read() as c:
        status, detail, saved = c.execute(
            "SELECT status, detail, result_json FROM path_build_steps WHERE path_id = ? AND step = 'web'",
            (pid,),
        ).fetchone()
        path_status = c.execute("SELECT status FROM paths WHERE id = ?", (pid,)).fetchone()[0]
    return status, detail, json.loads(saved) if saved else None, path_status


def _web_cands(b) -> list[str]:
    return [k for k, c in b.pool.cands.items() if "web" in c.origin]


def _yolo_scout(calls: list):
    async def scout(deps):
        calls.append(deps.input.core_query)  # the web step sees the topic step's spec
        return WebScoutOut.model_validate(
            {
                "papers": [
                    {"title": "You only look once: unified real-time object detection"},
                    {"title": "Not a real paper at all"},
                ],
                "note": "two reading lists",
            }
        )

    return scout


async def test_skipped_web_step_says_why_and_is_not_saved(db, factory):  # noqa: F811
    pid = await _make(db, BuildOptions(topic=TOPIC, depth="overview"))
    b = _build(db, Bus(), Agents(factory), pid)
    b.web = WebScout(reason="Ollama (qwen3:1.7b) can't search the web")
    await b.run()
    status, detail, saved, path_status = _web_row(db, pid)
    assert status == "ok" and "Ollama (qwen3:1.7b)" in detail  # the log says who couldn't
    assert saved is None  # turning web search on later takes effect on Retry
    assert _web_cands(b) == [] and path_status == "draft"


async def test_a_failed_web_search_never_fails_the_build_and_retry_searches_again(db, factory):  # noqa: F811
    async def boom(deps):
        raise RuntimeError("search backend down")

    pid = await _make(db, BuildOptions(topic=TOPIC, depth="overview"))
    b = _build(db, Bus(), Agents(factory), pid)
    b.web = WebScout(run=boom, provider="DeepSeek (deepseek-flash)")
    res = await b.run()
    assert res.ordered.order
    status, detail, saved, path_status = _web_row(db, pid)
    assert status == "ok" and "DeepSeek (deepseek-flash)" in detail
    assert saved is None and _web_cands(b) == [] and path_status == "draft"
    # Retry: the failed search was not saved, so the web step runs again and its finds join the pool
    calls: list = []
    again = _build(db, Bus(), Agents(factory), pid)
    again.web = WebScout(run=_yolo_scout(calls), provider="DeepSeek (deepseek-flash)")
    await again.run()
    assert len(calls) == 1 and len(_web_cands(again)) == 1
    assert _web_row(db, pid)[2]["papers"]


async def test_web_finds_become_seeds_never_anchors_and_are_reused_on_retry(db, factory):  # noqa: F811
    calls: list = []
    pid = await _make(db, BuildOptions(topic=TOPIC, depth="overview"))
    b = _build(db, Bus(), Agents(factory), pid)
    b.web = WebScout(run=_yolo_scout(calls), provider="deepseek (deepseek-flash)", for_routed="pro (v4)")
    await b.run()
    assert calls and calls[0]  # ran once, with the topic step's core query
    web_keys = _web_cands(b)
    assert len(web_keys) == 1 and web_keys[0] in b.pool.seeds and web_keys[0] not in b.pool.anchors
    assert b.pool.cands[web_keys[0]].rec.title.startswith("You only look once")
    _, _, saved, _ = _web_row(db, pid)
    assert saved["papers"][0]["title"].startswith("You only look once")
    assert (saved["provider"], saved["for"], saved["chosen"]) == (
        "deepseek (deepseek-flash)",
        "pro (v4)",
        False,
    )
    # a retry reuses the saved finds without searching again, and they still become seeds
    again = _build(db, Bus(), Agents(factory), pid)
    again.web = WebScout(run=_yolo_scout(calls), provider="deepseek (deepseek-flash)")
    await again.run()
    assert len(calls) == 1 and _web_cands(again) == web_keys


async def test_resolve_web_papers_prefers_the_arxiv_id():
    class S:
        name = "openalex"

        def __init__(self):
            self.calls = []

        async def by_arxiv(self, ids):
            self.calls.append(("arxiv", ids))
            from paperpath.ingest.records import PaperRecord

            return [PaperRecord(title="Fast R-CNN", year=2015, arxiv_id=ids[0], openalex_id="W1")]

        async def match(self, title):
            self.calls.append(("match", title))
            return None

    s, pool = S(), Pool()
    found, missing = await resolve_web_papers(
        [
            {"title": "fast rcnn (typo'd by the page)", "arxiv_id": "1504.08083"},
            {"title": "Imaginary"},
            {"title": "   "},  # nothing to look up
        ],
        s,
        pool,  # type: ignore[arg-type]
    )
    assert found == ["Fast R-CNN"] and missing == ["Imaginary", "   "]
    assert s.calls == [("arxiv", ["1504.08083"]), ("match", "Imaginary")]
    assert pool.seeds == ["W1"] and pool.anchors == [] and pool.cands["W1"].origin == {"web"}


@pytest.mark.parametrize("bad", ["", "   "])
async def test_untitled_web_finds_are_dropped(db, factory, bad):  # noqa: F811
    async def scout(deps):
        return WebScoutOut.model_validate({"papers": [{"title": bad}]})

    pid = await _make(db, BuildOptions(topic=TOPIC, depth="overview"))
    b = _build(db, Bus(), Agents(factory), pid)
    matched: list[str] = []
    real_match = b.scholar.match

    async def spy(title):
        matched.append(title)
        return await real_match(title)

    b.scholar.match = spy  # type: ignore[method-assign]
    b.web = WebScout(run=scout, provider="P")
    await b.run()
    assert _web_cands(b) == []
    assert not [t for t in matched if not t.strip()]  # a blank title is never looked up
    assert _web_row(db, pid)[2]["papers"] == []


# ---- "Search with": your choice -------------------------------------------------------------------
async def _choose(d, pid):
    from paperpath.services import prefs

    async with d.write() as c:
        prefs.put_pref(c, "path_web_search_provider", pid)


async def test_your_choice_wins_over_automatic(router):
    d, r = router
    flash = await _add(d, kind="api", provider="deepseek", name="deepseek", model="deepseek-flash")
    claude = await _add(d, kind="api", provider="anthropic", name="Claude", model="claude-sonnet-5-5")
    await _route(d, flash.id)  # flash could search itself...
    await _choose(d, claude.id)  # ...but you picked Claude
    info = r.web_search("path_builder")
    assert info.provider_id == claude.id and info.chosen and info.fallback
    assert [c.id for c in r.web_search_candidates()] == [flash.id, claude.id]  # default first
    w = web_scout(_F(info), lambda: None, enabled=True)
    assert w.provider == "Claude (claude-sonnet-5-5)" and w.chosen and w.for_routed == ""


async def test_a_stale_choice_falls_back_to_automatic(router):
    d, r = router
    flash = await _add(d, kind="api", provider="deepseek", name="deepseek", model="deepseek-flash")
    pro = await _add(d, kind="api", provider="deepseek", name="deepseek-pro", model="deepseek-v4-pro")
    await _route(d, pro.id)
    await _choose(d, "pv-deleted")  # a provider that was removed
    info = r.web_search("path_builder")
    assert info.provider_id == flash.id and not info.chosen and info.fallback
    await _choose(d, pro.id)  # can't search: not a valid choice either
    assert r.web_search("path_builder").provider_id == flash.id


def test_the_api_only_accepts_providers_that_can_search(app_client, memory_keyring):

    def add(body):
        r = app_client.post("/api/providers", json=body)
        assert r.status_code in (200, 201), r.text
        return r.json()["id"]

    flash = add(
        {
            "kind": "api",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "name": "deepseek",
            "api_key": "sk-fake-test",
        }
    )
    pro = add(
        {
            "kind": "api",
            "provider": "deepseek",
            "model": "deepseek-v4-pro",
            "name": "deepseek-pro",
            "api_key": "sk-fake-test",
        }
    )
    ds = app_client.get("/api/settings/data-sources").json()
    assert [c["id"] for c in ds["web_search_choices"]] == [flash]  # pro can't search
    assert ds["path_web_search_provider"] is None
    r = app_client.put("/api/settings/data-sources", json={"path_web_search_provider": pro})
    assert r.status_code == 422 and "can't search the web" in r.json()["detail"]
    r = app_client.put("/api/settings/data-sources", json={"path_web_search_provider": flash})
    assert r.json()["path_web_search_provider"] == flash and r.json()["web_search"]["chosen"] is True
    r = app_client.put("/api/settings/data-sources", json={"path_web_search_provider": ""})
    assert r.json()["path_web_search_provider"] is None
    # deleting the chosen provider puts Search with back on Automatic, not on an id that's gone
    app_client.put("/api/settings/data-sources", json={"path_web_search_provider": flash})
    assert app_client.delete(f"/api/providers/{flash}").status_code == 204
    ds = app_client.get("/api/settings/data-sources").json()
    assert ds["path_web_search_provider"] is None and ds["web_search_choices"] == []


def test_parse_web_scout_keeps_good_rows_and_explains_a_bad_answer():
    out = parse_web_scout(
        'Sure.\n{"papers": [{"title": "Fast R-CNN", "year": 2015}, {"year": "not a paper"}], "note": "n"}\nDone.'
    )
    assert [p.title for p in out.papers] == ["Fast R-CNN"] and out.note == "n"
    with pytest.raises(ValueError, match="no JSON object"):
        parse_web_scout("I couldn't find anything.")


@pytest.mark.parametrize(
    "answer",
    [
        '{"papers": [{"title": "PPO"}], "note": "n"}\nI skipped {blog posts} and {videos}.',  # braces after
        'I looked at {syllabi}. {"papers": [{"title": "PPO"}], "note": "n"}',  # braces before
        '{"papers": [{"title": "PPO"}, {"year": "bad"}], "note": "a {nested} note"}',  # braces inside strings
    ],
)
def test_parse_web_scout_finds_the_object_among_other_braces(answer):
    assert [p.title for p in parse_web_scout(answer).papers] == ["PPO"]


def test_parse_web_scout_rejects_broken_json_and_caps_rows():
    with pytest.raises(ValueError):
        parse_web_scout('{"papers": [{"title": "PPO"}')  # cut off mid-answer
    many = {"papers": [{"title": f"P{i}"} for i in range(30)], "note": ""}
    import json as _json

    assert len(parse_web_scout(_json.dumps(many)).papers) == 15


class _Replies(_F):
    """A factory whose web runs answer with the given texts in turn."""

    def __init__(self, info, *texts):
        super().__init__(info)
        self.texts, self.calls, self.follow_ups = list(texts), 0, []

    async def run(self, agent_id, deps, **kw):
        self.calls += 1
        self.follow_ups.append(kw.get("follow_up"))
        said = self.texts.pop(0)
        history = [f"exchange {self.calls}: {said}"]  # stands in for pydantic-ai's message list
        result = type("Res", (), {"all_messages": lambda self_: history})()
        return type("R", (), {"output": said, "result": result})()


async def test_a_reply_without_a_paper_list_is_retried_once_then_explained():
    flash = WebSearchInfo(True, "DeepSeek", "deepseek-flash", "pv-flash", False, "DeepSeek (deepseek-flash)")
    good = '{"papers": [{"title": "Proximal Policy Optimization Algorithms"}], "note": ""}'
    f = _Replies(flash, "I'll search for that now.", good)
    out = await web_scout(f, lambda: None, enabled=True).run(None)
    assert f.calls == 2 and [p.title for p in out.papers] == ["Proximal Policy Optimization Algorithms"]
    # the retry continues the first exchange (the model only announced a search) and tells it to go ahead
    history, nudge = f.follow_ups[1]
    assert f.follow_ups[0] is None and history == ["exchange 1: I'll search for that now."]
    assert "search the web now" in nudge and "JSON" in nudge

    f = _Replies(flash, "Searching…", "Sorry,\n I can't  browse right now.")
    with pytest.raises(ValueError) as e:
        await web_scout(f, lambda: None, enabled=True).run(None)
    assert f.calls == 2 and "I can't browse right now" in str(e.value)  # what it said reaches the build log

    f = _Replies(flash, good)  # a good first answer costs one call
    await web_scout(f, lambda: None, enabled=True).run(None)
    assert f.calls == 1


async def test_a_provider_hiccup_is_retried_once_but_a_bad_key_is_not(monkeypatch):
    from pydantic_ai import exceptions as x

    from paperpath.jobs import handlers

    monkeypatch.setattr(handlers, "RETRY_PAUSE_S", 0)
    flash = WebSearchInfo(True, "DeepSeek", "deepseek-flash", "pv-flash", False, "DeepSeek (deepseek-flash)")
    good = '{"papers": [{"title": "Soft Actor-Critic"}], "note": ""}'

    class Raising(_Replies):
        def __init__(self, info, error, *texts):
            super().__init__(info, *texts)
            self.error = error

        async def run(self, agent_id, deps, **kw):
            if self.error is not None:
                e, self.error = self.error, None
                self.calls += 1
                raise e
            return await super().run(agent_id, deps, **kw)

    # seen live: DeepSeek sent a body with no id, choices or model
    f = Raising(
        flash, x.ModelInvalidResponseError("deepseek-flash", "4 validation errors for ChatCompletion"), good
    )
    out = await web_scout(f, lambda: None, enabled=True).run(None)
    assert f.calls == 2 and [p.title for p in out.papers] == ["Soft Actor-Critic"]

    f = Raising(flash, x.ModelAuthenticationError("deepseek-flash", "invalid api key"), good)
    with pytest.raises(x.ModelAuthenticationError):
        await web_scout(f, lambda: None, enabled=True).run(None)
    assert f.calls == 1  # a bad key won't fix itself: no second call
