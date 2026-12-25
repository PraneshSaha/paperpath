"""M9c-1 on RunPod (docs/phases/M9c.md §c.3, §c.10): the fake RunPod's pods run the real dead-man switch with
short limits. Volumes go straight into the run's folder while the environment installs; an upload and a final
sync each longer than the idle limit and the grace don't get the pod killed; the drawer's estimate is what
acquire checks (volumes, reserve, keep-up included); the run's own limit leaves the reserve; a CPU pod too small
for the volumes is refused; a failed final sync ends `partial` with what the interval syncs brought, says what
was lost, and billing ends at the release."""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from tests.backend.fixtures.volumes import seed
from tests.backend.integration.test_impl_api import wait_for, world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401
from tests.backend.integration.test_remote_runs import _rp_est, _rp_exp, _rp_wait, fake_runpod, host  # noqa: F401

from paperpath.runners import remote, runpod
from paperpath.services import remote_runs, volume_sync
from paperpath.services import volumes as vol

pytestmark = pytest.mark.skipif(not host, reason="")  # the imported fixtures carry the skip conditions

MAIN = """import os, sys, time
from pathlib import Path
ck = Path(os.environ["PP_VOL_CKPTS"])
print("data", Path(os.environ["PP_VOL_DATA"], "train.txt").read_text(), flush=True)
try:
    Path(os.environ["PP_VOL_DATA"], "x").write_text("no"); print("ro-write ok")
except OSError:
    print("ro-write refused")
(ck / "epoch1.pt").write_text("e1")
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 0)
(ck / "epoch2.pt").write_text("e2")
print("done", flush=True)
"""
GPU = {"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE"}


@pytest.fixture()
def short(monkeypatch):
    """Short dead-man limits for the pods this test starts, and a fast heartbeat and sync."""
    monkeypatch.setattr(runpod, "IDLE_S", 4)
    monkeypatch.setattr(runpod, "GRACE_S", 2)
    monkeypatch.setattr(runpod, "FRESH_S", 2)
    monkeypatch.setattr(remote_runs, "BEAT_S", 0.5)
    monkeypatch.setattr(volume_sync, "SYNC_S", 1.0)
    monkeypatch.setattr(volume_sync, "QUIET_S", 0.0)


def _setup(client, settings, command):
    home = Path(settings.home)
    client.put("/api/runners/runpod", json={"api_key": "rp_fake_test_key", "budget": 2, "monthly_cap": 10})
    assert client.post("/api/runners/runpod/default").json()["ok"]
    eid = _rp_exp(client, MAIN)
    client.patch(f"/api/experiments/{eid}", json={"command": command})
    ck = client.post("/api/volumes", json={"name": "ckpts"}).json()
    data = client.post("/api/volumes", json={"name": "data"}).json()
    seed(home, data["id"], 1, "train.txt", "hello")
    client.put(f"/api/experiments/{eid}/volumes", json={"volumes": [
        {"volume_id": ck["id"], "mode": "rw"}, {"volume_id": data["id"], "mode": "ro"}]})  # fmt: skip
    return home, eid, ck, data


def _start(client, eid, est, **confirm):
    r = client.post(f"/api/experiments/{eid}/run", json={"confirm": {
        "machine": GPU, "budget": est["budget"], "total": est["total"], **confirm}})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def _ref(settings, rid):
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as c:
        return json.loads(
            c.execute("SELECT remote_ref_json FROM impl_runs WHERE id = ?", (rid,)).fetchone()[0]
        )


def _att(settings, rid):
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as c:
        c.row_factory = sqlite3.Row
        return {
            r["mount_name"]: dict(r)
            for r in c.execute("SELECT * FROM volume_attachments WHERE run_id = ?", (rid,))
        }


def _pod_log(tmp_path, fr):
    calls = httpx.get(fr["url"] + "/__calls").json()
    pid = calls["pods"][-1]["id"]
    return calls, (tmp_path / "pods" / pid / "pod.log").read_text()


