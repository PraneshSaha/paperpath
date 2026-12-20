"""M9c-1 end to end on this Mac (docs/phases/M9c.md §c.10): a run writes checkpoints into a read-write volume
and reads a read-only one; the run-end version keeps them and the pre-run version is unchanged; Continue
from hands the next run the newest complete checkpoint; a run's outputs become a volume; runners that don't
take volumes yet say so."""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest
from tests.backend.integration.test_impl_api import install, wait_for, world  # noqa: F401
from tests.backend.integration.test_journal_api import _new
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.runners import envs
from paperpath.services import volumes as vol

pytestmark = pytest.mark.skipif(envs.uv_binary() is None, reason="needs uv")

MAIN = """import json, os
from pathlib import Path
ck = Path(os.environ["PP_VOL_CKPTS"])
print("resume", os.environ.get("PP_RESUME_FROM", "-"))
start = 0
if os.environ.get("PP_RESUME_FROM"):
    start = json.loads(Path(os.environ["PP_RESUME_FROM"]).read_text())["epoch"]
print("data", Path(os.environ["PP_VOL_DATA"], "train.txt").read_text())
try:
    Path(os.environ["PP_VOL_DATA"], "x").write_text("no")
    print("ro-write ok")
except OSError:
    print("ro-write refused")
(ck / "model.pt").write_text("overwritten")   # in place: the pre-run version must not change
for e in range(start + 1, start + 3):
    tmp = ck / f"epoch{e}.pt.tmp"
    tmp.write_text(json.dumps({"epoch": e}))
    os.replace(tmp, ck / f"epoch{e}.pt")
Path("outputs").mkdir(exist_ok=True)
Path("outputs/metrics.json").write_text(json.dumps({"acc": 0.9}))
"""


def _run(client, eid: str, body: dict | None = None) -> dict:
    r = client.post(f"/api/experiments/{eid}/run", json=body or {})
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    return wait_for(
        lambda: (
            (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in ("queued", "running") and x
        ),
        240,
        0.5,
    )


def _log(client, rid: str) -> str:
    return "\n".join(client.get(f"/api/impl/runs/{rid}").json()["log"])


def test_local_volumes_rw_ro_versions_continue_and_keep_outputs(client, world, settings):
    home = Path(settings.home)
    eid = _new(client, world)
    client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
    client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": MAIN})
    install(client, client.get(f"/api/experiments/{eid}").json()["env"]["hash"])

    ck = client.post("/api/volumes", json={"name": "ckpts"}).json()
    data = client.post("/api/volumes", json={"name": "data"}).json()
    assert ck["env_name"] == "PP_VOL_CKPTS" and ck["latest"] == 1
    assert client.post("/api/volumes", json={"name": "ckpts"}).status_code == 409
    assert client.post("/api/volumes", json={"name": "Bad Name"}).status_code == 422
    # seed: the data volume's v1 gets a file (as a run would), the checkpoint volume a model
    (vol.version_dir(home, data["id"], 1) / "train.txt").write_text("hello")
    (vol.version_dir(home, ck["id"], 1) / "model.pt").write_text("original")

    r = client.put(f"/api/experiments/{eid}/volumes", json={"volumes": [
        {"volume_id": ck["id"], "mode": "rw"}, {"volume_id": data["id"], "mode": "ro"}]})  # fmt: skip
    assert r.status_code == 200 and {v["name"] for v in r.json()["volumes"]} == {"ckpts", "data"}

    run = _run(client, eid)
    assert run["status"] == "succeeded", _log(client, run["id"])
    log = _log(client, run["id"])
    assert (
        "resume -" in log and "data hello" in log and "ro-write refused" in log and "Kept ckpts as v2" in log
    )
    v = client.get(f"/api/volumes/{ck['id']}").json()
    assert v["latest"] == 2 and v["versions"][0]["run_id"] == run["id"] and v["checkpoint"] == "epoch2.pt"
    assert (
        vol.version_dir(home, ck["id"], 1) / "model.pt"
    ).read_text() == "original"  # pre-run version intact
    assert (vol.version_dir(home, ck["id"], 2) / "model.pt").read_text() == "overwritten"
    assert client.get(f"/api/volumes/{data['id']}").json()["latest"] == 1  # read-only: no new version
    assert not (vol.vdir(home, data["id"]) / "work" / run["id"]).exists()  # its clone was dropped
    runs = client.get(f"/api/experiments/{eid}").json()["runs"]
    att = {a["name"]: a for a in runs[0]["volumes"]}
    assert (
        att["ckpts"]["version_out"] == 2
        and att["ckpts"]["sync_state"] == "synced"
        and att["data"]["mode"] == "ro"
    )

    # Continue from v2: the next run starts at the newest complete checkpoint
    run2 = _run(client, eid, {"continue_from": {"volume_id": ck["id"], "version": 2}})
    log2 = _log(client, run2["id"])
    assert run2["status"] == "succeeded" and "epoch2.pt" in log2.split("resume ", 1)[1].splitlines()[0], log2
    assert client.get(f"/api/volumes/{ck['id']}").json()["checkpoint"] == "epoch4.pt"
    bad = client.post(
        f"/api/experiments/{eid}/run", json={"continue_from": {"volume_id": ck["id"], "version": 99}}
    )
    assert bad.status_code == 404

    # keep a run's outputs as a volume
    kept = client.post("/api/volumes", json={"name": "run-out", "from_run": run["id"]}).json()
    assert kept["files"] == 1 and kept["versions"][0]["note"] == f"outputs of {run['id']}"

    # removing: refused while attached to a live run is covered in the unit tests; here it goes
    assert client.delete(f"/api/volumes/{kept['id']}").status_code == 200
    assert not vol.vdir(home, kept["id"]).exists()
    names = [x["name"] for x in client.get("/api/volumes").json()["volumes"]]
    assert names == ["ckpts", "data"]


def test_runners_without_volumes_yet_refuse_an_attached_volume(client, world, monkeypatch):
    from paperpath.services import volume_sync

    monkeypatch.setattr(volume_sync, "SUPPORTED", ())  # as RunPod and Modal are until their steps
    eid = _new(client, world)
    client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
    install(client, client.get(f"/api/experiments/{eid}").json()["env"]["hash"])
    v = client.post("/api/volumes", json={"name": "remote-only"}).json()
    client.put(f"/api/experiments/{eid}/volumes", json={"volumes": [{"volume_id": v["id"], "mode": "ro"}]})
    rid = client.post("/api/runners/ssh", json={"name": "box", "host": "example.invalid", "user": "u"}).json()
    client.patch(f"/api/experiments/{eid}", json={"runner_id": rid.get("id") or rid.get("runner_id")})
    r = client.post(f"/api/experiments/{eid}/run")
    assert r.status_code == 409 and "gets volumes next" in r.json()["detail"], r.text
    assert (
        client.get(f"/api/volumes/{v['id']}").json()["last_used"] is None
    )  # the refused run attached nothing
