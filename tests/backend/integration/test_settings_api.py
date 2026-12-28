from __future__ import annotations

import re


def test_settings_roundtrip(app_client):
    before = app_client.get("/api/settings").json()
    assert before["daily_goal_floor"] == 15
    weights = {**before["ranking_weights"], "relevance": 0.5, "citations": 0.05}
    r = app_client.put("/api/settings", json={"daily_goal_floor": 20, "ranking_weights": weights})
    assert r.status_code == 200 and r.json()["daily_goal_floor"] == 20
    after = app_client.get("/api/settings").json()  # persisted, not just echoed
    assert after["daily_goal_floor"] == 20 and after["ranking_weights"] == weights
    assert {k: v for k, v in after.items() if k not in ("daily_goal_floor", "ranking_weights")} == {
        k: v for k, v in before.items() if k not in ("daily_goal_floor", "ranking_weights")
    }
    # an unknown key refuses the whole body: the known key next to it isn't written either
    assert app_client.put("/api/settings", json={"daily_goal_floor": 30, "nope": 1}).status_code == 422
    assert app_client.get("/api/settings").json() == after


def test_generic_settings_put_rejects_values_the_habit_form_would_reject(app_client):
    for bad in ({"daily_goal_floor": "abc"}, {"daily_goal_floor": -5}, {"day_rollover_hour": 99}):
        assert app_client.put("/api/settings", json=bad).status_code == 422, bad
    assert app_client.get("/api/settings").json()["daily_goal_floor"] == 15
    assert app_client.get("/api/today").status_code == 200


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
    # the OpenAlex key: kept in the keychain, shown masked, cleared with ""
    r = app_client.put("/api/settings/data-sources", json={"openalex_key": "  oa-SECRET-KEY-0987654321 "})
    masked = r.json()["openalex_key_masked"]
    assert masked and "SECRET" not in masked
    assert memory_keyring.store[("paperpath", "openalex_api_key")] == "oa-SECRET-KEY-0987654321"  # trimmed
    assert b"oa-SECRET-KEY" not in settings.db_path.read_bytes()
    r = app_client.put("/api/settings/data-sources", json={"openalex_key": ""})
    assert (
        r.json()["openalex_key_masked"] is None
        and ("paperpath", "openalex_api_key") not in memory_keyring.store
    )
    r = app_client.put("/api/settings/data-sources", json={"path_web_search": False})
    assert r.json()["path_web_search"] is False
    assert app_client.get("/api/settings/data-sources").json()["path_web_search"] is False


def _db_digest(db_path) -> dict[str, str]:
    """A hash of every row of every table (FTS shadow tables included; virtual tables read via them)."""
    import hashlib
    import sqlite3

    c = sqlite3.connect(db_path)
    try:
        out = {}
        tables = c.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        ).fetchall()
        for t, sql in tables:
            order = "1" if "WITHOUT ROWID" in (sql or "").upper() else "rowid"
            h = hashlib.sha256()
            for row in c.execute(f'SELECT * FROM "{t}" ORDER BY {order}'):
                h.update(repr(row).encode())
            out[t] = h.hexdigest()
        return out
    finally:
        c.close()


def test_no_get_route_writes(lib_client, pdfs, settings, monkeypatch):
    """Every registered GET route is read-only (CSRF rule: no state-changing GET), including the ones that
    take an id, called with ids that exist so the handlers run all the way through."""
    from tests.backend.integration.test_library_reader import upload, wait_idle

    from paperpath.db.connect import open_connection

    monkeypatch.setenv("PAPERPATH_DEV", "1")  # (only so the RunPod URL override below is honoured)
    monkeypatch.setenv("PAPERPATH_RUNPOD_API", "http://127.0.0.1:9/v2")  # never the real RunPod
    monkeypatch.setenv("PAPERPATH_SCHOLAR", "synthetic")  # never the real OpenAlex (expand suggestions, M18)
    client = lib_client
    pid = upload(client, pdfs["gridpool"])["imported"][0]["paper_id"]
    jobs = wait_idle(client)
    fid = client.get(f"/api/papers/{pid}/reader").json()["file"]["id"]
    area = client.post(
        f"/api/files/{fid}/annotations", json={"kind": "area", "page": 0, "rects": [[72, 400, 300, 500]]}
    ).json()
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    assert client.post(f"/api/files/{fid}/annotations/{area['id']}/image", content=png).status_code == 201
    assert client.post(f"/api/files/{fid}/export").status_code == 200
    conn = open_connection(settings.db_path)
    with conn:
        now = "2026-03-01T00:00:00+00:00"
        conn.execute(
            "INSERT INTO paths(id, title, status, created_at, updated_at) VALUES ('P1', 'A path', 'active', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
            "status) VALUES ('n1','P1',?,'paper',0,0,1,0,'available')",
            (pid,),
        )
        conn.execute("INSERT INTO concepts(id, name) VALUES (77, 'RoI pooling')")
    conn.close()
    ids = {
        "paper_id": pid,
        "file_id": fid,
        "aid": area["id"],
        "path_id": "P1",
        "node_id": "n1",
        "concept_id": 77,
        "agent_id": "probe_tools",
        "job_id": jobs[0]["id"],
    }
    client.get("/api/streak")  # the one sanctioned GET write: the lazy once-a-day rollover
    before = _db_digest(settings.db_path)
    called: dict[str, int] = {}
    seeded: list[str] = []
    # (routers are included lazily, so app.routes doesn't list them: the OpenAPI schema does)
    spec = client.app.app.openapi()["paths"]
    gets = [p for p, ops in spec.items() if "get" in ops]
    assert len(gets) >= 50
    for path in gets:
        if path == "/api/events":  # an endless stream; read-only by construction
            continue
        url, params = path, re.findall(r"\{(\w+)\}", path)
        for name in params:
            url = url.replace("{" + name + "}", str(ids.get(name, "1")))
        # required query ids too (M18's expand reads take ?paper_id=)
        query = [
            q["name"]
            for q in spec[path]["get"].get("parameters", [])
            if q["in"] == "query" and q.get("required")
        ]
        if query:
            url += "?" + "&".join(f"{q}={ids.get(q, '1')}" for q in query)
        called[path] = client.get(url).status_code
        if params and set(params) <= ids.keys():
            seeded.append(path)
    assert len(seeded) >= 12, called
    not_ok = {p: called[p] for p in seeded if called[p] != 200}
    assert not not_ok, not_ok  # the handlers ran, not a 404 short-cut
    after = _db_digest(settings.db_path)
    assert {t for t in before if before[t] != after.get(t)} == set()
    assert after.keys() == before.keys()


def test_the_openalex_key_test_asks_openalex_and_reports_in_words(app_client, memory_keyring, monkeypatch):
    import httpx

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request):
        seen.append(req)
        key = req.url.params.get("api_key")
        return httpx.Response(200, json={}) if key == "good-key" else httpx.Response(401, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    r = app_client.post("/api/settings/data-sources/test-openalex").json()
    assert r["ok"] is False and r["has_key"] is False and not seen  # nothing to test, nothing sent
    app_client.put("/api/settings/data-sources", json={"openalex_key": "bad-key"})
    r = app_client.post("/api/settings/data-sources/test-openalex").json()
    assert r["ok"] is False and "rejected" in r["error"] and seen[-1].url.host == "api.openalex.org"
    app_client.put("/api/settings/data-sources", json={"openalex_key": "good-key"})
    r = app_client.post("/api/settings/data-sources/test-openalex").json()
    assert r["ok"] is True and seen[-1].url.path == "/rate-limit"
