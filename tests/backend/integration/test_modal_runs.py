"""M9a-3 (docs/phases/M9a.md §9.3, §9.7): Modal runs on FakeModal (runners/fake_modal.py).

An exercise end to end (confirm, image, Volume, sandbox tagged before it exists, result, cost, folder
dropped); refused without a confirmation, over a changed estimate, over the per-run limit and the monthly
cap; an experiment with outputs and its journal entry; stop; PaperPath closed mid-run → reattach → finish;
closed past the deadline → timed_out, charged at most to the deadline; the sweep (ours ended, another
install's untouched); outputs over the cap stay on the Volume.
"""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import time
from pathlib import Path

import pytest
from tests.backend.integration.test_impl_api import install, level, settle, solution_of, wait_for, world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401
from tests.backend.integration.test_remote_runs import _ready_level, _write

from paperpath.runners import base, fake_modal, machines, modal_client, runpod

TOKEN = {"token_id": fake_modal.TOKEN_ID, "token_secret": fake_modal.TOKEN_SECRET}
LIVE = ("queued", "provisioning", "running")


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    root = tmp_path / "fake-modal"
    root.mkdir()
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    monkeypatch.setenv("PAPERPATH_MODAL_FAKE", str(root))
    fake_modal.CALLS.clear()
    yield root
    for s in list(fake_modal.SANDBOXES.values()):  # nothing outlives a test
        s.kill()
    fake_modal.SANDBOXES.clear()


def _rt(client):
    return client.app.app.state.runtime if hasattr(client.app, "app") else client.app.state.runtime


