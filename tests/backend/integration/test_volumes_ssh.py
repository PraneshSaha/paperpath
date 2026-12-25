"""M9c-1 over SSH (docs/phases/M9c.md §c.10): the sshd fixture is a real host. A run writes checkpoints into a
read-write volume and deletes a file; the run-end version mirrors the host; a read-only volume can't be
written; settled files come home while the run goes; the second run finds the read-only volume cached;
Stop still keeps what was written; the host's copies are removed afterwards."""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest
from tests.backend.fixtures import sshd
from tests.backend.fixtures.volumes import seed
from tests.backend.integration.test_impl_api import wait_for, world  # noqa: F401
from tests.backend.integration.test_journal_api import _new
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.runners import envs
from paperpath.services import volume_sync
from paperpath.services import volumes as vol

pytestmark = pytest.mark.skipif(envs.uv_binary() is None or not sshd.available(), reason="needs uv and sshd")

MAIN = """import json, os, sys, time
from pathlib import Path
ck = Path(os.environ["PP_VOL_CKPTS"])
assert Path("volumes/ckpts").resolve() == ck.resolve()
print("data", Path(os.environ["PP_VOL_DATA"], "train.txt").read_text())
try:
    Path(os.environ["PP_VOL_DATA"], "x").write_text("no"); print("ro-write ok")
except OSError:
    print("ro-write refused")
(ck / "old.txt").unlink(missing_ok=True)
(ck / "epoch1.pt").write_text("e1")
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 0)
(ck / "epoch2.pt").write_text("e2")
"""


def _start(client, eid):
    r = client.post(f"/api/experiments/{eid}/run")
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def _done(client, rid, timeout=400):
    return wait_for(
        lambda: (
            (x := client.get(f"/api/impl/runs/{rid}").json())["status"]
            not in ("queued", "provisioning", "running")
            and x
        ),
        timeout,
        0.5,
    )


def _log(client, rid):
    return "\n".join(client.get(f"/api/impl/runs/{rid}").json()["log"])


def test_ssh_volumes_sync_mirror_cache_and_stop(client, world, tmp_path, monkeypatch, settings):
    home = Path(settings.home)
    d = tmp_path / "sshd"
    sshd.start(d)
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    monkeypatch.setattr(volume_sync, "SYNC_S", 1.0)
    monkeypatch.setattr(volume_sync, "QUIET_S", 0.0)
    try:
        remote_dir = tmp_path / "remote"
        h = client.post(
            "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
        ).json()
        eid = _new(client, world)
        client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": MAIN})
        client.patch(f"/api/experiments/{eid}", json={"runner_id": h["id"], "command": "python main.py 6"})
        ck = client.post("/api/volumes", json={"name": "ckpts"}).json()
        data = client.post("/api/volumes", json={"name": "data"}).json()
        seed(home, ck["id"], 1, "old.txt", "to be deleted")
        seed(home, data["id"], 1, "train.txt", "hello")
        client.put(f"/api/experiments/{eid}/volumes", json={"volumes": [
            {"volume_id": ck["id"], "mode": "rw"}, {"volume_id": data["id"], "mode": "ro"}]})  # fmt: skip

        run = _done(client, _start(client, eid))
        log = _log(client, run["id"])
        assert run["status"] == "succeeded", log
        assert "data hello" in log and "ro-write refused" in log and "Synced ckpts" in log, log
        v = client.get(f"/api/volumes/{ck['id']}").json()
        v2 = vol.version_dir(home, ck["id"], 2)
        assert v["latest"] == 2 and sorted(p.name for p in v2.iterdir()) == [
            "epoch1.pt",
            "epoch2.pt",
        ]  # old.txt gone
        assert (vol.version_dir(home, ck["id"], 1) / "old.txt").is_file()  # the pre-run version keeps it
        assert not (remote_dir / "volwork" / run["id"]).exists()  # the host's copies were removed
        assert client.get(f"/api/volumes/{data['id']}").json()["latest"] == 1

        # the second run: data v1 is cached on the host; Stop mid-run still keeps what was written
        client.patch(f"/api/experiments/{eid}", json={"command": "python main.py 120"})
        rid = _start(client, eid)
        try:
            wait_for(lambda: "Synced ckpts" in _log(client, rid), 200, 0.5)
        except AssertionError:
            raise AssertionError(_log(client, rid)) from None
        assert "data v1 is on" in _log(client, rid)
        client.post(f"/api/impl/runs/{rid}/stop")
        run2 = _done(client, rid)
        assert run2["status"] in ("cancelled", "failed"), run2["status"]
        v = client.get(f"/api/volumes/{ck['id']}").json()
        assert v["latest"] == 3 and (vol.version_dir(home, ck["id"], 3) / "epoch1.pt").read_text() == "e1", (
            _log(client, rid)
        )
    finally:
        sshd.stop(d)
