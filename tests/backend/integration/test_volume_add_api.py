"""§c.12 end to end through the API (docs/phases/M9c.md): the picker (faked) describes what was picked; Add
makes the next version in the background with unzip; dropped files stream in with their caps; Stop leaves
the volume as it was; a writer blocks an add; reveal opens the newest version (faked); the add says which
old version it pruned."""

from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import pytest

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


def _wait(client, vid: str, secs: float = 30) -> dict:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        v = client.get(f"/api/volumes/{vid}").json()
        if v["adding"] and v["adding"]["state"] != "running":
            return v
        time.sleep(0.1)
    raise AssertionError("the add didn't finish")


def _files(home: Path, vid: str, n: int) -> set[str]:
    d = vol.version_dir(home, vid, n)
    return {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()}


def test_pick_describe_add_with_unzip_then_reveal(app_client, settings, tmp_path):
    c, home = app_client, Path(settings.home)
    assert c.get("/api/volumes").json()["desktop"] is True
    v = c.post("/api/volumes", json={"name": "kth-walking"}).json()
    data = tmp_path / "Downloads" / "kth-actions"
    data.mkdir(parents=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i in range(3):
            z.writestr(f"person0{i}_walking.avi", b"clip" * 10)
    (data / "walking.zip").write_bytes(buf.getvalue())
    (data / "labels.csv").write_text("person,action\n")
    (tmp_path / "pick.json").write_text(
        json.dumps({"files": [str(data / "walking.zip"), str(data / "labels.csv")], "folder": [str(data)]})
    )

    items = c.post("/api/system/pick", json={"kind": "files"}).json()["items"]
    assert [i["name"] for i in items] == ["walking.zip", "labels.csv"]
    assert items[0]["zip"]["files"] == 3 and items[0]["zip"]["folder"] == "walking"
    folder = c.post("/api/system/pick", json={"kind": "folder"}).json()["items"]
    assert folder[0]["folder"] and folder[0]["files"] == 2

    r = c.post(
        f"/api/volumes/{v['id']}/add", json={"paths": [i["path"] for i in items], "into": "", "unzip": True}
    )
    assert r.status_code == 200 and r.json()["state"] == "running", r.text
    done = _wait(c, v["id"])
    assert (
        done["adding"]["state"] == "done"
        and done["latest"] == 2
        and done["versions"][0]["note"] == "Added from this Mac"
    )
    assert _files(home, v["id"], 2) == {
        "labels.csv",
        "walking/person00_walking.avi",
        "walking/person01_walking.avi",
        "walking/person02_walking.avi",
    }
    assert done["files"] == 4

    assert c.post(f"/api/volumes/{v['id']}/reveal").status_code == 200
    assert (tmp_path / "opened.log").read_text().strip() == str(vol.version_dir(home, v["id"], 2))


def test_dropped_files_stream_in_with_caps_and_become_a_version(app_client, settings, monkeypatch):
    c, home = app_client, Path(settings.home)
    v = c.post("/api/volumes", json={"name": "drops"}).json()
    up = c.post(f"/api/volumes/{v['id']}/uploads").json()["upload"]
    r = c.put(f"/api/volumes/{v['id']}/uploads/{up}", params={"path": "notes/a.txt"}, content=b"hello")
    assert r.status_code == 200 and r.json()["bytes"] == 5
    for bad in ("../x.txt", "/abs.txt", "a\\b.txt", ".pp-partial/x"):
        assert (
            c.put(f"/api/volumes/{v['id']}/uploads/{up}", params={"path": bad}, content=b"x").status_code
            == 422
        ), bad
    monkeypatch.setattr(vol, "MAX_FILE", 10)
    assert (
        c.put(
            f"/api/volumes/{v['id']}/uploads/{up}", params={"path": "big.bin"}, content=b"x" * 50
        ).status_code
        == 422
    )
    monkeypatch.setattr(vol, "MAX_FILE", 20 * 1024**3)
    other = c.post("/api/volumes", json={"name": "other"}).json()
    assert (
        c.put(f"/api/volumes/{other['id']}/uploads/{up}", params={"path": "x.txt"}, content=b"x").status_code
        == 404
    )

    r = c.post(f"/api/volumes/{v['id']}/add", json={"uploads": [up], "into": "raw"})
    assert r.status_code == 200, r.text
    done = _wait(c, v["id"])
    assert done["adding"]["state"] == "done" and _files(home, v["id"], 2) == {"raw/notes/a.txt"}
    assert up not in add.UPLOADS  # the upload's folder is gone with it
    staging = vol.root(home) / ".staging"
    assert not any(staging.iterdir())


def test_an_upload_can_be_dropped(app_client, settings):
    c, home = app_client, Path(settings.home)
    v = c.post("/api/volumes", json={"name": "drops"}).json()
    up = c.post(f"/api/volumes/{v['id']}/uploads").json()["upload"]
    c.put(f"/api/volumes/{v['id']}/uploads/{up}", params={"path": "a.txt"}, content=b"a")
    assert c.delete(f"/api/volumes/{v['id']}/uploads/{up}").status_code == 200
    assert not any((vol.root(home) / ".staging").iterdir())
    assert c.post(f"/api/volumes/{v['id']}/add", json={"uploads": [up]}).status_code == 404


def test_stop_leaves_the_volume_unchanged(app_client, settings, tmp_path, monkeypatch):
    c, home = app_client, Path(settings.home)
    v = c.post("/api/volumes", json={"name": "slow"}).json()
    pick = tmp_path / "pick"
    pick.mkdir()
    for i in range(50):
        (pick / f"{i:02}.bin").write_bytes(b"x")
    real = add._copy

    def slow(src, dst, job):
        time.sleep(0.05)
        real(src, dst, job)

    monkeypatch.setattr(add, "_copy", slow)
    assert c.post(f"/api/volumes/{v['id']}/add", json={"paths": [str(pick)]}).status_code == 200
    assert (
        c.post(f"/api/volumes/{v['id']}/add", json={"paths": [str(pick)]}).status_code == 409
    )  # one at a time
    assert c.delete(f"/api/volumes/{v['id']}").status_code == 409  # Remove waits too
    time.sleep(0.3)
    assert c.post(f"/api/volumes/{v['id']}/add/stop").status_code == 200
    done = _wait(c, v["id"])
    assert done["adding"]["state"] == "stopped" and done["latest"] == 1 and done["files"] == 0
    assert not any((vol.root(home) / ".staging").iterdir())


def test_a_writer_blocks_an_add_and_bad_sources_are_refused(app_client, settings, tmp_path, monkeypatch):
    c, home = app_client, Path(settings.home)
    v = c.post("/api/volumes", json={"name": "busy"}).json()
    (tmp_path / "f.txt").write_text("f")
    monkeypatch.setattr(vol, "writer_of", lambda conn, vid: "nbs-0123456789ab")
    r = c.post(f"/api/volumes/{v['id']}/add", json={"paths": [str(tmp_path / "f.txt")]})
    assert r.status_code == 409 and "nbs-0123456789ab" in r.json()["detail"]
    monkeypatch.undo()
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    for bad in (str(home / "paperpath.db"), "relative.txt", str(tmp_path / "missing")):
        assert c.post(f"/api/volumes/{v['id']}/add", json={"paths": [bad]}).status_code in (404, 422), bad
    assert (
        c.post(
            f"/api/volumes/{v['id']}/add", json={"paths": [str(tmp_path / "f.txt")], "into": "../up"}
        ).status_code
        == 422
    )
    assert c.post(f"/api/volumes/{v['id']}/add", json={}).status_code == 422


def test_the_add_reports_the_version_it_pruned(app_client, settings, tmp_path):
    c = app_client
    v = c.post("/api/volumes", json={"name": "few"}).json()
    c.patch(f"/api/volumes/{v['id']}", json={"keep_versions": 1})
    (tmp_path / "f.txt").write_text("f")
    c.post(f"/api/volumes/{v['id']}/add", json={"paths": [str(tmp_path / "f.txt")]})
    done = _wait(c, v["id"])
    assert done["adding"]["dropped"] == [1] and [x["n"] for x in done["versions"]] == [2]


def test_picker_is_closed_when_cancelled(app_client, tmp_path):
    (tmp_path / "pick.json").write_text(json.dumps({"files": []}))
    assert app_client.post("/api/system/pick", json={"kind": "files"}).json()["items"] == []
    assert app_client.post("/api/system/pick", json={"kind": "bogus"}).status_code == 422
