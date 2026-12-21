"""M9b-2c on RunPod (docs/phases/M9b.md §9b.3, §9b.4, §9b.6, §9b.7): the fake RunPod's pods run the real dead-man
switch (short limits), reached over the user-space sshd. A notebook kernel there is confirmed like a paid run (its
worst case held against the cap from the insert), outlives PaperPath being closed (the dead-man counts its live
supervisor), isn't touched by the boot sweep, and Stop pulls outputs/ and then terminates and bills the pod. A
kernel that idles out while PaperPath is closed takes its pod down a grace later, and is billed only to then."""

# ruff: noqa: F811

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime

import httpx
import pytest
from tests.backend.integration.test_kernels_api import kernel_is, nb, setup_nb, text, wait
from tests.backend.integration.test_remote_runs import fake_runpod, host  # noqa: F401

from paperpath.runners import envs, runpod
from paperpath.services import kernels, remote_runs

pytestmark = pytest.mark.skipif(envs.uv_binary() is None, reason="needs uv")

A4000 = {"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE"}  # $0.17/hr in the fake
A100 = {"kind": "gpu", "gpu_id": "NVIDIA A100 80GB PCIe", "count": 1, "cloud": "SECURE"}  # $1.64/hr


@pytest.fixture
def short(monkeypatch):
    """Short dead-man limits for the pods, a fast follower, and a heartbeat the dead-man sees within FRESH_S."""
    monkeypatch.setattr(runpod, "IDLE_S", 6)
    monkeypatch.setattr(runpod, "GRACE_S", 3)
    monkeypatch.setattr(runpod, "FRESH_S", 3)
    monkeypatch.setattr(remote_runs, "BEAT_S", 0.5)
    monkeypatch.setattr(kernels, "LOST_AFTER_S", 8.0)
    monkeypatch.setattr(kernels, "HEARTBEAT_S", 1.0)
    monkeypatch.setattr(kernels, "UNREACHABLE_S", 3.0)
    monkeypatch.setattr(kernels.SshLink, "delays", (0.3, 0.6, 1.0))


def est(c, e, machine, **session):
    r = c.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": e}, "provider": "runpod",
                                           "machine": machine, "session": session})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()


def start(c, e, rel, x, **kw):
    conf = {"machine": x["machine"], "budget": x["budget"], "total": x["total"], "session": {
        "idle_minutes": x["session"]["idle_minutes"], "deadline_minutes": x["session"]["deadline_minutes"]}}  # fmt: skip
    return c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel},
                  json={"runner_id": "runpod", "confirm": conf, **kw})  # fmt: skip


def run(c, e, rel, cid):
    r = c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [cid]})
    assert r.status_code == 200, r.text


def row(settings, sid):
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as c:
        c.row_factory = sqlite3.Row
        r = dict(c.execute("SELECT * FROM notebook_sessions WHERE id = ?", (sid,)).fetchone())
    r["ref"] = json.loads(r["ref_json"] or "{}")
    return r


def pod(fr, pod_id):
    return next(p for p in httpx.get(fr["url"] + "/__calls").json()["pods"] if p["id"] == pod_id)


def deletes(fr, pod_id):
    return [x for x in httpx.get(fr["url"] + "/__calls").json()["calls"]
            if x["method"] == "DELETE" and x["path"].endswith(pod_id)]  # fmt: skip


