"""Renaming files and notebooks over the API (docs/phases/M9b.md §9b.11)."""

from __future__ import annotations

import sqlite3


def _exp(client) -> str:
    return client.post("/api/experiments", json={"title": "Grid", "hypothesis": "", "paper_ids": []}).json()[
        "id"
    ]


def _files(client, e) -> dict:
    return {f["path"]: f for f in client.get(f"/api/experiments/{e}").json()["files"]}


def _session(settings, e, rel, sid, status):
    db = sqlite3.connect(settings.db_path)
    db.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, "
        "idle_timeout_s, started_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, e, rel, "local", "local", status, "h", 1800, "2026-12-25T10:00:00+00:00"),
    )
    db.commit()
    db.close()


def test_a_named_notebook_is_renamed_and_its_history_follows(app_client, settings):
    e = _exp(app_client)
    rel = app_client.post(f"/api/experiments/{e}/notebooks", json={"name": "scratch"}).json()["path"]
    assert rel == "scratch.ipynb"
    _session(settings, e, rel, "nbs-0000000000a1", "ended")
    r = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": rel, "name": "explore"})
    assert r.status_code == 200 and r.json()["path"] == "explore.ipynb"
    files = _files(app_client, e)
    assert "explore.ipynb" in files and rel not in files
    db = sqlite3.connect(settings.db_path)
    (nb,) = db.execute("SELECT notebook FROM notebook_sessions WHERE id = 'nbs-0000000000a1'").fetchone()
    db.close()
    assert nb == "explore.ipynb"  # its past session moved with it
    assert (
        app_client.get(f"/api/experiments/{e}/notebook", params={"path": "explore.ipynb"}).status_code == 200
    )
    assert app_client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).status_code == 404


def test_a_live_kernel_blocks_the_rename_and_the_listing_says_so(app_client, settings):
    e = _exp(app_client)
    rel = app_client.post(f"/api/experiments/{e}/notebooks", json={}).json()["path"]
    _session(settings, e, rel, "nbs-0000000000a2", "ready")
    assert _files(app_client, e)[rel]["kernel_live"]
    r = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": rel, "name": "explore"})
    assert r.status_code == 409
    assert rel in _files(app_client, e)
    # deleting is refused too, in the same write as its check
    assert app_client.delete(f"/api/experiments/{e}/notebook", params={"path": rel}).status_code == 409


def test_plain_files_collisions_and_fixed_names(app_client):
    e = _exp(app_client)
    app_client.put(f"/api/experiments/{e}/file", json={"path": "utils.py", "text": "u = 1\n"})
    app_client.put(f"/api/experiments/{e}/file", json={"path": "data.py", "text": ""})
    ok = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": "utils.py", "name": "helpers.py"})
    assert ok.status_code == 200 and ok.json()["path"] == "helpers.py"
    files = _files(app_client, e)
    assert files["helpers.py"]["renamable"] and not files["main.py"]["renamable"]
    assert not files["requirements.txt"]["renamable"]
    clash = app_client.post(
        f"/api/experiments/{e}/file/rename", json={"path": "helpers.py", "name": "data.py"}
    )
    assert clash.status_code == 409
    fixed = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": "main.py", "name": "train.py"})
    assert fixed.status_code == 409
    bad = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": "helpers.py", "name": "../x.py"})
    assert bad.status_code in (400, 422)
    gone = app_client.post(f"/api/experiments/{e}/file/rename", json={"path": "nope.py", "name": "x.py"})
    assert gone.status_code == 404
