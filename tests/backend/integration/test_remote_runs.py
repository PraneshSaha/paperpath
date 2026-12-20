"""M6 remote runs end to end (docs/phases/M6.md §4): a real ssh + rsync to a throwaway user-space sshd on
127.0.0.1, and the fake RunPod v2 API whose pods are that sshd. Nothing leaves this machine; no system
setting, ~/.ssh file or real RunPod account is touched."""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from tests.backend.fixtures import sshd
from tests.backend.integration.test_impl_api import install, level, settle, solution_of, wait_for, world  # noqa: F401
from tests.backend.integration.test_library_reader import wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.runners import base, envs, runpod

pytestmark = pytest.mark.skipif(
    envs.uv_binary() is None or not sshd.available(), reason="needs uv, /usr/sbin/sshd and rsync"
)


@pytest.fixture()
def host(tmp_path, monkeypatch):
    d = tmp_path / "sshd"
    sshd.start(d)
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    yield d
    sshd.stop(d)


def _ready_level(client, world) -> str:
    lid = client.post("/api/impl/node/n1/levels/1").json()["level_id"]
    wait_idle(client)
    lv = settle(client, lid)
    install(client, lv["env"]["hash"])
    wait_idle(client)
    assert settle(client, lid)["status"] == "ready"
    return lid


def _run(client, lid: str, timeout: float = 240, **body) -> dict:
    r = client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests", **body})
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    return wait_for(
        lambda: (
            (x := client.get(f"/api/impl/runs/{rid}").json())["status"]
            not in ("queued", "provisioning", "running")
            and x
        ),
        timeout,
        0.5,
    )


def _write(client, lid: str, files: dict[str, str]) -> None:
    for p, c in files.items():
        assert client.put(f"/api/impl/levels/{lid}/files", json={"path": p, "content": c}).status_code == 200


