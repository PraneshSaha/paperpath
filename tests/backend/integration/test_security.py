from __future__ import annotations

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


def test_query_token_only_on_whitelisted_get_routes(client):
    assert client.get(f"/api/settings?t={TOKEN}", headers=GOOD).status_code == 403
    # /api/files/ is whitelisted for ?t= (the PDF viewer can't set headers); the route itself lands later → 404.
    # /api/events is checked the same way in tests/backend/jobs (its stream never ends under TestClient).
    assert client.get(f"/api/files/x?t={TOKEN}", headers=GOOD).status_code != 403
    assert client.get("/api/events?t=wrong", headers=GOOD).status_code == 403


def test_spa_serves_token_meta(client):
    r = client.get("/", headers=GOOD)
    assert r.status_code == 200 and f'name="paperpath-token" content="{TOKEN}"' in r.text


def test_spa_path_traversal_blocked(client):
    r = client.get("/..%2f..%2fpyproject.toml", headers=GOOD)
    assert "hatchling" not in r.text