def test_runpod_kernel_is_confirmed_outlives_paperpath_and_stop_pulls_then_releases(
    app_client, settings, fake_runpod, short, tmp_path
):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c, fr = app_client, fake_runpod
    c.put("/api/runners/runpod", json={"api_key": "rp_fake_test_key", "budget": 2, "monthly_cap": 1})
    e, rel, ids = setup_nb(c, settings, [
        "x = 41\nimport os\nprint('cwd', os.getcwd().endswith('/work'))",
        "import pathlib\npathlib.Path('outputs/r.txt').write_text('from the pod')\nx += 1\nprint('x', x)",
    ])  # fmt: skip

    # the drawer's numbers: the worst case is rate × deadline; the deadline must fit the per-run limit
    x = est(c, e, A4000, idle_minutes=30, deadline_minutes=240)
    assert x["ok"] and x["total"] == pytest.approx(0.17 * 4, abs=0.01), x
    assert x["session"] == {
        "idle_minutes": 30,
        "deadline_minutes": 240,
        "max_deadline_minutes": int(2 / 0.17 * 60),
    }
    long = est(c, e, A4000, idle_minutes=30, deadline_minutes=24 * 60)
    assert not long["ok"] and "allows up to" in long["reason"], long
    assert c.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": e}, "provider": "runpod",
                                             "session": {"deadline_minutes": 5}}).status_code == 422  # fmt: skip

    # no confirmation, no pod; then the confirmed worst case is held from the insert
    r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={"runner_id": "runpod"})
    assert r.status_code == 409 and "confirmation" in r.text
    r = start(c, e, rel, x)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert row(settings, sid)["cost_estimate"] == pytest.approx(x["total"])
    assert est(c, e, A4000, idle_minutes=30, deadline_minutes=60)["month_spent"] >= x["total"]  # committed

    # the cap counts the live session: a second notebook's session doesn't fit under $1.00
    rel2 = c.post(f"/api/experiments/{e}/notebooks", json={"name": "second"}).json()["path"]
    r = start(c, e, rel2, x)
    assert r.status_code == 409 and "notebook sessions" in r.text, r.text
    # the runner can't be removed under a live session
    assert c.delete("/api/runners/runpod").status_code == 409

    k = kernel_is(c, e, rel, "idle", 600)
    folder = settings.home / "experiments" / e
    assert k, (folder / ".paperpath" / "kernels" / sid / "session.log").read_text()[-3000:]
    assert k["paid"] and k["machine"] == "RTX A4000" and k["price_per_hr"] == pytest.approx(0.17), k
    assert k["runner"] == "RunPod" and k["idle_limit_s"] == 1800
    s = row(settings, sid)
    pod_id, base = s["ref"]["pod_id"], tmp_path / "pods" / s["ref"]["pod_id"]
    # the kernel ends before its pod, leaving time to pull and sync
    assert datetime.fromisoformat(s["deadline_at"]) < datetime.fromisoformat(s["ref"]["deadline"])
    run(c, e, rel, ids[0])
    assert wait(lambda: "cwd True" in text(nb(c, e, rel)["cells"][0]), 60)
    assert time.time() - (base / ".heartbeat").stat().st_mtime < 3  # every poll touches it

    # PaperPath closes for longer than the dead-man's idle limit and grace: the live supervisor keeps the pod
    c.__exit__(None, None, None)
    time.sleep(runpod.IDLE_S + runpod.GRACE_S + 4)
    assert pod(fr, pod_id)["status"] == "RUNNING", (base / "pod.log").read_text()
    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}) as c2:  # fmt: skip
        assert kernel_is(c2, e, rel, "idle", 60)
        time.sleep(2)  # the boot sweep has run: it spared the live session's pod
        assert not deletes(fr, pod_id) and pod(fr, pod_id)["status"] == "RUNNING"
        run(c2, e, rel, ids[1])  # the same kernel: x is still 41
        assert wait(lambda: "x 42" in text(nb(c2, e, rel)["cells"][1]), 60)
        runs = c2.get("/api/runs").json()
        mine = next(r for r in runs["runs"] if r["id"] == sid)
        assert (
            mine["kind"] == "notebook"
            and mine["status"] == "running"
            and mine["remote"]["gpu"] == "RTX A4000"
        )

        # Stop: outputs/ comes back, then the pod is terminated and billed
        assert c2.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        assert wait(lambda: row(settings, sid)["ref"].get("terminated"), 60)
        s = row(settings, sid)
        assert s["status"] == "ended" and s["end_reason"] == "stopped"
        assert (folder / "sessions" / sid / "outputs" / "r.txt").read_text() == "from the pod"
        assert s["ref"]["pulled"] == ["r.txt"] and s["ref"].get("released_at")
        assert wait(lambda: pod(fr, pod_id)["status"] == "TERMINATED", 10)
        assert s["cost_actual"] and s["cost_actual"] <= x["total"]
        spent = c2.get("/api/runs").json()
        assert spent["spent"]["runpod"] == pytest.approx(s["cost_actual"], abs=1e-4)
        mine = next(r for r in spent["runs"] if r["id"] == sid)
        assert mine["status"] == "ended" and mine["end_reason"] == "stopped" and mine["seconds"] > 0
        entry = next(
            j
            for j in c2.get("/api/journal", params={"experiment_id": e}).json()["entries"]
            if j["kind"] == "session"
        )
        assert entry["session"]["machine"] == "RTX A4000" and entry["session"]["cost"] == pytest.approx(
            s["cost_actual"]
        )
        assert (
            c2.delete("/api/runners/runpod").status_code == 200
        )  # nothing live: archived (its history stays)


