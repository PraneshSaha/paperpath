"""M9b-3 on Modal (docs/phases/M9b.md §9b.4a): FakeModal's session sandboxes run the real bridge and supervisor.
Requests go over the main process's stdin (an index the sandbox has seen is dropped, as on Modal), output comes
back only through commits of the sessions Volume. A notebook kernel there is confirmed like a paid run, gets its
output through a lost commit and a failed stdin write, survives PaperPath restarting (a fresh stdin writer
jumps its index), pushes files over stdin and pulls outputs/ through the Volume; Stop pulls, ends the sandbox,
drops its folder and bills it. A sandbox that ends under a live kernel is lost; the sweep drops orphaned
session folders."""

from __future__ import annotations

import json
import sqlite3
import time

import pytest
from tests.backend.integration.test_kernels_api import kernel_is, nb, setup_nb, text, wait

from paperpath.runners import fake_modal
from paperpath.services import kernels, remote_runs

TOKEN = {"token_id": fake_modal.TOKEN_ID, "token_secret": fake_modal.TOKEN_SECRET}
CPU = {"gpu": "", "cpu": 1, "memory_gib": 2}


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    root = tmp_path / "fake-modal"
    root.mkdir()
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    monkeypatch.setenv("PAPERPATH_MODAL_FAKE", str(root))
    monkeypatch.setattr(kernels, "RESEND_S", 2.0)
    monkeypatch.setattr(kernels, "MODAL_STALE_S", 4.0)
    monkeypatch.setattr(kernels, "MODAL_STOP_S", 30.0)
    monkeypatch.setattr(kernels, "UNREACHABLE_S", 2.0)
    monkeypatch.setattr(kernels.ModalLink, "delays", (0.3, 0.5, 1.0))
    fake_modal.CALLS.clear()
    remote_runs._ADAPTERS.clear()
    yield root
    for s in list(fake_modal.SANDBOXES.values()):  # nothing outlives a test
        s.kill()
    fake_modal.SANDBOXES.clear()
    fake_modal.STDIN_FAILS = 0
    remote_runs._ADAPTERS.clear()


def est(c, e, **session):
    r = c.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": e}, "provider": "modal",
                                           "machine": CPU, "session": session})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()


def start(c, e, rel, x):
    conf = {"machine": x["machine"], "budget": x["budget"], "total": x["total"], "session": {
        "idle_minutes": x["session"]["idle_minutes"], "deadline_minutes": x["session"]["deadline_minutes"]}}  # fmt: skip
    return c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel},
                  json={"runner_id": "modal", "confirm": conf})  # fmt: skip


def run(c, e, rel, cid):
    r = c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [cid]})
    assert r.status_code == 200, r.text


def cell(c, e, rel, i):
    return text(nb(c, e, rel)["cells"][i])


def row(settings, sid):
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as c:
        c.row_factory = sqlite3.Row
        r = dict(c.execute("SELECT * FROM notebook_sessions WHERE id = ?", (sid,)).fetchone())
        r["outbox"] = [tuple(x) for x in c.execute(
            "SELECT id, acked_at IS NOT NULL FROM notebook_outbox WHERE session_id = ? ORDER BY id", (sid,))]  # fmt: skip
    r["ref"] = json.loads(r["ref_json"] or "{}")
    return r


def alive():
    return [s.id for s in fake_modal.SANDBOXES.values() if s.proc.poll() is None]


def adapter():
    return remote_runs.modal_adapter()


