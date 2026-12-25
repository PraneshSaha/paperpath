"""The experiment workspace over the API (docs/phases/M9a.md §9.11): the pane's folders (experiment and a
volume's version), an entry, text and image reads (run-written files too; not-text refused), and Show in
Finder on a file or a folder (faked)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from paperpath.services import experiments as ex
from paperpath.services import volume_add as add
from paperpath.services import volumes as vol


@pytest.fixture(autouse=True)
def _fakes(monkeypatch, tmp_path):
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    monkeypatch.setenv("PAPERPATH_FAKE_PICK", str(tmp_path / "pick.json"))
    monkeypatch.setenv("PAPERPATH_FAKE_OPEN", str(tmp_path / "opened.log"))
    yield
    vol.ADDS.clear()
    add.JOBS.clear()
    add.UPLOADS.clear()


def _exp(client) -> str:
    return client.post("/api/experiments", json={"title": "Grid", "hypothesis": "", "paper_ids": []}).json()[
        "id"
    ]


def _put(settings, e, rel, data: bytes | str) -> Path:
    p = ex.folder(Path(settings.home), e) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


def test_the_pane_lists_folders_and_the_viewer_reads_run_written_text(app_client, settings):
    c, e = app_client, _exp(app_client)
    _put(settings, e, "runs/r-1/outputs/metrics.json", '{"acc": 0.9}')
    _put(settings, e, "runs/r-1/outputs/model.pt", b"\x00\x01\x02")
    top = c.get(f"/api/experiments/{e}/tree").json()
    assert [x["name"] for x in top["entries"]][:1] == ["runs"] and top["root"].endswith(e)
    out = c.get(f"/api/experiments/{e}/tree", params={"dir": "runs/r-1/outputs"}).json()["entries"]
    assert {x["name"]: x["read_only"] for x in out} == {"metrics.json": True, "model.pt": True}
    r = c.get(f"/api/experiments/{e}/file", params={"path": "runs/r-1/outputs/metrics.json"})
    assert r.status_code == 200 and r.json()["text"] == '{"acc": 0.9}'
    assert (
        c.get(f"/api/experiments/{e}/file", params={"path": "runs/r-1/outputs/model.pt"}).status_code == 415
    )
    assert c.get(f"/api/experiments/{e}/file", params={"path": "../../paperpath.db"}).status_code == 422
    ent = c.get(f"/api/experiments/{e}/entry", params={"path": "runs/r-1/outputs/model.pt"}).json()
    assert ent["entry"]["kind"] == "other" and ent["entry"]["size"] == 3 and not ent["entry"]["in_snapshot"]


def test_a_link_in_the_folder_is_never_followed(app_client, settings, tmp_path):
    c, e = app_client, _exp(app_client)
    secret = tmp_path / "secret.txt"
    secret.write_text("no")
    os.symlink(secret, ex.folder(Path(settings.home), e) / "leak.txt")
    assert "leak.txt" not in [x["name"] for x in c.get(f"/api/experiments/{e}/tree").json()["entries"]]
    assert c.get(f"/api/experiments/{e}/file", params={"path": "leak.txt"}).status_code == 422


def test_an_image_comes_with_its_type_and_nosniff_and_svg_is_never_an_image(app_client, settings):
    c, e = app_client, _exp(app_client)
    _put(settings, e, "outputs/loss.png", b"\x89PNG\r\n")
    r = c.get(f"/api/experiments/{e}/image", params={"path": "outputs/loss.png"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff" and r.content.startswith(b"\x89PNG")
    _put(settings, e, "plot.svg", "<svg onload='x()'/>")
    assert c.get(f"/api/experiments/{e}/image", params={"path": "plot.svg"}).status_code == 415


def test_the_token_header_is_required(app_client, settings):
    c, e = app_client, _exp(app_client)
    _put(settings, e, "outputs/loss.png", b"\x89PNG")
    bare = c.get(
        f"/api/experiments/{e}/image",
        params={"path": "outputs/loss.png"},
        headers={"x-paperpath-token": "nope"},
    )
    assert bare.status_code == 403


def test_show_in_finder_on_a_file_or_a_folder(app_client, settings, tmp_path):
    c, e = app_client, _exp(app_client)
    _put(settings, e, "src/model.py", "m")
    assert c.post(f"/api/experiments/{e}/reveal", json={"path": "src/model.py"}).status_code == 200
    assert c.post(f"/api/experiments/{e}/reveal", json={"path": "src"}).status_code == 200
    assert c.post(f"/api/experiments/{e}/reveal", json={"path": "../x"}).status_code == 422
    opened = (tmp_path / "opened.log").read_text().splitlines()
    assert opened[0].endswith("src/model.py") and opened[1].endswith("/src")


def _volume_with_files(c, tmp_path: Path) -> dict:
    v = c.post("/api/volumes", json={"name": "kth-walking"}).json()
    data = tmp_path / "data"
    (data / "walking").mkdir(parents=True)
    (data / "walking" / "p0.avi").write_bytes(b"\x00clip")
    (data / "labels.csv").write_text("clip,person\n")
    (data / "chart.png").write_bytes(b"\x89PNG")
    r = c.post(
        f"/api/volumes/{v['id']}/add",
        json={
            "paths": [str(data / "walking"), str(data / "labels.csv"), str(data / "chart.png")],
            "unzip": False,
        },
    )
    assert r.status_code == 200, r.text
    end = time.monotonic() + 30
    while time.monotonic() < end:
        got = c.get(f"/api/volumes/{v['id']}").json()
        if got["adding"] and got["adding"]["state"] != "running":
            return got
        time.sleep(0.1)
    raise AssertionError("the add didn't finish")


def test_a_volume_versions_tree_text_image_and_reveal(app_client, settings, tmp_path):
    c = app_client
    v = _volume_with_files(c, tmp_path)
    vid, n = v["id"], v["latest"]
    t = c.get(f"/api/volumes/{vid}/tree").json()
    assert (
        t["n"] == n
        and t["env_name"] == "PP_VOL_KTH_WALKING"
        and [x["name"] for x in t["entries"]] == ["walking", "chart.png", "labels.csv"]
    )
    assert (
        c.get(f"/api/volumes/{vid}/tree", params={"dir": "walking"}).json()["entries"][0]["name"] == "p0.avi"
    )
    assert (
        c.get(f"/api/volumes/{vid}/file", params={"path": "labels.csv", "n": n}).json()["text"]
        == "clip,person\n"
    )
    assert c.get(f"/api/volumes/{vid}/file", params={"path": "walking/p0.avi", "n": n}).status_code == 415
    assert c.get(f"/api/volumes/{vid}/file", params={"path": "labels.csv", "n": n + 5}).status_code == 404
    img = c.get(f"/api/volumes/{vid}/image", params={"path": "chart.png", "n": n})
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert c.get(f"/api/volumes/{vid}/entry", params={"path": "walking"}).json()["entry"]["kind"] == "dir"
    assert c.post(f"/api/volumes/{vid}/reveal", json={"path": "walking/p0.avi"}).status_code == 200
    assert c.post(f"/api/volumes/{vid}/reveal").status_code == 200  # the version itself, as before
    opened = (tmp_path / "opened.log").read_text().splitlines()
    assert opened[-2].endswith("walking/p0.avi") and opened[-1].endswith(f"v{n}")
    assert json.loads(json.dumps(t))  # plain JSON