def test_runpod_volumes_survive_long_transfers_and_keep_the_estimate(
    client, world, fake_runpod, short, settings, tmp_path, monkeypatch
):
    home, eid, ck, data = _setup(client, settings, "python main.py 0")
    plain = _rp_est(client, eid, machine={**GPU})
    # empty volumes so far, but ckpts comes back after the run fills it: a reserve for it
    assert plain["volumes"]["reserve_s"] >= runpod.RW_MIN_BYTES / runpod.UPLOAD_BPS[0]
    kept = _rp_est(client, eid, machine={**GPU}, keep_minutes=10)
    assert kept["volumes"]["reserve_s"] == pytest.approx(plain["volumes"]["reserve_s"] + 600)
    assert kept["setup_minutes"] >= plain["setup_minutes"] + 10

    # a CPU pod whose disk can't hold the volumes is refused with a sentence
    with sqlite3.connect(settings.db_path) as c:
        c.execute("UPDATE volume_versions SET bytes = ? WHERE volume_id = ?", (30 * 1024**3, data["id"]))
    cpu = _rp_est(client, eid, machine={"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 2})
    assert not cpu["ok"] and "GB of disk" in cpu["reason"], cpu
    with sqlite3.connect(settings.db_path) as c:
        c.execute("UPDATE volume_versions SET bytes = 5 WHERE volume_id = ?", (data["id"],))

    # a budget that buys less than the whole run: the run's own limit leaves the reserve
    est = _rp_est(client, eid, machine={**GPU}, budget=0.09)
    assert est["ok"] and est["stops_after_minutes"], est

    # the environment install and the final sync each outlast the idle limit and the grace
    orig_install = remote_runs.RunpodBackend.install
    orig_pull = volume_sync.VolumeSync.pull

    async def slow_install(self, *a, **kw):
        await asyncio.sleep(12)
        return await orig_install(self, *a, **kw)

    async def slow_pull(self, *a, final, **kw):
        if final:
            await asyncio.sleep(12)
        return await orig_pull(self, *a, final=final, **kw)

    monkeypatch.setattr(remote_runs.RunpodBackend, "install", slow_install)
    monkeypatch.setattr(volume_sync.VolumeSync, "pull", slow_pull)

    rid = _start(client, eid, est)
    res = _rp_wait(client, rid, 300)
    log = "\n".join(res["log"])
    assert res["status"] == "succeeded", log[-2000:]
    assert "data hello" in log and "ro-write refused" in log and "Kept ckpts as v2" in log, log[-2000:]
    calls, pod_log = _pod_log(tmp_path, fake_runpod)
    assert "dead-man switch" not in pod_log, pod_log  # PaperPath terminated it, not idleness
    assert calls["pods"][-1]["endedReason"] == "terminated through the API"
    create = [c for c in calls["calls"] if c["method"] == "POST" and c["path"] == "/v2/pods"][-1]["body"]
    assert create["disk"] >= runpod.DISK_GB["gpu"]

    # acquire checked the drawer's numbers: the run holds exactly what the drawer showed
    assert res["cost_estimate"] == pytest.approx(est["total"])
    ref = _ref(settings, rid)
    run_json = json.loads((home / "runs" / rid / "run.json").read_text())
    deadline = datetime.fromisoformat(ref["deadline"])
    started = datetime.fromisoformat(ref["command_started"])
    assert run_json["timeout_s"] <= (deadline - started).total_seconds() - ref["reserve_s"] + 60
    assert ref["released_at"] and _att(settings, rid)["ckpts"]["sync_state"] == "synced"
    assert sorted(p.name for p in vol.version_dir(home, ck["id"], 2).iterdir()) == ["epoch1.pt", "epoch2.pt"]


def test_runpod_failed_final_sync_is_partial_and_said(
    client, world, fake_runpod, short, settings, monkeypatch
):
    home, eid, ck, _data = _setup(client, settings, "python main.py 5")
    est = _rp_est(client, eid, machine={**GPU})
    monkeypatch.setattr(volume_sync, "FINAL_TRIES", 1)
    monkeypatch.setattr(remote_runs.RunpodBackend, "sync_until", lambda self, ref: 0.0)
    orig_pull = volume_sync.VolumeSync.pull

    async def broken_final(self, *a, final, **kw):
        if final:
            raise remote.RemoteError("connection reset")
        return await orig_pull(self, *a, final=final, **kw)

    monkeypatch.setattr(volume_sync.VolumeSync, "pull", broken_final)
    res = _rp_wait(client, _start(client, eid, est), 300)
    log = "\n".join(res["log"])
    assert res["status"] == "succeeded", log[-2000:]
    assert "Synced ckpts" in log and "Couldn't bring ckpts back at the end" in log and "lost" in log, log[
        -2000:
    ]
    a = _att(settings, res["id"])["ckpts"]
    assert a["state"] == "released" and a["sync_state"] == "partial" and a["version_out"] == 2, a
    v2 = vol.version_dir(home, ck["id"], 2)
    assert (v2 / "epoch1.pt").read_text() == "e1"  # what the interval syncs brought is kept
    assert "last sync" in a["message"] and "lost" in a["message"], a["message"]
    assert _ref(settings, res["id"])["released_at"]  # billed to the release
