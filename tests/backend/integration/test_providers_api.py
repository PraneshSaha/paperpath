from __future__ import annotations

from pathlib import Path

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from paperpath.llm import registry as reg

KEY = "sk-ant-TESTKEY-abcdefghijklmnop"


def test_catalogue(app_client):
    r = app_client.get("/api/providers/catalogue").json()
    ids = {p["id"] for p in r["api"]}
    assert {"anthropic", "openai", "xai"} <= ids and "default" in r["roles"]
    assert "reachable" in r["ollama"]


def test_create_api_provider_keeps_key_out_of_db(app_client, memory_keyring, settings):
    assert (
        app_client.post(
            "/api/providers", json={"kind": "api", "provider": "anthropic", "model": "m", "name": "Anthropic"}
        ).status_code
        == 422
    )  # key required
    r = app_client.post(
        "/api/providers",
        json={
            "kind": "api",
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "name": "Anthropic",
            "api_key": KEY,
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["has_key"] and body["is_default"]  # first provider becomes default
    assert "TESTKEY" not in str(body)
    assert any(v == KEY for v in memory_keyring.store.values())
    raw = settings.db_path.read_bytes()
    wal = settings.db_path.with_name("paperpath.db-wal")
    raw += wal.read_bytes() if wal.exists() else b""
    assert b"TESTKEY" not in raw


def test_default_and_routing(app_client):
    a = app_client.post(
        "/api/providers", json={"kind": "ollama", "model": "qwen3:1.7b", "name": "Local"}
    ).json()
    assert a["is_default"]  # first API-key/Ollama provider becomes the default
    b = app_client.post(
        "/api/providers", json={"kind": "ollama", "model": "qwen3:4b", "name": "Bigger", "is_default": True}
    ).json()
    provs = {p["id"]: p for p in app_client.get("/api/providers").json()}
    assert provs[b["id"]]["is_default"] and not provs[a["id"]]["is_default"]
    r = app_client.put("/api/routing", json={"reader_qa": a["id"]})
    assert r.json()["routing"] == {"reader_qa": a["id"]}
    assert app_client.put("/api/routing", json={"nope": a["id"]}).status_code == 422
    rt = app_client.app.app.state.runtime
    assert rt.router.resolve("reader_qa").id == a["id"]
    assert rt.router.resolve("grader").id == b["id"]  # falls back to the default
    assert app_client.delete(f"/api/providers/{b['id']}").status_code == 204
    provs = app_client.get("/api/providers").json()
    assert [p["is_default"] for p in provs] == [True]  # remaining provider promoted
    assert app_client.get("/api/routing").json()["routing"] == {"reader_qa": a["id"]}


def test_subscription_providers_are_never_default(app_client):
    """Claude Code / Codex use consumer logins (see registry.TERMS_WARNING): usable per role, never default."""
    r = app_client.post("/api/providers", json={"kind": "claude_code", "name": "CC", "is_default": True})
    assert r.status_code == 422 and app_client.get("/api/providers").json() == []
    cc = app_client.post("/api/providers", json={"kind": "claude_code", "name": "CC"}).json()
    assert cc["is_default"] is False  # even as the only provider
    assert app_client.patch(f"/api/providers/{cc['id']}", json={"is_default": True}).status_code == 422
    local = app_client.post("/api/providers", json={"kind": "ollama", "model": "m", "name": "Local"}).json()
    assert local["is_default"]
    assert app_client.put("/api/routing", json={"socratic": cc["id"]}).status_code == 200  # per-role is fine
    app_client.delete(f"/api/providers/{local['id']}")
    assert all(not p["is_default"] for p in app_client.get("/api/providers").json())  # not promoted
    # A row saved before this rule (flagged default in the DB) is read as not default and never resolved.
    rt = app_client.app.app.state.runtime

    async def flag_as_default() -> None:
        async with rt.db.write() as c:
            c.execute("UPDATE providers SET is_default = 1 WHERE id = ?", (cc["id"],))

    app_client.portal.call(flag_as_default)
    assert not next(p for p in app_client.get("/api/providers").json() if p["id"] == cc["id"])["is_default"]
    rt.router.invalidate()
    with pytest.raises(reg.ProviderError):
        rt.router.resolve("grader")
    cat = app_client.get("/api/providers/catalogue").json()["terms"]
    assert set(cat["subscription_kinds"]) == {"claude_code", "codex"}


def test_provider_test_endpoint_runs_probes(app_client, monkeypatch):
    def fake(messages, info):
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        out = info.output_tools[0].name if info.output_tools else None
        if not info.output_tools:
            return ModelResponse(parts=[TextPart("pineapple")])
        if not returns:
            return ModelResponse(parts=[ToolCallPart("get_page_text", {"page": 1})])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    out,
                    {
                        "title": "GridPool: Shared-Feature Region Pooling",
                        "year": 2016,
                        "authors": [{"name": "Mira Okafor"}],
                        "key_contributions": ["a", "b"],
                    },
                )
            ]
        )

    from paperpath.services import providers as svc

    monkeypatch.setattr(svc, "build_model", lambda cfg: FunctionModel(fake))
    p = app_client.post("/api/providers", json={"kind": "ollama", "model": "x", "name": "Fake"}).json()
    r = app_client.post(f"/api/providers/{p['id']}/test").json()
    assert r["ok"], r
    assert [c["name"] for c in r["checks"]] == ["reply", "tools + structured output"]
    # The outcome is remembered for the list and role routing, and dropped when the model changes.
    saved = next(x for x in app_client.get("/api/providers").json() if x["id"] == p["id"])
    assert (
        saved["capabilities"]["last_test"]["full_capability"] is True
        and saved["capabilities"]["last_test"]["at"]
    )
    # the edit form always sends model/base_url; unchanged values must not clear the result
    app_client.patch(f"/api/providers/{p['id']}", json={"name": "Renamed", "model": "x", "base_url": None})
    saved = next(x for x in app_client.get("/api/providers").json() if x["id"] == p["id"])
    assert "last_test" in saved["capabilities"]
    app_client.patch(f"/api/providers/{p['id']}", json={"model": "y"})
    saved = next(x for x in app_client.get("/api/providers").json() if x["id"] == p["id"])
    assert "last_test" not in saved["capabilities"]


