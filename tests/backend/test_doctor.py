from __future__ import annotations

import httpx

from paperpath.services import doctor as doc


async def test_s2_states():
    def handler(req):
        return httpx.Response(403 if req.headers.get("x-api-key") == "bad" else 200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert (await doc.check_s2(None, c)).level == "warn"
        assert (await doc.check_s2("bad", c)).level == "fail"
        assert (await doc.check_s2("good", c)).level == "ok"


async def test_claude_probe_states(monkeypatch):
    monkeypatch.setattr(doc.shutil, "which", lambda name: None)
    missing = await doc.check_claude(None)
    assert missing.level == "ok" and "not recommended" in (missing.hint or "")  # optional, never the default
    monkeypatch.setattr(doc.shutil, "which", lambda name: "/bin/" + name)

    async def ok():
        return True

    async def boom():
        raise RuntimeError("not logged in")

    assert (await doc.check_claude(ok)).level == "ok"
    bad = await doc.check_claude(boom)
    assert bad.level == "fail" and bad.hint


def test_email_disk_and_codex(tmp_path, monkeypatch):
    assert doc.check_openalex(None).level == "warn" and doc.check_openalex("a@b.c").level == "ok"
    assert doc.check_disk(tmp_path, min_gb=0).level == "ok"
    assert doc.check_disk(tmp_path, min_gb=1e9).level == "fail"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(doc.shutil, "which", lambda name: "/bin/codex")
    ch = doc.check_codex()
    assert ch.level == "warn" and "codex login" in (ch.hint or "")