def test_modal_kernel_runs_through_lost_commits_restarts_pushes_pulls_and_stops(app_client, settings, fake):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c = app_client
    c.put("/api/runners/modal", json={**TOKEN, "budget": 2, "monthly_cap": 10})
    e, rel, ids = setup_nb(c, settings, [
        "x = 41\nimport os\nprint('cwd', os.getcwd().endswith('/work'))",
        "import time\nfor i in range(6):\n    print('line', i, flush=True)\n    time.sleep(0.3)",
        "x += 1\nprint('x', x)",
        "print(open('data.txt').read())",
        "import pathlib\npathlib.Path('outputs/r.txt').write_text('from modal')\nprint('wrote')",
    ])  # fmt: skip
    folder = settings.home / "experiments" / e
    (folder / "data.txt").write_text("first")

    x = est(c, e, idle_minutes=30, deadline_minutes=60)
    assert x["ok"] and x["session"]["deadline_minutes"] == 60, x
    assert x["sandbox_timeout"] >= 60 * 60  # Modal's own limit is past the kernel's deadline
    r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={"runner_id": "modal"})
    assert r.status_code == 409 and "confirmation" in r.text
    r = start(c, e, rel, x)
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert row(settings, sid)["cost_estimate"] == pytest.approx(x["total"])
    log = folder / ".paperpath" / "kernels" / sid / "session.log"
    k = kernel_is(c, e, rel, "idle", 120)
    assert k, (nb(c, e, rel)["kernel"], log.read_text()[-3000:] if log.exists() else "")
    assert k["runner"] == "Modal" and k["paid"], k
    s = row(settings, sid)
    sb = s["ref"]["sandbox_id"]
    created = next(x for x in fake_modal.CALLS if x["op"] == "create")
    assert created["session"] and created["tags"] == {"paperpath": s["ref"]["install"], "session": sid}
    assert "_pp_mbridge.py" in created["args"][1]

    # cells run; streamed lines all arrive, in order
    run(c, e, rel, ids[0])
    assert wait(lambda: "cwd True" in cell(c, e, rel, 0), 60), log.read_text()[-2000:]
    run(c, e, rel, ids[1])
    assert wait(lambda: "line 5" in cell(c, e, rel, 1), 60)
    got = [ln for ln in cell(c, e, rel, 1).splitlines() if ln.startswith("line")]
    assert got == [f"line {i}" for i in range(6)], got

    # a commit that never lands, and a stdin write that fails: the output still comes (a later commit carries
    # it; the outbox sends the request again)
    adapter().drop_commits(2)
    fake_modal.STDIN_FAILS = 1
    run(c, e, rel, ids[2])
    assert wait(lambda: "x 42" in cell(c, e, rel, 2), 60), row(settings, sid)["outbox"]
    assert wait(lambda: all(a for _i, a in row(settings, sid)["outbox"]), 30)  # every message acknowledged

    # Push files: over stdin (an upload isn't seen inside a running sandbox)
    (folder / "data.txt").write_text("second")
    r = c.post(f"/api/experiments/{e}/notebook/kernel/push", params={"path": rel})
    assert r.status_code == 200 and "data.txt" in r.json()["files"], r.text  # (the notebook changed too)
    run(c, e, rel, ids[3])
    assert wait(lambda: "second" in cell(c, e, rel, 3), 60)
    again = c.post(f"/api/experiments/{e}/notebook/kernel/push", params={"path": rel}).json()["files"]
    assert "data.txt" not in again  # only what changed since the last push

    # PaperPath restarts: a fresh adapter (its stdin writer starts past the kept index), the same kernel
    index_before = row(settings, sid)["stdin_index"]
    assert index_before and index_before > 1
    c.__exit__(None, None, None)
    remote_runs._ADAPTERS.clear()
    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}) as c2:  # fmt: skip
        assert kernel_is(c2, e, rel, "idle", 60)
        time.sleep(1.5)  # the boot sweep has run: it spared the live session's sandbox and folder
        assert sb in alive()
        run(c2, e, rel, ids[2])  # the same kernel: x is 42, now 43
        assert wait(lambda: "x 43" in cell(c2, e, rel, 2), 60), row(settings, sid)
        assert row(settings, sid)["stdin_index"] > index_before + 1000

        # Pull outputs: the bridge copies outputs/ to the Volume and commits; then it's downloaded
        run(c2, e, rel, ids[4])
        assert wait(lambda: "wrote" in cell(c2, e, rel, 4), 60)
        r = c2.post(f"/api/experiments/{e}/notebook/kernel/pull", params={"path": rel})
        assert r.status_code == 200 and r.json()["files"] == ["r.txt"], r.text
        assert (folder / "sessions" / sid / "outputs" / "r.txt").read_text() == "from modal"

        # Stop: the kernel ends, the bridge's last pull is brought home, the sandbox ends and is billed, its
        # folder on the sessions Volume goes
        assert c2.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        assert wait(lambda: row(settings, sid)["ref"].get("terminated"), 60), log.read_text()[-2000:]
        s = row(settings, sid)
        assert s["status"] == "ended" and s["end_reason"] == "stopped", s
        assert s["ref"]["pulled"] == ["r.txt"]
        assert sb not in alive()
        assert any(x["op"] == "remove" and x["path"] == sid and x["install"].endswith("-sessions")
                   for x in fake_modal.CALLS)  # fmt: skip
        assert s["cost_actual"] is not None and 0 < s["cost_actual"] <= x["total"]
        assert c2.get("/api/runs").json()["spent"]["modal"] == pytest.approx(s["cost_actual"], abs=1e-4)
        entry = next(j for j in c2.get("/api/journal", params={"experiment_id": e}).json()["entries"]
                     if j["kind"] == "session")  # fmt: skip
        assert entry["session"]["cost"] == pytest.approx(s["cost_actual"])


