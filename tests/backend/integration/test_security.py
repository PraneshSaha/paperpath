from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from paperpath.app import create_guarded_app

TOKEN = "test-token-123"
GOOD = {"host": "127.0.0.1:7878"}


@pytest.fixture()
def client(settings):
    with TestClient(create_guarded_app(settings, token=TOKEN), base_url="http://127.0.0.1:7878") as c:
        yield c


def test_health_needs_no_token(client):
    r = client.get("/api/health", headers=GOOD)
    assert r.status_code == 200 and r.json()["status"] == "ok"


@pytest.mark.parametrize(
    "host", ["evil.com", "127.0.0.1:9999", "localhost", "attacker.127.0.0.1.nip.io:7878"]
)
def test_wrong_host_rejected(client, host):
    assert client.get("/api/health", headers={"host": host}).status_code == 400


def test_missing_and_wrong_token(client):
    assert client.get("/api/settings", headers=GOOD).status_code == 403
    assert client.get("/api/settings", headers={**GOOD, "x-paperpath-token": "nope"}).status_code == 403
    assert client.get("/api/settings", headers={**GOOD, "x-paperpath-token": TOKEN}).status_code == 200


def test_bad_origin_rejected_even_with_token(client):
    h = {**GOOD, "x-paperpath-token": TOKEN, "origin": "https://evil.com"}
    assert client.get("/api/settings", headers=h).status_code == 403
    h["origin"] = "http://127.0.0.1:7878"
    assert client.get("/api/settings", headers=h).status_code == 200


def test_state_changing_request_needs_token(client):
    assert client.put("/api/settings", json={"daily_goal_floor": 99}, headers=GOOD).status_code == 403


def test_query_token_only_on_whitelisted_get_routes(lib_client, pdfs):
    """`?t=` stands in for the header only on GETs of the browser-loaded routes (PDF bytes, SSE)."""
    from tests.backend.integration.test_library_reader import upload, wait_idle

    pid = upload(lib_client, pdfs["gridpool"])["imported"][0]["paper_id"]
    wait_idle(lib_client)
    fid = lib_client.get(f"/api/papers/{pid}/reader").json()["file"]["id"]
    tok = "tok"  # app_client's launch token
    bare = TestClient(lib_client.app, base_url="http://127.0.0.1:7878")  # no token header at all
    r = bare.get(f"/api/files/{fid}/pdf?t={tok}")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert bare.get(f"/api/files/{fid}/pdf?t=wrong").status_code == 403
    assert bare.get(f"/api/files/{fid}/pdf").status_code == 403
    # not a whitelisted route: the query token is ignored
    assert bare.get(f"/api/papers/{pid}/reader?t={tok}").status_code == 403
    assert bare.get(f"/api/settings?t={tok}").status_code == 403
    # a whitelisted prefix, but not a GET: the query token is ignored and nothing is written
    area = {"kind": "area", "page": 0, "rects": [[72, 400, 300, 500]]}  # valid: needs no text under it
    r = bare.post(f"/api/files/{fid}/annotations?t={tok}", json=area)
    assert r.status_code == 403
    assert bare.post(f"/api/files/{fid}/export?t={tok}").status_code == 403
    assert lib_client.get(f"/api/papers/{pid}/annotations").json() == []
    assert bare.get("/api/events?t=wrong").status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.com", "null", "http://127.0.0.1:7879", "http://127.0.0.1"])
def test_state_changing_request_with_token_but_foreign_origin_is_refused(client, origin):
    h = {**GOOD, "x-paperpath-token": TOKEN, "origin": origin}
    assert client.put("/api/settings", json={"daily_goal_floor": 42}, headers=h).status_code == 403
    r = client.post("/api/providers", json={"kind": "ollama", "model": "m", "name": "Sneaky"}, headers=h)
    assert r.status_code == 403
    ok = {**GOOD, "x-paperpath-token": TOKEN}
    assert client.get("/api/settings", headers=ok).json()["daily_goal_floor"] == 15  # nothing changed
    assert client.get("/api/providers", headers=ok).json() == []
    # the same requests from our own origin go through
    h["origin"] = "http://127.0.0.1:7878"
    assert client.put("/api/settings", json={"daily_goal_floor": 42}, headers=h).status_code == 200
    assert client.get("/api/settings", headers=ok).json()["daily_goal_floor"] == 42


def test_spa_serves_token_meta(client):
    r = client.get("/", headers=GOOD)
    assert r.status_code == 200 and f'name="paperpath-token" content="{TOKEN}"' in r.text


@pytest.mark.parametrize(
    "path",
    [
        "/..%2fapp.py",
        "/%2e%2e%2fapp.py",
        "/%2e%2e/app.py",
        "/..%252fapp.py",  # double-encoded
        "/%252e%252e%252fapp.py",
        "/assets/..%2f..%2fapp.py",
        "/..%2f..%2f..%2fpyproject.toml",
        "/%2e%2e%2f%2e%2e%2f%2e%2e%2fpyproject.toml",
    ],
)
def test_spa_path_traversal_blocked(client, path):
    """A file outside the static folder is never served: the answer is a 404 or the SPA's index page."""
    from paperpath import app as app_mod

    secret_files = [
        Path(app_mod.__file__).read_bytes(),
        (Path(app_mod.__file__).parents[2] / "pyproject.toml").read_bytes(),
    ]
    r = client.get(path, headers=GOOD)
    assert r.status_code in (200, 404)
    assert all(r.content != b and b[:200] not in r.content for b in secret_files)
    if r.status_code == 200:
        assert f'name="paperpath-token" content="{TOKEN}"' in r.text  # the SPA shell, not a file


def test_a_separate_frontend_build_can_be_served(settings, tmp_path, monkeypatch):
    """Scenario servers point PAPERPATH_STATIC_DIR at their own build; the package's static/ isn't read."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html><head></head><body>scenario-build</body></html>")
    (tmp_path / "assets" / "a.js").write_text("console.log(1)")
    monkeypatch.setenv("PAPERPATH_STATIC_DIR", str(tmp_path))
    with TestClient(create_guarded_app(settings, token=TOKEN), base_url="http://127.0.0.1:7878") as c:
        page = c.get("/journal/x", headers=GOOD)
        assert "scenario-build" in page.text and TOKEN in page.text
        assert c.get("/assets/a.js", headers=GOOD).text == "console.log(1)"