def _wait_end(client, rid: str, timeout: float = 120) -> dict:
    return wait_for(
        lambda: (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in LIVE and x, timeout, 0.4
    )


def _est(client, kind: str, oid: str, **kw) -> dict:
    r = client.post(
        "/api/runs/estimate", json={"owner": {"kind": kind, "id": oid}, "provider": "modal", **kw}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _confirm(e: dict) -> dict:
    return {"gpu_id": e["gpu_id"], "budget": e["budget"], "total": e["total"]}


def _alive() -> list[str]:
    return [s.id for s in fake_modal.SANDBOXES.values() if s.proc.poll() is None]


def test_modal_exercise_confirm_run_cost_limits_and_sweep(client, world, fake, tmp_path):
    # the token is write-only: only a hint of its ID comes back
    s = client.put("/api/runners/modal", json={**TOKEN, "gpu": "T4", "budget": 2, "monthly_cap": 10}).json()
    assert (
        s["has_token"]
        and fake_modal.TOKEN_SECRET not in json.dumps(s)
        and fake_modal.TOKEN_ID not in json.dumps(s)
    )
    t = client.post("/api/runners/modal/test").json()
    assert t["ok"] and "fake-workspace" in t["message"]
    assert client.get("/api/runners").json()["modal"]["workspace"] == "fake-workspace"

    lid = _ready_level(client, world)
    client.put(f"/api/impl/levels/{lid}/runner", json={"runner_id": "modal"})

    # no confirmation, no sandbox
    assert client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests"}).status_code == 409
    e = _est(client, "level", lid)
    rate = machines.modal_rates(machines.modal_machine({"gpu": "T4"}))["per_s"]
    assert e["ok"] and e["gpu_id"] == "T4" and e["price_per_hr"] == pytest.approx(rate * 3600, rel=1e-3)
    assert e["total"] <= 2 and e["sandbox_timeout"] >= 60 + modal_client.MARGIN_S - 1, e
    # a confirmation that showed less than the real total starts nothing
    r = client.post(
        f"/api/impl/levels/{lid}/run", json={"kind": "tests", "confirm": {**_confirm(e), "total": 0}}
    )
    res = _wait_end(client, r.json()["run_id"])
    assert res["status"] == "failed" and "estimate changed" in res["result"]["error"]
    assert not [c for c in fake_modal.CALLS if c["op"] in ("build_image", "create")]

    # the run: image built, folder on the Volume, sandbox tagged, result back, sandbox ended, cost recorded
    _write(client, lid, solution_of(1))
    rid = client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests", "confirm": _confirm(e)}).json()[
        "run_id"
    ]
    res = _wait_end(client, rid)
    assert res["status"] == "succeeded" and res["result"]["passed"] == 6, (res["status"], res["log"][-15:])
    assert res["remote"]["kind"] == "modal" and res["remote"]["terminated"]
    install_id = base.install_id(_rt(client).settings.home)
    ops = [c["op"] for c in fake_modal.CALLS]
    assert (
        ops.index("build_image") < ops.index("upload") < ops.index("create")
    )  # image, then folder, then sandbox
    create = next(c for c in fake_modal.CALLS if c["op"] == "create")
    assert create["tags"] == {"paperpath": install_id, "run": rid} and create["gpu"] == "T4"
    assert create["timeout"] == e["sandbox_timeout"]  # Modal's hard limit = what the confirmation showed
    assert not _alive()
    vol = fake / "volumes" / f"paperpath-{install_id}" / "runs"
    assert (
        not (vol / rid).exists() and (vol / f"{rid}.removed").is_dir()
    )  # its folder is dropped after the pull
    run = json.loads((vol / f"{rid}.removed" / "run.json").read_text())
    assert run["timeout_s"] <= create["timeout"] - modal_client.MARGIN_S  # the wrapper stops first
    assert any("Building the image" in x for x in res["log"]) and level(client, lid)["points_awarded"] == 4
    runs = client.get("/api/runs").json()
    assert runs["runs"][0]["runner_kind"] == "modal" and 0 < runs["spent"]["modal"] <= e["total"]
    assert set(runs["spent"]) == {"runpod", "modal"}

    # the per-run limit and the monthly cap refuse a run that could cross them
    client.put("/api/runners/modal", json={"monthly_cap": 0.001})
    e2 = _est(client, "level", lid)
    assert not e2["ok"] and "month's" in e2["reason"]
    client.put("/api/runners/modal", json={"monthly_cap": 10})
    e3 = _est(client, "level", lid, gpu_id="H100", budget=0.01)
    assert not e3["ok"] and "not enough" in e3["reason"]
    r = client.post(f"/api/impl/levels/{lid}/run", json={"kind": "tests", "confirm": _confirm(e3)})
    assert _wait_end(client, r.json()["run_id"])["status"] == "failed"

    # the sweep: this install's sandbox with no live run is ended; another install's is listed, untouched
    fm = fake_modal.FakeModal(fake, fake_modal.TOKEN_ID, fake_modal.TOKEN_SECRET)
    sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
    mine = fm.create(install=install_id, image=None, args=sleep, workdir=str(tmp_path),
                     tags={"paperpath": install_id, "run": "run-aaaaaaaaaaaa"}, timeout=300, gpu=None, cpu=(0.125, 1.0), memory=(1024, 1024))  # fmt: skip
    theirs = fm.create(install="f" * 12, image=None, args=sleep, workdir=str(tmp_path),
                       tags={"paperpath": "f" * 12, "run": "run-bbbbbbbbbbbb"}, timeout=300, gpu=None, cpu=(0.125, 1.0), memory=(1024, 1024))  # fmt: skip
    sw = client.post("/api/runners/modal/sweep").json()
    assert [x["id"] for x in sw["terminated"]] == [mine] and [x["id"] for x in sw["others"]] == [theirs], sw
    wait_for(lambda: _alive() == [theirs], 10, 0.2)
    assert client.get("/api/runners").json()["modal"]["last_sweep"]["checked"]

    # notebook sessions (M9b-2a): a live session's sandbox is spared, an ended session's is ended
    _nb_session(client, _rt(client), "nbs-aaaaaaaaaaaa", "modal", "ready")
    _nb_session(client, _rt(client), "nbs-bbbbbbbbbbbb", "modal", "ended")
    kept = fm.create(install=install_id, image=None, args=sleep, workdir=str(tmp_path),
                     tags={"paperpath": install_id, "session": "nbs-aaaaaaaaaaaa"}, timeout=300, gpu=None, cpu=(0.125, 1.0), memory=(1024, 1024))  # fmt: skip
    gone = fm.create(install=install_id, image=None, args=sleep, workdir=str(tmp_path),
                     tags={"paperpath": install_id, "session": "nbs-bbbbbbbbbbbb"}, timeout=300, gpu=None, cpu=(0.125, 1.0), memory=(1024, 1024))  # fmt: skip
    sw = client.post("/api/runners/modal/sweep").json()
    assert [x["id"] for x in sw["terminated"]] == [gone], sw
    wait_for(lambda: sorted(_alive()) == sorted([theirs, kept]), 10, 0.2)


MAIN = """from pathlib import Path
import json, os, sys, time
time.sleep(float(os.environ.get("PP_SLEEP", "0") or 0))
Path("outputs").mkdir(exist_ok=True)
Path("outputs/result.json").write_text(json.dumps({"device": os.environ.get("PAPERPATH_DEVICE")}))
print("done on", os.environ.get("PAPERPATH_DEVICE"))
"""


def _exp(client, main: str = MAIN) -> str:
    eid = client.post(
        "/api/experiments", json={"title": "Modal check", "hypothesis": "It runs.", "paper_ids": []}
    ).json()["id"]
    assert (
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": main}).status_code == 200
    )
    assert (
        client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""}).status_code
        == 200
    )
    assert client.patch(f"/api/experiments/{eid}", json={"runner_id": "modal"}).status_code == 200
    return eid


