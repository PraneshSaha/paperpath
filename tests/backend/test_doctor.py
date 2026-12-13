from __future__ import annotations

import httpx
import pytest

from paperpath.services import doctor as doc


async def test_s2_key_states_from_the_real_response():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        key = req.headers.get("x-api-key")
        if key == "net-down":
            raise httpx.ConnectError("no route to host")
        return httpx.Response({"revoked": 401, "bad": 403}.get(key or "", 200), json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        missing = await doc.check_s2(None, c)
        assert missing.level == "warn" and seen == []  # nothing to check: no request is sent
        assert (await doc.check_s2("revoked", c)).level == "fail"  # 401
        assert (await doc.check_s2("bad", c)).level == "fail"  # 403
        # S2 unreachable says nothing about the key: a warning, not a failure
        assert (await doc.check_s2("net-down", c)).level == "warn"
        good = await doc.check_s2("good-key", c)
        assert good.level == "ok"
    assert [r.url.host for r in seen] == ["api.semanticscholar.org"] * 4
    assert [r.headers["x-api-key"] for r in seen] == ["revoked", "bad", "net-down", "good-key"]
    assert "good-key" not in good.detail  # the key itself is never echoed into the report


async def test_claude_probe_states(monkeypatch):
    calls: list[str] = []

    async def ok():
        calls.append("ok")
        return True

    async def wrong_reply():
        calls.append("wrong")
        return False

    async def boom():
        calls.append("boom")
        raise RuntimeError("not logged in")

    monkeypatch.setattr(doc.shutil, "which", lambda name: None)
    missing = await doc.check_claude(ok)
    assert missing.level == "ok" and calls == []  # optional: not installed is fine and nothing is probed
    monkeypatch.setattr(doc.shutil, "which", lambda name: "/bin/" + name)
    assert (await doc.check_claude(None)).level == "ok" and calls == []  # --no-probe
    assert (await doc.check_claude(ok)).level == "ok"
    assert (await doc.check_claude(wrong_reply)).level == "fail"
    bad = await doc.check_claude(boom)
    assert bad.level == "fail" and bad.hint
    assert calls == ["ok", "wrong", "boom"]


@pytest.mark.parametrize(
    ("status", "level"),
    [
        ({"usable": True, "logged_in": True, "mode": "chatgpt", "hint": None}, "ok"),
        ({"usable": False, "logged_in": False, "mode": None, "hint": "log in with codex"}, "warn"),
        ({"usable": False, "logged_in": True, "mode": "apikey", "hint": "use a ChatGPT login"}, "warn"),
    ],
)
def test_codex_follows_its_login_status(monkeypatch, status, level):
    from paperpath.llm import registry

    monkeypatch.setattr(doc.shutil, "which", lambda name: "/bin/codex")
    monkeypatch.setattr(registry, "codex_login_status", lambda: status)
    ch = doc.check_codex()
    assert ch.level == level
    if level == "warn":
        assert ch.hint == status["hint"]  # the fix comes from the login check, not a generic line
    monkeypatch.setattr(doc.shutil, "which", lambda name: None)
    assert doc.check_codex().level == "warn"  # not installed


def test_email_and_disk(tmp_path):
    assert doc.check_openalex(None).level == "warn" and doc.check_openalex("a@b.c").level == "ok"
    assert doc.check_disk(tmp_path, min_gb=0).level == "ok"
    low = doc.check_disk(tmp_path, min_gb=1e9)
    assert low.level == "fail" and low.hint
    # a home folder that doesn't exist yet is measured on its parent instead of crashing
    assert doc.check_disk(tmp_path / "not-yet", min_gb=0).level == "ok"