def test_a_sandbox_that_ends_under_a_live_kernel_is_lost_and_orphan_folders_are_swept(
    app_client, settings, fake
):
    c = app_client
    c.put("/api/runners/modal", json={**TOKEN, "budget": 2, "monthly_cap": 10})
    e, rel, ids = setup_nb(c, settings, ["print('hi')"])
    x = est(c, e, idle_minutes=30, deadline_minutes=60)
    sid = start(c, e, rel, x).json()["id"]
    assert kernel_is(c, e, rel, "idle", 120)
    run(c, e, rel, ids[0])
    assert wait(lambda: "hi" in cell(c, e, rel, 0), 60)

    # an orphaned folder on the sessions Volume (a session PaperPath no longer knows), and Modal ends the
    # sandbox under the live kernel: Modal says it ended, so the kernel is lost (its output kept, stale)
    install = row(settings, sid)["ref"]["install"]
    orphan = fake / "volumes" / f"paperpath-{install}-sessions" / "nbs-0123456789ab"
    orphan.mkdir(parents=True)
    fake_modal.SANDBOXES[row(settings, sid)["ref"]["sandbox_id"]].kill()
    k = kernel_is(c, e, rel, "lost", 60)
    assert k and k["end_reason"] == "crashed", nb(c, e, rel)["kernel"]
    assert "hi" in cell(c, e, rel, 0)
    assert wait(lambda: row(settings, sid)["ref"].get("terminated"), 30)

    r = c.post("/api/runners/modal/sweep").json()
    assert r["checked"], r
    assert not orphan.exists() and orphan.with_name(orphan.name + ".removed").exists()


def test_volumes_dont_attach_to_modal_kernels_yet_and_the_estimate_is_for_a_session(
    app_client, settings, fake
):
    c = app_client
    c.put("/api/runners/modal", json={**TOKEN, "budget": 1, "monthly_cap": 10})
    e, rel, _ids = setup_nb(c, settings, ["print(1)"])
    long = est(c, e, idle_minutes=30, deadline_minutes=24 * 60)
    assert long["session"]["max_deadline_minutes"] < 24 * 60
    x = est(c, e, idle_minutes=30, deadline_minutes=60)
    assert x["ok"] and x["total"] == pytest.approx(x["price_per_hr"] * (60 + 2) / 60, abs=0.01), x

    v = c.post("/api/volumes", json={"name": "nbvol"}).json()
    c.put(f"/api/experiments/{e}/volumes", json={"volumes": [{"volume_id": v["id"], "mode": "ro"}]})
    r = start(c, e, rel, x)
    assert r.status_code == 409 and "Modal gets volumes next" in r.text, r.text
    assert not [x for x in fake_modal.CALLS if x["op"] == "create"]  # nothing was started, nothing held
    assert est(c, e, idle_minutes=30, deadline_minutes=60)["month_spent"] == 0


# ---- installs into the running kernel (docs/phases/M9b.md §9b.13) ------------------------------------------
def test_installs_reach_a_modal_kernel_over_stdin(app_client, settings, fake, tmp_path, monkeypatch):
    """A `%pip` cell and the notice's Install, through the outbox and the bridge; uv isn't at the image's
    /.uv/uv here, so the kernel falls back to the one on its PATH (pointed at hand-built wheels, offline)."""
    import shutil

    from tests.backend.fixtures import ppzq_wheels

    if not shutil.which("uv"):
        pytest.skip("uv isn't installed")
    wheels = ppzq_wheels.build(tmp_path / "wheels")
    for k, v in ppzq_wheels.offline_env(wheels, tmp_path / "uvcache").items():
        monkeypatch.setenv(k, v)
    c = app_client
    c.put("/api/runners/modal", json={**TOKEN, "budget": 2, "monthly_cap": 10})
    e, rel, ids = setup_nb(
        c, settings, ["%pip install ppzq-dep", "import ppzq_dep, ppzq_tool\nprint('both', ppzq_dep.OK)"]
    )
    r = start(c, e, rel, est(c, e, idle_minutes=30, deadline_minutes=60))
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert kernel_is(c, e, rel, "idle", 120)
    cfg = json.loads(
        (settings.home / "experiments" / e / ".paperpath" / "kernels" / sid / "config.json").read_text()
    )
    assert cfg["uv"] == "/.uv/uv"
    run(c, e, rel, ids[0])
    v = wait(lambda: (v := nb(c, e, rel)) and v["cells"][0]["execution_count"] and not v["marks"] and v, 120)
    pip = [o for o in v["cells"][0]["outputs"] if o["k"] == "pip"]
    assert pip and pip[0]["items"][0]["status"] == "installed", v["cells"][0]["outputs"]
    folder = settings.home / "experiments" / e
    assert "ppzq-dep" in (folder / "requirements.txt").read_text()
    # the notice's Install: the lines travel as `pkgs` through the bridge
    now = (folder / "requirements.txt").read_text()
    c.put(f"/api/experiments/{e}/file", json={"path": "requirements.txt", "text": now + "ppzq-tool\n"})
    r = c.post(f"/api/experiments/{e}/notebook/kernel/install", params={"path": rel})
    assert r.status_code == 200 and r.json() == {"queued": ["ppzq-tool"]}, r.text
    k = wait(
        lambda: (k := nb(c, e, rel)["kernel"]) and (k.get("install") or {}).get("state") == "done" and k, 120
    )
    assert k and k["install"]["result"]["items"][0]["status"] == "installed" and k["reqs"] is None
    run(c, e, rel, ids[1])
    assert wait(lambda: "both True" in cell(c, e, rel, 1), 60)
    assert c.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
    assert wait(lambda: nb(c, e, rel)["kernel"] is None, 60)