def _start(client, eid: str) -> str:
    e = _est(client, "experiment", eid)
    assert e["ok"], e
    r = client.post(f"/api/experiments/{eid}/run", json={"confirm": _confirm(e)})
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def test_modal_experiment_outputs_stop_reattach_and_deadline(client, world, fake, monkeypatch):
    client.put("/api/runners/modal", json={**TOKEN, "gpu": "", "budget": 2, "monthly_cap": 10})
    eid = _exp(client)
    assert client.post(f"/api/experiments/{eid}/run", json={}).status_code == 409  # paid: confirm first

    # a run: outputs come back into the experiment's folder, and the journal gets its entry
    rid = _start(client, eid)
    res = _wait_end(client, rid)
    assert res["status"] == "succeeded", res["log"][-12:]
    out = _rt(client).settings.home / "experiments" / eid / "runs" / rid / "outputs" / "result.json"
    assert json.loads(out.read_text()) == {"device": "cpu"}
    ents = client.get(f"/api/journal?experiment_id={eid}").json()["entries"]
    assert (
        ents[0]["kind"] == "run"
        and ents[0]["run"]["runner_kind"] == "modal"
        and ents[0]["run"]["cost"] is not None
    )

    # stop: SIGTERM to the wrapper, which writes its state; the sandbox is ended
    client.put(
        f"/api/experiments/{eid}/file", json={"path": "main.py", "text": "import time\ntime.sleep(90)\n"}
    )
    rid = _start(client, eid)
    wait_for(lambda: any("Sandbox" in x for x in client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    time.sleep(1)
    t0 = time.time()
    assert client.post(f"/api/impl/runs/{rid}/stop").status_code == 200
    res = _wait_end(client, rid, 60)
    assert res["status"] == "cancelled" and time.time() - t0 < 30, (res["status"], res["log"][-8:])
    assert not _alive()
    # the kill ends the sandbox under the exec stream (Modal then raises a connection error): that counts as
    # delivered, said once, never re-sent (found by the live smoke run)
    assert "Stopping…" in res["log"] and sum(c["op"] == "exec" for c in fake_modal.CALLS) == 1, res["log"][
        -6:
    ]

    mgr = _rt(client).parts["impl"]
    portal = client.portal if hasattr(client, "portal") else None

    async def close() -> None:  # PaperPath closes: the run stays live on Modal
        mgr.closing = True
        task = mgr.tasks[f"exp:{eid}"]
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        mgr.closing = False

    async def reopen() -> int:
        return int(await mgr.remote.reattach())

    def call(f):
        return portal.call(f) if portal else asyncio.run(f())

    # closed mid-run → reopened → followed again → finished
    client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": MAIN.replace('"0"', '"4"')})
    rid = _start(client, eid)
    wait_for(lambda: any("Sandbox" in x for x in client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    call(close)
    assert client.get(f"/api/impl/runs/{rid}").json()["status"] == "running"
    assert call(reopen) == 1
    res = _wait_end(client, rid)
    assert res["status"] == "succeeded", res["log"][-8:]

    # closed past the deadline: Modal's own timeout killed it (no state) → timed_out, charged at most to it
    from paperpath.services import remote_runs

    real = remote_runs.estimate_for

    async def short(db, owner, provider, body, exclude=None):
        return {**await real(db, owner, provider, body, exclude), "sandbox_timeout": 3}

    monkeypatch.setattr(remote_runs, "estimate_for", short)
    client.put(
        f"/api/experiments/{eid}/file", json={"path": "main.py", "text": "import time\ntime.sleep(90)\n"}
    )
    rid = _start(client, eid)
    wait_for(lambda: any("Sandbox" in x for x in client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    call(close)
    wait_for(lambda: not _alive(), 20, 0.3)
    call(reopen)
    res = _wait_end(client, rid, 60)
    assert res["status"] == "timed_out", (res["status"], res["log"][-8:])
    with _rt(client).db.read() as c:
        price, started, ref = c.execute(
            "SELECT price_per_hr, started_at, remote_ref_json FROM impl_runs WHERE id = ?", (rid,)
        ).fetchone()
    ref = json.loads(ref)
    from datetime import datetime

    def ts(x):
        return datetime.fromisoformat(x.replace("Z", "+00:00"))

    assert res["cost_actual"] <= runpod.cost_of(price, ts(started), ts(ref["deadline"])) + 1e-9

    # outputs over the cap stay on the Volume
    be = mgr.remote.backends["modal"]
    install_id = base.install_id(_rt(client).settings.home)
    d = fake / "volumes" / f"paperpath-{install_id}" / "runs" / "run-cccccccccccc" / "outputs"
    d.mkdir(parents=True)
    (d / "small.txt").write_text("ok")
    (d / "big.bin").write_bytes(b"0" * (2 * 1024 * 1024))
    h = be.target({"run_id": "run-cccccccccccc", "install": install_id})
    dst = Path(_rt(client).settings.home) / "pulled"
    assert call(lambda: be.pull(h, "run-cccccccccccc", "outputs/", dst, max_mb=1))
    assert (dst / "small.txt").read_text() == "ok" and not (dst / "big.bin").exists()


def test_monthly_cap_counts_what_live_runs_could_still_cost(client, world, fake):
    """§9.10.7 Fable 1: each run fits the cap alone; started back to back, the second is refused at once, before
    anything is built or created, because the first run's confirmed total is held against the cap."""
    client.put("/api/runners/modal", json={**TOKEN, "gpu": "", "budget": 2, "monthly_cap": 10})
    slow = "import time\ntime.sleep(60)\n"
    a, b = _exp(client, slow), _exp(client, slow)
    ea = _est(client, "experiment", a)
    client.put("/api/runners/modal", json={"monthly_cap": round(ea["total"] * 1.5, 4)})
    ea, eb = _est(client, "experiment", a), _est(client, "experiment", b)
    assert ea["ok"] and eb["ok"], (ea, eb)  # each alone fits
    ra = client.post(f"/api/experiments/{a}/run", json={"confirm": _confirm(ea)})
    assert ra.status_code == 200, ra.text
    creates = sum(c["op"] == "create" for c in fake_modal.CALLS)
    rb = client.post(f"/api/experiments/{b}/run", json={"confirm": _confirm(eb)})
    assert rb.status_code == 409 and "held by live runs" in rb.text, rb.text
    assert client.get(f"/api/experiments/{b}").json()["live_run"] is None  # nothing inserted for b
    # the drawer now says so too
    eb2 = _est(client, "experiment", b)
    assert not eb2["ok"] and eb2["month_spent"] >= ea["total"] - 1e-6, eb2
    assert sum(c["op"] == "create" for c in fake_modal.CALLS) <= creates + 1  # b never reached Modal
    client.post(f"/api/impl/runs/{ra.json()['run_id']}/stop")
    _wait_end(client, ra.json()["run_id"], 60)


def test_modal_machine_is_chosen_saved_on_start_and_kept_by_the_run(client, world, fake):
    """§9.10: an estimate never saves (Fable 12); Start saves the confirmed machine; the sandbox reserves
    little and is capped at the choice (§9.10.3); Change is refused while a run is going and the run keeps the
    machine it started with (Fable 4); a cheaper total than the machine costs is refused (Fable 3)."""
    client.put("/api/runners/modal", json={**TOKEN, "gpu": "A10", "budget": 5, "monthly_cap": 20})
    eid = _exp(client, "import time\nprint('hi', flush=True)\ntime.sleep(8)\n")
    # no machine saved: Compute's defaults, labelled as such
    e0 = _est(client, "experiment", eid)
    assert e0["machine_source"] == "defaults" and e0["machine"]["gpu"] == "A10", e0
    # choosing in the drawer prices that machine, splits GPU and the rest, and saves nothing
    pick = {"gpu": "T4", "cpu": 1, "memory_gib": 4}
    e1 = _est(client, "experiment", eid, machine=pick)
    assert e1["machine"] == {"gpu": "T4", "cpu": 1.0, "memory_gib": 4} and e1["machine_source"] == "chosen"
    assert (
        e1["price_per_hr"] == pytest.approx(e1["gpu_hr"] + e1["rest_hr"], abs=1e-3)
        and e1["least_hr"] < e1["price_per_hr"]
    )
    assert e1["total"] < e0["total"]
    assert client.get(f"/api/experiments/{eid}").json()["machines"] == {}  # Cancel: nothing changed
    # a confirmation whose total is below its machine's cost starts nothing
    cheap = {"machine": {"gpu": "H100", "cpu": 16, "memory_gib": 64}, "budget": 5, "total": e1["total"]}
    r = client.post(f"/api/experiments/{eid}/run", json={"confirm": cheap})
    assert _wait_end(client, r.json()["run_id"])["status"] == "failed"
    assert not [c for c in fake_modal.CALLS if c["op"] == "create"]
    # Start saves the confirmed machine, and the sandbox gets it: reserved < limit
    r = client.post(
        f"/api/experiments/{eid}/run", json={"confirm": {"machine": pick, "budget": 5, "total": e1["total"]}}
    )
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    assert client.get(f"/api/experiments/{eid}").json()["machines"]["modal"] == e1["machine"]
    create = wait_for(lambda: next((c for c in fake_modal.CALLS if c["op"] == "create"), None), 60, 0.2)
    assert create["gpu"] == "T4" and create["cpu"][1] == 1.0 and create["memory"][1] == 4 * 1024
    assert create["cpu"][0] <= create["cpu"][1] and create["memory"][0] < create["memory"][1]
    # Change while it runs is refused; the run keeps its own machine
    bad = client.put(
        f"/api/experiments/{eid}/machine",
        json={"provider": "modal", "machine": {"gpu": "", "cpu": 0.5, "memory_gib": 1}},
    )
    assert bad.status_code == 409
    assert client.get(f"/api/impl/runs/{rid}").json()["remote"]["machine"] == e1["machine"]
    assert _wait_end(client, rid)["status"] == "succeeded"
    # after it ends, Change works and persists; the next estimate uses it
    ok = client.put(
        f"/api/experiments/{eid}/machine",
        json={"provider": "modal", "machine": {"gpu": "", "cpu": 0.5, "memory_gib": 1}},
    )
    assert (
        ok.status_code == 200
        and client.get(f"/api/experiments/{eid}").json()["machines"]["modal"]["gpu"] == ""
    )
    e2 = _est(client, "experiment", eid)
    assert e2["machine_source"] == "saved" and e2["machine"]["memory_gib"] == 1 and e2["gpu_hr"] == 0
    # invalid machines are refused at validation, not at start
    assert (
        client.put(
            f"/api/experiments/{eid}/machine", json={"provider": "modal", "machine": {"gpu": "A10G-fake"}}
        ).status_code
        == 422
    )
    assert client.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": eid}, "provider": "modal",
                                                   "machine": {"cpu": 3}}).status_code == 422  # fmt: skip
    # forgetting it goes back to Compute's defaults
    client.put(f"/api/experiments/{eid}/machine", json={"provider": "modal", "machine": None})
    assert _est(client, "experiment", eid)["machine_source"] == "defaults"


def test_a_budget_that_buys_less_than_the_run_says_when_it_stops(client, world, fake):
    """Fable 2: a per-run limit that buys less than the time limit is said, and the run is still allowed."""
    client.put("/api/runners/modal", json={**TOKEN, "gpu": "", "budget": 5, "monthly_cap": 20})
    eid = _exp(client)
    client.patch(f"/api/experiments/{eid}", json={"timeout_s": 3600})
    full = _est(client, "experiment", eid, machine={"gpu": "H100", "cpu": 2, "memory_gib": 8})
    assert full["stops_after_minutes"] is None and full["max_minutes"] >= 60
    short = _est(client, "experiment", eid, machine={"gpu": "H100", "cpu": 2, "memory_gib": 8}, budget=0.6)
    assert short["ok"] and short["stops_after_minutes"] is not None
    assert 0 < short["stops_after_minutes"] < 60 and short["total"] <= 0.6


def test_stop_ends_the_sandbox_when_the_exec_to_signal_it_hangs(client, world, fake, monkeypatch):
    """Seen in the live smoke run (M9a-4): the exec that SIGTERMs the wrapper never ran and blocked until the
    sandbox timed out. Stop must not depend on it: it ends the sandbox through the API and reads as cancelled."""
    monkeypatch.setattr(fake_modal, "EXEC_HANGS", True)
    monkeypatch.setattr(modal_client, "EXEC_WAIT_S", 2.0)
    client.put("/api/runners/modal", json={**TOKEN, "gpu": "", "budget": 2, "monthly_cap": 10})
    eid = _exp(client, "import time\ntime.sleep(90)\n")
    rid = _start(client, eid)
    wait_for(lambda: any("Sandbox" in x for x in client.get(f"/api/impl/runs/{rid}").json()["log"]), 60, 0.3)
    time.sleep(1)
    t0 = time.time()
    assert client.post(f"/api/impl/runs/{rid}/stop").status_code == 200
    res = _wait_end(client, rid, 60)
    assert res["status"] == "cancelled" and time.time() - t0 < 20, (
        res["status"],
        time.time() - t0,
        res["log"][-6:],
    )
    assert not _alive()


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