def test_ssh_host_add_test_run_stop_reattach(client, world, host, tmp_path):
    # an alias whose host key isn't known: a plain sentence, nothing accepted silently (before any connection
    # to the same address exists, since ssh shares connections per address)
    bad = client.post("/api/runners/ssh", json={"host": "pp-unknown"}).json()
    r = client.post(f"/api/runners/{bad['id']}/test").json()
    assert not r["ok"] and r["message"], r
    assert client.delete(f"/api/runners/{bad['id']}").json()["result"] == "deleted"

    # validation: no option injection or odd folders
    assert client.post("/api/runners/ssh", json={"host": "-oProxyCommand=x"}).status_code == 422
    assert client.post("/api/runners/ssh", json={"host": "h", "remote_dir": "../x"}).status_code == 422

    remote_dir = str(tmp_path / "remote")
    h = client.post(
        "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Test box", "remote_dir": remote_dir}
    ).json()
    t = client.post(f"/api/runners/{h['id']}/test").json()
    assert t["ok"], t

    lid = _ready_level(client, world)
    assert (
        client.put(f"/api/impl/levels/{lid}/runner", json={"runner_id": h["id"]}).json()["name"] == "Test box"
    )
    assert level(client, lid)["runner"]["kind"] == "ssh"

    # the skeleton fails there, as it does here; the env was built on the host first
    res = _run(client, lid)
    assert res["status"] == "failed" and res["result"]["total"] == 6 and res["result"]["passed"] == 0, res
    assert res["remote"]["kind"] == "ssh" and res["remote"]["host"] == sshd.ALIAS
    envs_dir, runs_dir = Path(remote_dir) / "envs", Path(remote_dir) / "runs"
    env_dirs = [p for p in envs_dir.iterdir() if p.is_dir()]
    assert len(env_dirs) == 1 and len(list(runs_dir.iterdir())) == 1
    env_state = {p: p.stat().st_mtime_ns for p in envs_dir.rglob("*")}

    # the answer passes: points as for a local run, the env on the host is reused untouched
    _write(client, lid, solution_of(1))
    res = _run(client, lid)
    assert res["status"] == "succeeded" and res["result"]["passed"] == 6, res
    assert {p: p.stat().st_mtime_ns for p in envs_dir.rglob("*")} == env_state
    assert len(list(runs_dir.iterdir())) == 2  # a fresh run folder per run
    assert level(client, lid)["points_awarded"] == 4

    # Stop: a run that would sleep a minute ends within seconds, its process group killed on the host
    _write(client, lid, {"ops.py": "import time\ntime.sleep(60)\n" + solution_of(1)["ops.py"]})
    rid = client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests"}).json()["run_id"]
    wait_for(lambda: "Running on" in "\n".join(client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    t0 = time.time()
    assert client.post(f"/api/impl/runs/{rid}/stop").status_code == 200
    res = wait_for(
        lambda: (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in ("running",) and x, 30, 0.3
    )
    assert res["status"] == "cancelled" and time.time() - t0 < 15, res

    # a restart while a run is going: the run keeps going on the host and is followed again
    _write(client, lid, {"ops.py": "import time\ntime.sleep(4)\n" + solution_of(1)["ops.py"]})
    rid = client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests"}).json()["run_id"]
    wait_for(lambda: "Running on" in "\n".join(client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    rt = client.app.app.state.runtime if hasattr(client.app, "app") else client.app.state.runtime
    mgr = rt.parts["impl"]
    ws = level(client, lid)["workspace_id"]
    portal = client.portal if hasattr(client, "portal") else None

    async def restart() -> int:
        mgr.closing = True
        task = mgr.tasks[f"ws:{ws}"]
        task.cancel()
        with __import__("contextlib").suppress(asyncio.CancelledError):
            await task
        mgr.closing = False
        return int(await mgr.remote.reattach())

    n = portal.call(restart) if portal else asyncio.run(restart())
    assert n == 1
    res = wait_for(
        lambda: (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in ("running",) and x, 60, 0.5
    )
    assert res["status"] == "succeeded" and res["result"]["passed"] == 6, res


# ---- RunPod on the fake API -----------------------------------------------------------------------------
def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = int(s.getsockname()[1])
    s.close()
    return p


@pytest.fixture()
def fake_runpod(host, tmp_path, monkeypatch):
    import uvicorn

    from paperpath.runners import fake_runpod as fr

    port = _free_port()
    fake = fr.Fake(host, str(tmp_path / "pods" / "{pod}"), boot_s=0.5)
    server = uvicorn.Server(uvicorn.Config(fr.app(fake), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    wait_for(lambda: server.started, 10, 0.05)
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    monkeypatch.setenv("PAPERPATH_RUNPOD_API", f"http://127.0.0.1:{port}/v2")
    monkeypatch.setenv("PAPERPATH_RUNPOD_REMOTE_DIR", str(tmp_path / "pods" / "{pod}"))
    yield {"url": f"http://127.0.0.1:{port}", "fake": fake}
    for p in list(fake.procs.values()):
        if p.returncode is None:
            p.terminate()
    server.should_exit = True
    th.join(5)


def _api(fr: dict, method: str, path: str, **kw):
    return httpx.request(
        method,
        fr["url"] + "/v2" + path,
        headers={"Authorization": "Bearer rp_fake_test_key"},
        timeout=10,
        **kw,
    )


def test_runpod_confirm_run_terminate_caps_deadman_orphans(client, world, fake_runpod, tmp_path):
    fr = fake_runpod
    # the key is write-only: only a hint comes back
    s = client.put(
        "/api/runners/runpod", json={"api_key": "rp_fake_test_key", "budget": 2, "monthly_cap": 10}
    ).json()
    assert s["has_key"] and "rp_fake_test_key" not in json.dumps(s)
    assert client.post("/api/runners/runpod/test").json()["ok"]
    # a GPU a cloud doesn't offer (price 0 in the live catalogue) is never priced at $0 for it
    g3070 = next(g for g in client.get("/api/runners/runpod/gpus").json()["gpus"] if g["name"] == "RTX 3070")
    assert g3070["secure"] is None and g3070["community"] == 0.13

    lid = _ready_level(client, world)
    client.put(f"/api/impl/levels/{lid}/runner", json={"runner_id": "runpod"})

    # no confirmation, no pod
    assert client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests"}).status_code == 409
    est = client.post(
        "/api/runs/estimate", json={"owner": {"kind": "level", "id": lid}, "provider": "runpod"}
    ).json()
    assert est["ok"] and est["price_per_hr"] == 0.17 and est["total"] <= 2 and est["max_minutes"] >= 16, est
    # a confirmation that showed less than the real total is refused
    low = {"gpu_id": est["gpu_id"], "count": 1, "cloud": "SECURE", "budget": 2, "total": 0}
    res = _run(client, lid, confirm=low)
    assert res["status"] == "failed" and "estimate changed" in res["result"]["error"]

    _write(client, lid, solution_of(1))
    ok = {**low, "total": est["total"]}
    res = _run(client, lid, confirm=ok)
    assert res["status"] == "succeeded" and res["result"]["passed"] == 6, res
    assert res["remote"]["kind"] == "runpod" and res["remote"]["terminated"], res["remote"]
    calls = httpx.get(fr["url"] + "/__calls").json()
    create = next(c for c in calls["calls"] if c["method"] == "POST" and c["path"] == "/v2/pods")["body"]
    rt = client.app.app.state.runtime if hasattr(client.app, "app") else client.app.state.runtime
    assert create["name"] == runpod.pod_name(
        res["id"], base.install_id(rt.settings.home)
    )  # M9a-3: install id
    assert create["restarts"] == {"policy": "NEVER", "terminateOnExit": True} and create["stopAt"]
    assert "mounts" not in create and set(create["env_keys"]) >= {"PUBLIC_KEY", "PP_DEADMAN", "PP_DEADLINE"}
    assert all(p["status"] == "TERMINATED" for p in calls["pods"])
    runs = client.get("/api/runs").json()
    assert runs["month_spent"] > 0 and runs["runs"][0]["runner_kind"] == "runpod"
    assert runs["spent"]["runpod"] == runs["month_spent"] and runs["spent"]["modal"] == 0  # per provider

    # the monthly cap refuses a run that could cross it
    client.put("/api/runners/runpod", json={"monthly_cap": 0.05})
    est = client.post(
        "/api/runs/estimate", json={"owner": {"kind": "level", "id": lid}, "provider": "runpod"}
    ).json()
    assert not est["ok"] and "month's" in est["reason"]
    client.put("/api/runners/runpod", json={"monthly_cap": 10})

    # the on-pod dead-man switch: past its deadline the main process exits and the pod is terminated
    env = {"PP_DEADMAN": runpod.DEADMAN, "PP_DEADLINE": str(time.time() + 2), "PP_IDLE_S": "600"}
    pid = _api(
        fr,
        "POST",
        "/pods",
        json={"name": "paperpath-run-aaaaaaaaaaaa", "gpu": {"id": "NVIDIA RTX A4000"}, "env": env},
    ).json()["id"]
    pod = wait_for(
        lambda: (p := _api(fr, "GET", f"/pods/{pid}").json())["status"] == "TERMINATED" and p, 20, 0.3
    )
    assert "terminateOnExit" in pod["endedReason"]
    # …and when nothing happens for the idle limit
    env = {"PP_DEADMAN": runpod.DEADMAN, "PP_DEADLINE": str(time.time() + 600), "PP_IDLE_S": "2"}
    pid = _api(
        fr,
        "POST",
        "/pods",
        json={"name": "paperpath-run-bbbbbbbbbbbb", "gpu": {"id": "NVIDIA RTX A4000"}, "env": env},
    ).json()["id"]
    wait_for(lambda: _api(fr, "GET", f"/pods/{pid}").json()["status"] == "TERMINATED", 20, 0.3)
    assert "idle" in (tmp_path / "pods" / pid / "pod.log").read_text()

    # orphan sweep: a paperpath-* pod with no live run is terminated; other pods are left alone
    env = {"PP_DEADMAN": "import time; time.sleep(600)"}
    orphan = _api(
        fr,
        "POST",
        "/pods",
        json={"name": "paperpath-run-cccccccccccc", "gpu": {"id": "NVIDIA RTX A4000"}, "env": env},
    ).json()["id"]
    mine = _api(
        fr, "POST", "/pods", json={"name": "my-notebook", "gpu": {"id": "NVIDIA RTX A4000"}, "env": env}
    ).json()["id"]
    wait_for(lambda: _api(fr, "GET", f"/pods/{orphan}").json()["status"] == "RUNNING", 10, 0.2)
    sw = client.post("/api/runners/runpod/sweep").json()
    assert [x["id"] for x in sw["terminated"]] == [orphan], sw
    assert _api(fr, "GET", f"/pods/{mine}").json()["status"] == "RUNNING"

    # notebook sessions (M9b-2a): a live session's pod is spared, a pod no session owns is terminated
    from paperpath.runners import runpod as rp

    inst = base.install_id(rt.settings.home)
    live_name, dead_name = rp.pod_name("nbs-aaaaaaaaaaaa", inst), rp.pod_name("nbs-bbbbbbbbbbbb", inst)
    _nb_session(client, rt, "nbs-aaaaaaaaaaaa", "runpod", "ready", {"name": live_name})
    kept = _api(
        fr, "POST", "/pods", json={"name": live_name, "gpu": {"id": "NVIDIA RTX A4000"}, "env": env}
    ).json()["id"]
    gone = _api(
        fr, "POST", "/pods", json={"name": dead_name, "gpu": {"id": "NVIDIA RTX A4000"}, "env": env}
    ).json()["id"]
    wait_for(lambda: _api(fr, "GET", f"/pods/{gone}").json()["status"] == "RUNNING", 10, 0.2)
    sw = client.post("/api/runners/runpod/sweep").json()
    assert [x["id"] for x in sw["terminated"]] == [gone], sw
    assert _api(fr, "GET", f"/pods/{kept}").json()["status"] == "RUNNING"
    _api(fr, "DELETE", f"/pods/{kept}")
    assert client.get("/api/runners").json()["runpod"]["has_key"]
    _api(fr, "DELETE", f"/pods/{mine}")


def _rp_exp(client, main: str) -> str:
    eid = client.post(
        "/api/experiments", json={"title": "RunPod check", "hypothesis": "", "paper_ids": []}
    ).json()["id"]
    client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": main})
    client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
    return eid


def _rp_est(client, eid: str, **kw) -> dict:
    r = client.post(
        "/api/runs/estimate", json={"owner": {"kind": "experiment", "id": eid}, "provider": "runpod", **kw}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _rp_wait(client, rid: str, timeout: float = 240) -> dict:
    return wait_for(
        lambda: (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in ("queued", "provisioning", "running") and x,
        timeout, 0.5,
    )  # fmt: skip


def test_runpod_runs_experiments_on_gpu_and_cpu_pods_and_checks_the_pod_price(client, world, fake_runpod):
    """§9.10.4: experiments on RunPod, as a GPU pod and as a CPU pod (cpu body, CPU image, disk within the cap);
    the default runner being RunPod still needs a confirmation (Fable 13); a pod priced above the estimate is
    terminated at once and the run refused (Fable 6)."""
    fr = fake_runpod
    client.put("/api/runners/runpod", json={"api_key": "rp_fake_test_key", "budget": 2, "monthly_cap": 10})
    eid = _rp_exp(client, "from pathlib import Path\nPath('outputs').mkdir(exist_ok=True)\n"
                          "Path('outputs/r.txt').write_text('ok')\nprint('done', flush=True)\n")  # fmt: skip
    assert client.post("/api/runners/runpod/default").json()["ok"]  # no runner on the experiment: the default
    assert client.post(f"/api/experiments/{eid}/run", json={}).status_code == 409  # no confirmation, no pod

    cpu = {"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 2}
    e = _rp_est(client, eid, machine=cpu)
    assert (
        e["ok"]
        and e["machine"] == cpu
        and e["price_per_hr"] == pytest.approx(0.06)
        and "CPU" in e["machine_name"]
    ), e
    assert {c["id"] for c in e["cpus"]} >= {"cpu3c"} and e["vcpus"][0] == 2
    assert client.get(f"/api/experiments/{eid}").json()["machines"] == {}  # estimates never save
    r = client.post(
        f"/api/experiments/{eid}/run", json={"confirm": {"machine": cpu, "budget": 2, "total": e["total"]}}
    )
    assert r.status_code == 200, r.text
    res = _rp_wait(client, r.json()["run_id"])
    assert res["status"] == "succeeded", (res["status"], res["log"][-12:])
    assert (
        res["remote"]["kind"] == "runpod" and res["remote"]["terminated"] and res["remote"]["machine"] == cpu
    )
    calls = httpx.get(fr["url"] + "/__calls").json()["calls"]
    body = [c for c in calls if c["method"] == "POST" and c["path"] == "/v2/pods"][-1]["body"]
    assert (
        body["cpu"] == {"id": "cpu3c", "vcpuCount": 2}
        and "gpu" not in body
        and body["image"] == runpod.CPU_IMAGE
    )
    assert body["disk"] <= 2 * 10 and body["cloud"] == "SECURE"
    assert client.get(f"/api/experiments/{eid}").json()["machines"]["runpod"] == cpu  # Start saved it

    # a GPU pod; the estimate defaults to the saved machine (CPU), so the choice is explicit
    assert _rp_est(client, eid)["machine_source"] == "saved"
    gpu = {"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE"}
    e = _rp_est(client, eid, machine=gpu)
    r = client.post(
        f"/api/experiments/{eid}/run", json={"confirm": {"machine": gpu, "budget": 2, "total": e["total"]}}
    )
    res = _rp_wait(client, r.json()["run_id"])
    assert res["status"] == "succeeded", (res["status"], res["log"][-12:])
    body = [
        c
        for c in httpx.get(fr["url"] + "/__calls").json()["calls"]
        if c["method"] == "POST" and c["path"] == "/v2/pods"
    ][-1]["body"]
    assert body["gpu"]["id"] == "NVIDIA RTX A4000" and "cpu" not in body and body["image"] == runpod.IMAGE

    # RunPod prices the pod higher than the catalogue said: terminated at once, run refused
    httpx.post(fr["url"] + "/__price?factor=1.5")
    r = client.post(
        f"/api/experiments/{eid}/run", json={"confirm": {"machine": gpu, "budget": 2, "total": e["total"]}}
    )
    res = _rp_wait(client, r.json()["run_id"])
    assert res["status"] == "failed" and "terminated" in res["result"]["error"], res["result"]
    pods = httpx.get(fr["url"] + "/__calls").json()["pods"]
    assert all(p["status"] == "TERMINATED" for p in pods), pods
    httpx.post(fr["url"] + "/__price?factor=1")


def _nb_session(client, rt, sid: str, provider: str, status: str, ref: dict | None = None) -> None:
    """A notebook session row holding a machine on `provider` (M9b-2a: the sweep spares live ones)."""
    import json as _json
    import sqlite3 as _sq

    eid = client.post(
        "/api/experiments", json={"title": f"nb {sid}", "hypothesis": "", "paper_ids": []}
    ).json()["id"]
    db = _sq.connect(rt.settings.db_path)
    db.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, "
        "started_at, ref_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            sid,
            eid,
            "a.ipynb",
            provider,
            provider,
            status,
            "0" * 16,
            1800,
            "2026-12-20T10:00:00+00:00",
            _json.dumps(ref or {}),
        ),
    )
    db.commit()
    db.close()