def test_agents_catalogue_and_preview(app_client):
    """A preview is the agent's own instructions + its registered fragments (in order), rendered with the
    fixture's deps: nothing left unrendered, and the user message is the template filled with the input."""
    import yaml

    from paperpath.agents import specs

    root = Path(next(iter(specs.__path__)))
    fragments = yaml.safe_load((root / "_fragments.yaml").read_text())
    fixtures = root / "fixtures"
    agents = app_client.get("/api/agents").json()
    assert {a["id"] for a in agents} >= {"probe_ping", "probe_tools", "reader_qa", "quiz_gen"}
    checked = 0
    for a in agents:
        if "default" not in a["fixtures"]:
            continue
        spec = yaml.safe_load(next(root.rglob(f"{a['id']}.yaml")).read_text())
        meta = spec["metadata"]["paperpath"]
        p = app_client.get(f"/api/agents/{a['id']}/preview").json()
        assert p["id"] == a["id"] and p["version"] == meta["version"]
        text = p["instructions"]
        assert "{{" not in text and "}}" not in text and "{%" not in text, a["id"]
        assert "{{" not in p["user_message"], a["id"]
        # each registered fragment is appended after the agent's own text, in the listed order
        plain = [fragments[n].strip() for n in meta.get("fragments", []) if "{" not in fragments[n]]
        pos = [text.find(f) for f in plain]
        assert all(i > 0 for i in pos) and pos == sorted(pos), (a["id"], pos)
        checked += 1
    assert checked >= 5

    # probe_tools: the fixture's values are what got substituted
    fx = yaml.safe_load((fixtures / "probe_tools.yaml").read_text())["default"]
    meta = yaml.safe_load(next(root.rglob("probe_tools.yaml")).read_text())["metadata"]["paperpath"]
    p = app_client.get("/api/agents/probe_tools/preview").json()
    assert fx["paper"]["title"] in p["instructions"] and fx["learner"]["name"] in p["instructions"]
    assert f"at most {meta['limits']['word_budget']} words" in p["instructions"]
    assert p["user_message"].strip() == (
        meta["user_template"].replace("{{input.question}}", fx["input"]["question"]).strip()
    )
    assert app_client.get("/api/agents/nope/preview").status_code == 404
    assert app_client.get("/api/agents/probe_tools/preview", params={"fixture": "nope"}).status_code == 404


def test_test_provider_exists_only_in_dev_mode(app_client, monkeypatch):
    """The dev-only `test` provider: listed and fully capable in dev mode (e2e and scenario runs rely on it);
    hidden, and refusing to build a model, outside it."""

    def catalogue_ids() -> set[str]:
        return {p["id"] for p in app_client.get("/api/providers/catalogue").json()["api"]}

    assert "test" not in catalogue_ids()
    monkeypatch.setattr(reg, "dev_mode", lambda: True)  # settings are cached; patch the gate directly
    assert "test" in catalogue_ids()
    p = app_client.post(
        "/api/providers", json={"kind": "api", "provider": "test", "model": "test-model", "name": "Fake"}
    ).json()
    r = app_client.post(f"/api/providers/{p['id']}/test").json()
    assert r["ok"] and r["full_capability"] and [c["ok"] for c in r["checks"]] == [True, True], r
    monkeypatch.setattr(reg, "dev_mode", lambda: False)
    assert "test" not in catalogue_ids()
    r = app_client.post(f"/api/providers/{p['id']}/test").json()
    assert r["ok"] is False and r["stage"] == "configure" and "checks" not in r
    saved = next(x for x in app_client.get("/api/providers").json() if x["id"] == p["id"])
    assert saved["capabilities"]["last_test"]["ok"] is False  # the newer outcome replaced the pass
    app_client.app.app.state.runtime.router.invalidate()
    with pytest.raises(reg.ProviderError):
        app_client.app.app.state.runtime.router.for_role("default")