def test_runpod_kernel_idles_out_while_closed_pod_ends_after_grace_billed_to_then(
    app_client, settings, fake_runpod, short, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c, fr = app_client, fake_runpod
    c.put("/api/runners/runpod", json={"api_key": "rp_fake_test_key", "budget": 5, "monthly_cap": 10})
    e, rel, _ids = setup_nb(c, settings, ["print('hello')"])
    x = est(c, e, A100, idle_minutes=30, deadline_minutes=60)
    orig = remote_runs.session_limits
    monkeypatch.setattr(
        remote_runs, "session_limits", lambda raw: {**orig(raw), "idle_s": 40}
    )  # a 40 s idle limit: long enough to see it idle and close PaperPath first, even on a loaded machine
    sid = start(c, e, rel, x).json()["id"]
    log = settings.home / "experiments" / e / ".paperpath" / "kernels" / sid / "session.log"
    assert kernel_is(c, e, rel, "idle", 600), (
        nb(c, e, rel)["kernel"],
        log.read_text()[-3000:] if log.exists() else "",
    )
    s = row(settings, sid)
    pod_id, base = s["ref"]["pod_id"], tmp_path / "pods" / s["ref"]["pod_id"]

    c.__exit__(None, None, None)  # nobody watching: the kernel idles out, and the pod follows a grace later
    assert wait(lambda: pod(fr, pod_id)["status"] == "TERMINATED", 120), (base / "pod.log").read_text()
    assert "not collected" in (base / "pod.log").read_text(), (pod(fr, pod_id), deletes(fr, pod_id))
    state = json.loads((base / "kernels" / sid / "state.json").read_text())
    assert state["end_reason"] == "idle"
    ended = datetime.fromisoformat(pod(fr, pod_id)["endedAt"].replace("Z", "+00:00")).timestamp()
    assert runpod.GRACE_S - 1 <= ended - state["ended_at"] <= runpod.GRACE_S + 8
    time.sleep(12)  # PaperPath is opened well after the pod ended

    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}) as c2:  # fmt: skip
        assert wait(lambda: row(settings, sid)["ref"].get("terminated"), 60)
        s = row(settings, sid)
        assert s["end_reason"] == "idle" and not s["ref"].get("released_at")  # it was gone: nothing to stop
        assert not deletes(fr, pod_id)
        bound = datetime.fromisoformat(s["ref"]["bill_bound"]).timestamp()
        assert bound == pytest.approx(state["ended_at"] + runpod.GRACE_S, abs=0.01)
        started = datetime.fromisoformat(s["started_at"]).timestamp()
        assert s["cost_actual"] == pytest.approx(round(1.64 * (bound - started) / 3600, 4), abs=2e-4)
        assert s["cost_actual"] < 1.64 * (time.time() - started) / 3600 - 0.003  # not billed to now
        assert c2.get("/api/runs").json()["spent"]["runpod"] == pytest.approx(s["cost_actual"], abs=1e-4)


def test_a_lost_pod_is_billed_to_its_idle_end_when_nothing_was_queued(
    app_client, settings, fake_runpod, short
):
    """§R 12: a pod that can't be reached, and that RunPod says is gone, is lost. Idle when last seen (nothing
    queued), its billing stops at the last activity + the idle limit + the grace; with a cell queued, at
    billed_until (here: now)."""
    from datetime import UTC, timedelta

    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c = app_client
    c.put("/api/runners/runpod", json={"api_key": "rp_fake_test_key"})
    e, rel, _ids = setup_nb(c, settings, ["print(1)"])
    rel2 = c.post(f"/api/experiments/{e}/notebooks", json={"name": "queued"}).json()["path"]
    h = c.get(f"/api/experiments/{e}").json()["nb_env"]["hash"]
    c.__exit__(None, None, None)
    now = datetime.now(UTC)
    started, last = now - timedelta(hours=3), now - timedelta(hours=2, minutes=50)
    ref = {"kind": "runpod", "runner_id": "runpod", "spawned": True, "grace_s": 600, "gpu": "RTX A4000", "pod_id": "gone1",
           "deadline": (now + timedelta(hours=1)).isoformat(),
           "target": {"host": "127.0.0.1", "port": 1, "user": "root", "remote_dir": "pp"}}  # fmt: skip
    with sqlite3.connect(settings.db_path) as db:
        for sid, path in (("nbs-00000000000a", rel), ("nbs-00000000000b", rel2)):
            db.execute(
                "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, "
                "gen, started_at, last_activity_at, ref_json, deadline_at, price_per_hr, cost_estimate) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sid, e, path, "runpod", "runpod", "ready", h, 1800, 0, started.isoformat(), last.isoformat(),
                 json.dumps(ref), (now - timedelta(minutes=1)).isoformat(), 1.2, 4.8),
            )  # fmt: skip
        db.execute("INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) "
                   "VALUES ('nbs-00000000000b', 0, 0, 'b', 'c1', 'queued', ?)", (now.isoformat(),))  # fmt: skip
    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}):  # fmt: skip
        assert wait(lambda: all(row(settings, s)["end_reason"] == "lost" and row(settings, s)["cost_actual"]
                                for s in ("nbs-00000000000a", "nbs-00000000000b")), 60)  # fmt: skip
        idle, queued = row(settings, "nbs-00000000000a"), row(settings, "nbs-00000000000b")
        assert datetime.fromisoformat(idle["ref"]["bill_bound"]) == last + timedelta(seconds=1800 + 600)
        assert idle["cost_actual"] == pytest.approx(1.2 * (10 + 30 + 10) / 60, abs=1e-3)  # 50 min, not 3 h
        assert "bill_bound" not in queued["ref"]
        assert queued["cost_actual"] == pytest.approx(1.2 * 3, abs=0.01)  # to now: it may have been running
