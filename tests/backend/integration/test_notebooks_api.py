"""M9b-1a over the API: make a notebook, edit it by cell operations, refused paths, delete."""

from __future__ import annotations


def _exp(app_client) -> str:
    r = app_client.post(
        "/api/experiments", json={"title": "Smaller pooling grid", "hypothesis": "", "paper_ids": []}
    )
    return r.json()["id"]


def test_notebook_roundtrip(app_client):
    e = _exp(app_client)
    rel = app_client.post(f"/api/experiments/{e}/notebooks", json={}).json()["path"]
    assert rel == "untitled.ipynb"
    files = app_client.get(f"/api/experiments/{e}").json()["files"]
    assert any(f["path"] == rel and f["notebook"] for f in files)

    v = app_client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()
    cid = v["cells"][0]["id"]
    r = app_client.patch(f"/api/experiments/{e}/notebook", params={"path": rel},
                         json={"ops": [{"op": "set_source", "id": cid, "source": "print('hi')"},
                                       {"op": "insert", "after": cid, "type": "markdown", "source": "## Notes"}]})  # fmt: skip
    assert r.status_code == 200 and [c["type"] for c in r.json()["cells"]] == ["code", "markdown"]
    again = app_client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()
    assert again["cells"][0]["source"] == "print('hi')" and again["rev"] == r.json()["rev"]

    # the plain-text routes don't touch notebooks
    assert app_client.put(f"/api/experiments/{e}/file", json={"path": rel, "text": "{}"}).status_code in (
        400,
        422,
    )
    assert app_client.get(f"/api/experiments/{e}/notebook", params={"path": "../x.ipynb"}).status_code in (
        400,
        422,
    )
    assert app_client.get(f"/api/experiments/{e}/notebook", params={"path": "nope.ipynb"}).status_code == 404

    assert app_client.delete(f"/api/experiments/{e}/notebook", params={"path": rel}).status_code == 200
    assert app_client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).status_code == 404
