from __future__ import annotations


def test_settings_roundtrip(app_client):
    r = app_client.get("/api/settings")
    assert r.status_code == 200 and r.json()["daily_goal_floor"] == 15
    r = app_client.put("/api/settings", json={"daily_goal_floor": 20})
    assert r.json()["daily_goal_floor"] == 20
    assert app_client.put("/api/settings", json={"nope": 1}).status_code == 422


def test_data_sources_are_user_settable_and_secret_stays_out_of_db(app_client, memory_keyring, settings):
    r = app_client.put(
        "/api/settings/data-sources",
        json={"s2_key": "s2-SECRET-KEY-1234567890", "openalex_email": "me@example.org"},
    )
    body = r.json()
    assert body["openalex_email"] == "me@example.org"
    assert body["s2_key_masked"] and "SECRET" not in body["s2_key_masked"]
    assert ("paperpath", "s2_api_key") in memory_keyring.store
    raw = settings.db_path.read_bytes() + (
        settings.db_path.with_name("paperpath.db-wal").read_bytes()
        if settings.db_path.with_name("paperpath.db-wal").exists()
        else b""
    )
    assert b"s2-SECRET-KEY" not in raw
    r = app_client.put("/api/settings/data-sources", json={"s2_key": "", "clear_openalex_email": True})
    body = r.json()
    assert body["s2_key_masked"] is None and body["openalex_email"] is None
    assert body["path_web_search"] is True  # on by default
    r = app_client.put("/api/settings/data-sources", json={"path_web_search": False})
    assert r.json()["path_web_search"] is False
    assert app_client.get("/api/settings/data-sources").json()["path_web_search"] is False


def test_no_get_route_writes(app_client, settings):
    """Every registered GET route must be read-only (CSRF rule: no state-changing GET)."""
    import sqlite3

    def snapshot():
        c = sqlite3.connect(settings.db_path)
        rows = c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        ).fetchall()
        out = {}
        for (t,) in rows:
            try:
                out[t] = c.execute(
                    f'SELECT count(*), total(length(CAST(rowid AS TEXT))) FROM "{t}"'
                ).fetchone()
            except sqlite3.OperationalError:
                out[t] = c.execute(f'SELECT count(*) FROM "{t}"').fetchone()
        c.close()
        return out

    before = snapshot()
    asgi_app = app_client.app.app  # LocalhostGuard → FastAPI
    for route in asgi_app.routes:
        methods = getattr(route, "methods", set()) or set()
        if "GET" in methods and "{" not in route.path and route.path.startswith("/api/"):
            app_client.get(route.path)
    assert snapshot() == before
