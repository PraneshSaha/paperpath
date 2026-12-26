"""M9b-2b over SSH (docs/phases/M9b.md §9b.3, §9b.4, §9b.7): the user-space sshd is the host. A kernel
starts there (the session env installed by uv the first time), runs cells, gets pushed files and gives back
outputs/; PaperPath closing mid-cell reattaches with the output once; the host going away shows as
unreachable and then recovers; Stop pulls outputs/ and brings the volume home; a killed supervisor is lost;
idle and deadline end sessions; a host that refuses ends the start with the reason."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from tests.backend.fixtures import sshd
from tests.backend.fixtures.volumes import seed
from tests.backend.integration.test_kernels_api import kernel_is, nb, setup_nb, supervisor_pids, text, wait

from paperpath.runners import envs, remote
from paperpath.services import kernels
from paperpath.services import volumes as vol

pytestmark = pytest.mark.skipif(envs.uv_binary() is None or not sshd.available(), reason="needs uv and sshd")


@pytest.fixture
def host(tmp_path, monkeypatch):
    d = tmp_path / "sshd"
    port = sshd.start(d)
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    monkeypatch.setattr(kernels, "LOST_AFTER_S", 6.0)
    monkeypatch.setattr(kernels, "HEARTBEAT_S", 1.0)
    monkeypatch.setattr(kernels, "UNREACHABLE_S", 3.0)
    monkeypatch.setattr(kernels.SshLink, "delays", (0.3, 1.0, 1.5))
    yield d, port
    sshd.stop(d)
    with_master_gone()


def with_master_gone() -> None:
    """Close the shared ssh connection (as a dropped network would), so the next call connects anew."""
    t = remote.Target(host=sshd.ALIAS)
    subprocess.run(["ssh", *t.ssh_opts(), "-O", "exit", t.dest], capture_output=True)
    remote._masters.clear()


def start(c, e, rel, runner_id, **kw):
    r = c.post(
        f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={"runner_id": runner_id, **kw}
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def run(c, e, rel, cid):
    r = c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [cid]})
    assert r.status_code == 200, r.text


def test_ssh_kernel_runs_pushes_pulls_reattaches_and_stops(app_client, settings, host, tmp_path):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    d, port = host
    c = app_client
    remote_dir = tmp_path / "remote"
    box = c.post(
        "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
    ).json()
    w = "import os, pathlib\npathlib.Path('outputs/a.txt').write_text('from the host')\np = pathlib.Path(os.environ['PP_VOL_NBVOL'])\n(p / 'w.txt').write_text('kernel')\nprint(os.getcwd().endswith('/work'), sorted(x.name for x in p.iterdir()))"
    e, rel, ids = setup_nb(c, settings, [
        "import helper\nprint('helper', helper.X)",
        w,
        "import importlib\nimportlib.reload(helper)\nprint('helper', helper.X)",
        "import time\nprint('a', flush=True)\ntime.sleep(5)\nprint('b')",
        "import os\nprint(sorted(k for k in os.environ if 'KEY' in k or 'TOKEN' in k))",
    ])  # fmt: skip
    folder = settings.home / "experiments" / e
    (folder / "helper.py").write_text("X = 1\n")
    v = c.post("/api/volumes", json={"name": "nbvol"}).json()
    seed(settings.home, v["id"], 1, "seed.txt", "s")
    c.put(f"/api/experiments/{e}/volumes", json={"volumes": [{"volume_id": v["id"], "mode": "rw"}]})

    # start: free and immediate; the toolbar shows the host and steps until the kernel is idle
    sid = start(c, e, rel, box["id"])
    k = nb(c, e, rel)["kernel"]
    assert k["status"] == "starting" and k["runner"] == "Box" and k["kind"] == "ssh" and k["deadline_at"]
    k = kernel_is(c, e, rel, "idle", 600)
    assert k, (folder / ".paperpath" / "kernels" / sid / "session.log").read_text()[-2000:]
    assert (remote_dir / "kernels" / sid / "work" / "helper.py").is_file()  # the working copy is there

    run(c, e, rel, ids[0])
    assert wait(lambda: "helper 1" in text(nb(c, e, rel)["cells"][0]), 60)
    run(c, e, rel, ids[1])  # writes outputs/ and the volume, in work/ on the host
    out = wait(lambda: (t := text(nb(c, e, rel)["cells"][1])) and "w.txt" in t and t, 60)
    assert out and "True" in out and "seed.txt" in out
    run(c, e, rel, ids[4])
    assert wait(lambda: "[]" in text(nb(c, e, rel)["cells"][4]), 60)  # no keys or tokens in the kernel

    # Push files sends what changed; Pull outputs brings outputs/ into sessions/<id>/outputs/
    (folder / "helper.py").write_text("X = 2\n")
    r = c.post(f"/api/experiments/{e}/notebook/kernel/push", params={"path": rel})
    assert r.status_code == 200 and "helper.py" in r.json()["files"], r.text
    run(c, e, rel, ids[2])
    assert wait(lambda: "helper 2" in text(nb(c, e, rel)["cells"][2]), 60)
    r = c.post(f"/api/experiments/{e}/notebook/kernel/pull", params={"path": rel})
    assert r.status_code == 200 and r.json()["files"] == ["a.txt"], r.text
    assert (folder / "sessions" / sid / "outputs" / "a.txt").read_text() == "from the host"

    # PaperPath closes mid-cell; the kernel goes on; the next start follows it and applies the output once
    run(c, e, rel, ids[3])
    wait(lambda: nb(c, e, rel)["marks"].get(ids[3]) == "running", 30)
    c.__exit__(None, None, None)
    assert supervisor_pids(settings, sid)
    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}) as c2:  # fmt: skip
        v2 = wait(
            lambda: (x := nb(c2, e, rel)) and ids[3] not in x["marks"] and "b" in text(x["cells"][3]) and x,
            60,
        )
        assert v2 and text(v2["cells"][3]).count("a\n") == 1 and v2["kernel"]["status"] == "idle"

        # the host goes away: unreachable (not lost), then back
        sshd.stop(d)
        with_master_gone()
        k = kernel_is(c2, e, rel, "unreachable", 30)
        assert k and k["error"]
        time.sleep(kernels.LOST_AFTER_S + 2)  # longer than the lost window: unreachable time doesn't count
        assert nb(c2, e, rel)["kernel"]["status"] == "unreachable"
        assert c2.post(f"/api/experiments/{e}/notebook/kernel/pull", params={"path": rel}).status_code == 502
        sshd.start(d, port)
        assert kernel_is(c2, e, rel, "idle", 30)

        # Stop: ended stopped, outputs/ pulled once, the volume's clone is its next version
        (remote_dir / "kernels" / sid / "work" / "outputs" / "b.txt").write_text("late")
        assert c2.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        assert wait(lambda: nb(c2, e, rel)["kernel"] is None, 30)
        assert wait(lambda: (folder / "sessions" / sid / "outputs" / "b.txt").is_file(), 30)
        assert wait(lambda: c2.get(f"/api/volumes/{v['id']}").json()["latest"] == 2, 60)
        assert (vol.version_dir(settings.home, v["id"], 2) / "w.txt").read_text() == "kernel"
        assert not wait(lambda: supervisor_pids(settings, sid), 5)
        j = c2.get("/api/journal", params={"experiment_id": e}).json()["entries"]
        s = next(x for x in j if x["kind"] == "session")
        assert s["session"]["end_reason"] == "stopped" and s["session"]["runner"] == "Box"
        assert {"a.txt", "b.txt"} <= set(s["session"]["pulled"])
        # with outputs/ home, its folder on the host is gone (the volume's copy under runs/ isn't touched)
        assert wait(lambda: not (remote_dir / "kernels" / sid).exists(), 30)
        assert (remote_dir / "kernels").is_dir()

        # a new kernel (the env is there now) whose supervisor is killed: lost, its outputs stale
        sid2 = start(c2, e, rel, box["id"])
        assert kernel_is(c2, e, rel, "idle", 120)
        run(c2, e, rel, ids[0])
        assert wait(lambda: nb(c2, e, rel)["cells"][0].get("session") == sid2, 60)
        for pid in supervisor_pids(settings, sid2):
            os.kill(pid, signal.SIGKILL)
        k = kernel_is(c2, e, rel, "lost", 60)
        assert k and k["end_reason"] == "lost" and nb(c2, e, rel)["marks"].get(ids[0]) == "stale"
        assert wait(lambda: not (remote_dir / "kernels" / sid2).exists(), 60)  # lost, but outputs/ came home


def test_ssh_kernel_idle_deadline_and_a_refused_start(app_client, settings, host, tmp_path, monkeypatch):
    c = app_client
    remote_dir = tmp_path / "remote"
    box = c.post(
        "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
    ).json()
    e, rel, ids = setup_nb(c, settings, ["import time\ntime.sleep(120)"])

    # idle: nothing runs, the kernel ends itself after its idle limit
    monkeypatch.setattr(kernels, "IDLE_S", 4)
    start(c, e, rel, box["id"])
    assert kernel_is(c, e, rel, "idle", 600)
    assert wait(lambda: nb(c, e, rel)["kernel"] is None, 60)
    with app_client_db(settings) as db:
        assert (
            db.execute("SELECT end_reason FROM notebook_sessions ORDER BY started_at DESC").fetchone()[0]
            == "idle"
        )
    assert wait(lambda: not any((remote_dir / "kernels").glob("nbs-*")), 30)  # its folder went with it

    # deadline: even with a cell running, it ends at the deadline
    monkeypatch.setattr(kernels, "IDLE_S", 3600)
    monkeypatch.setattr(kernels, "DEADLINE_S", 12)
    start(c, e, rel, box["id"])
    assert kernel_is(c, e, rel, "idle", 120)
    run(c, e, rel, ids[0])
    assert wait(lambda: nb(c, e, rel)["kernel"] is None, 60)
    with app_client_db(settings) as db:
        assert (
            db.execute("SELECT end_reason FROM notebook_sessions ORDER BY started_at DESC").fetchone()[0]
            == "deadline"
        )

    # a host nothing listens on: the start ends failed and the toolbar says why
    odd = c.post("/api/runners/ssh", json={"host": "127.0.0.1", "port": sshd._free_port(), "name": "Off",
                                           "remote_dir": str(remote_dir)}).json()  # fmt: skip
    start(c, e, rel, odd["id"])
    k = kernel_is(c, e, rel, "failed", 60)
    assert k and "Couldn't connect" in k["error"] and k["runner"] == "Off"
    # Modal and RunPod sessions aren't here yet
    r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={"runner_id": "modal"})
    assert r.status_code in (404, 409)


class app_client_db:
    def __init__(self, settings: object) -> None:
        self.path = Path(settings.db_path)  # type: ignore[attr-defined]

    def __enter__(self):
        import sqlite3

        self.db = sqlite3.connect(self.path)
        return self.db

    def __exit__(self, *a: object) -> None:
        self.db.close()


# ---- installs into the running kernel (docs/phases/M9b.md §9b.13) ------------------------------------------
def test_pip_in_a_cell_installs_into_a_host_kernel_and_stop_clears_it(
    app_client, settings, tmp_path, monkeypatch
):
    """The host's uv is pointed at hand-built wheels, offline (sshd's SetEnv reaches the supervisor), and the
    host's session env is this test's python (nothing is installed from anywhere)."""
    import sys

    from tests.backend.fixtures import ppzq_wheels

    wheels = ppzq_wheels.build(tmp_path / "wheels")
    d = tmp_path / "sshd"
    sshd.start(d, env=ppzq_wheels.offline_env(wheels, tmp_path / "uvcache"))
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    monkeypatch.setattr(kernels, "HEARTBEAT_S", 1.0)
    monkeypatch.setattr(kernels.SshLink, "delays", (0.3, 1.0, 1.5))
    try:
        c = app_client
        remote_dir = tmp_path / "remote"
        box = c.post(
            "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
        ).json()
        e, rel, ids = setup_nb(
            c, settings, ["%pip install ppzq-dep", "import ppzq_dep\nprint('ok', ppzq_dep.OK)"]
        )
        h = c.get(f"/api/experiments/{e}").json()["nb_env"]["hash"]
        env = remote_dir / "envs" / h
        (env / "bin").mkdir(parents=True)
        (env / "bin" / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (env / "bin" / "python").chmod(0o755)
        (env / ".ok").touch()  # the session env is "there"
        sid = start(c, e, rel, box["id"])
        assert kernel_is(c, e, rel, "idle", 120), nb(c, e, rel)["kernel"]
        run(c, e, rel, ids[0])
        v = wait(
            lambda: (v := nb(c, e, rel)) and v["cells"][0]["execution_count"] and not v["marks"] and v, 120
        )
        pip = [o for o in v["cells"][0]["outputs"] if o["k"] == "pip"]
        assert pip and pip[0]["items"][0]["status"] == "installed", v["cells"][0]["outputs"]
        assert (remote_dir / "kernels" / sid / "overlay" / "ppzq_dep").is_dir()
        assert "ppzq-dep" in (settings.home / "experiments" / e / "requirements.txt").read_text()
        run(c, e, rel, ids[1])
        assert wait(lambda: "ok True" in text(nb(c, e, rel)["cells"][1]), 60)
        assert c.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        assert wait(lambda: not (remote_dir / "kernels" / sid).exists(), 60)  # cleared, overlay and all
    finally:
        sshd.stop(d)
        with_master_gone()