def _failing(status: int, *, at: str):
    """A model that answers the reply probe but fails with HTTP `status` at stage `at` ('reply'/'structured')."""
    from pydantic_ai.exceptions import ModelHTTPError

    def fn(messages, info):
        if at == "reply" or info.output_tools or info.function_tools:
            raise ModelHTTPError(status, "m", None)
        return ModelResponse(parts=[TextPart("pineapple")])

    return FunctionModel(fn)


def test_provider_test_says_which_check_failed_and_why(app_client, monkeypatch):
    from paperpath.services import providers as svc

    p = app_client.post("/api/providers", json={"kind": "ollama", "model": "x", "name": "Flaky"}).json()

    monkeypatch.setattr(svc, "build_model", lambda cfg: _failing(401, at="reply"))
    r = app_client.post(f"/api/providers/{p['id']}/test").json()
    assert r["ok"] is False and r["full_capability"] is False
    assert [(c["name"], c["ok"]) for c in r["checks"]] == [("reply", False)]  # no point probing further
    assert r["checks"][0]["error"] == "the provider rejected the API key"

    monkeypatch.setattr(svc, "build_model", lambda cfg: _failing(404, at="structured"))
    r = app_client.post(f"/api/providers/{p['id']}/test").json()
    assert r["ok"] is True and r["full_capability"] is False  # reachable, but limited
    assert [(c["name"], c["ok"]) for c in r["checks"]] == [
        ("reply", True),
        ("tools + structured output", False),
    ]
    assert r["checks"][1]["error"] == "the provider doesn't know this model name"
    last = next(x for x in app_client.get("/api/providers").json() if x["id"] == p["id"])["capabilities"][
        "last_test"
    ]
    assert last["ok"] is True and last["full_capability"] is False and last["checks"][1]["ok"] is False
    assert app_client.post("/api/providers/nope/test").status_code == 404


def test_deleting_a_routed_provider_falls_back_to_the_default(app_client, monkeypatch):
    from paperpath.agents.deps import Input, ProbeDeps

    monkeypatch.setattr(reg, "dev_mode", lambda: True)
    mk = lambda name, model: app_client.post(  # noqa: E731
        "/api/providers", json={"kind": "api", "provider": "test", "model": model, "name": name}
    ).json()
    a, b = mk("Main", "main-model"), mk("Special", "special-model")
    assert a["is_default"] and not b["is_default"]
    roles = {"default": b["id"], "reader_qa": b["id"], "path_builder": b["id"]}
    assert app_client.put("/api/routing", json=roles).json()["routing"] == roles
    assert app_client.get("/api/qa/availability").json()["provider_id"] == b["id"]
    assert app_client.get("/api/paths/availability").json()["provider_id"] == b["id"]

    assert app_client.delete(f"/api/providers/{b['id']}").status_code == 204
    assert app_client.get("/api/routing").json()["routing"] == {}  # its role rows went with it
    assert [p["id"] for p in app_client.get("/api/providers").json()] == [a["id"]]
    qa_av = app_client.get("/api/qa/availability").json()
    assert qa_av["ok"] and qa_av["provider_id"] == a["id"] and qa_av["model"] == "main-model"
    assert app_client.get("/api/paths/availability").json()["provider_id"] == a["id"]
    # an agent run for a role that pointed at the deleted provider resolves the default and is logged so
    rt = app_client.app.app.state.runtime

    async def run_probe():
        return await rt.factory.run("probe_ping", ProbeDeps(input=Input(question="pineapple")))

    run = app_client.portal.call(run_probe)
    with rt.db.read() as c:
        row = c.execute("SELECT provider_id, status FROM agent_runs WHERE id = ?", (run.run_id,)).fetchone()
    assert tuple(row) == (a["id"], "ok")
    # a stale routing row (written with foreign keys off, e.g. by an old build) is ignored, not obeyed
    import sqlite3

    raw = sqlite3.connect(app_client.app.app.state.settings.db_path)
    raw.execute("PRAGMA foreign_keys=OFF")
    raw.execute("INSERT INTO role_routing(role, provider_id) VALUES ('reader_qa', ?)", (b["id"],))
    raw.commit()
    raw.close()
    rt.router.invalidate()
    assert app_client.get("/api/qa/availability").json()["provider_id"] == a["id"]
    assert rt.router.for_role("reader_qa")[0] == a["id"]
    app_client.put("/api/routing", json={"reader_qa": None})
    # routing to a provider that no longer exists is refused, not stored
    assert app_client.put("/api/routing", json={"quiz": b["id"]}).status_code == 422
    assert app_client.get("/api/routing").json()["routing"] == {}
    # and with no provider left, availability says so instead of failing
    app_client.delete(f"/api/providers/{a['id']}")
    av = app_client.get("/api/qa/availability").json()
    assert av["ok"] is False and av["reason"]
