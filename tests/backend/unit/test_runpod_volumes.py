"""M9c-1 RunPod (docs/phases/M9c.md §c.3, §R 1-4, 16-17, unit): what volumes add to a pod's estimate (upload,
reserve, keep-up, disk), billing to the real release, and the pod's dead-man switch: a fresh heartbeat or a
`.syncing` marker keeps a pod whose run has ended; without them it goes."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from paperpath.runners import base, runpod

GB = 1024**3


def test_no_volumes_add_nothing():
    vp = runpod.plan_volumes([], kind="gpu")
    assert vp["upload_s"] == 0 and vp["reserve_s"] == 0 and vp["disk_gb"] == runpod.DISK_GB["gpu"]
    assert vp["reason"] is None


def test_volumes_add_upload_reserve_and_disk():
    rw = {"bytes": 3 * GB, "mode": "rw"}
    ro = {"bytes": 50 * GB, "mode": "ro"}
    vp = runpod.plan_volumes([rw, ro], kind="gpu")
    slow = runpod.UPLOAD_BPS[0]
    assert vp["upload_s"] >= 53 * GB / slow  # everything goes up, at the slow end
    assert 3 * GB / slow <= vp["reserve_s"] < 4 * GB / slow + 120  # only the read-write one comes back
    lo, hi = vp["upload_minutes"]
    assert lo < hi  # a range until a rate is measured
    assert vp["disk_gb"] >= 53 + 1  # sent straight into the run's folder: once, plus room
    # keep the pod up after the run: in the reserve
    assert runpod.plan_volumes([rw], kind="gpu", keep_s=600)["reserve_s"] == pytest.approx(
        runpod.plan_volumes([rw], kind="gpu")["reserve_s"] + 600
    )
    # a measured rate replaces the range
    fast_vp = runpod.plan_volumes([rw, ro], kind="gpu", measured_bps=100 * 1024**2)
    assert fast_vp["upload_s"] < vp["upload_s"]


def test_a_cpu_pod_too_small_for_the_volumes_is_refused():
    big = [{"bytes": 30 * GB, "mode": "ro"}]
    vp = runpod.plan_volumes(big, kind="cpu", cpu_disk_cap_gb=20)
    assert vp["reason"] and "20 GB" in vp["reason"]
    assert runpod.plan_volumes(big, kind="cpu", cpu_disk_cap_gb=80)["reason"] is None
    assert runpod.plan_volumes([], kind="cpu", cpu_disk_cap_gb=20)["reason"] is None


def test_billing_ends_at_the_release():
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    now, rel = t0 + timedelta(hours=5), t0 + timedelta(minutes=40)
    # a final sync that outlasted the grace: billed to the release, not to ran_s + grace
    end = base.billed_until(
        now, deadline=t0 + timedelta(hours=2), command_started=t0, ran_s=600, grace_s=60, released=rel
    )
    assert end == rel
    assert base.billed_until(now, deadline=t0 + timedelta(minutes=30), released=rel) == t0 + timedelta(
        minutes=30
    )
    assert base.billed_until(now, command_started=t0, ran_s=600, grace_s=60) == t0 + timedelta(seconds=660)


def _deadman(tmp_path, **env):
    e = {**os.environ, "PP_DEADMAN": runpod.DEADMAN, "PP_BASE": str(tmp_path), "PP_DEADLINE": str(time.time() + 600),
         "PP_TICK_S": "0.2", **{k: str(v) for k, v in env.items()}}  # fmt: skip
    return subprocess.Popen([sys.executable, "-c", runpod.DEADMAN], env=e, stdout=subprocess.PIPE, text=True)


def _ended_run(tmp_path, age_s):
    d = tmp_path / "runs" / "run-000000000001"
    d.mkdir(parents=True)
    (d / "state.json").write_text("{}")
    t = time.time() - age_s
    os.utime(d / "state.json", (t, t))


def _keep_touching(path, seconds):
    end = time.time() + seconds
    while time.time() < end:
        path.touch()
        time.sleep(0.2)


def test_deadman_keeps_a_pod_that_is_syncing_after_the_run(tmp_path):
    _ended_run(tmp_path, 60)  # collected? not yet: older than the grace
    (tmp_path / ".syncing").touch()
    p = _deadman(tmp_path, PP_GRACE_S=1, PP_IDLE_S=2, PP_FRESH_S=1)
    _keep_touching(tmp_path / ".syncing", 3)  # a final sync longer than the grace and the idle limit
    assert p.poll() is None
    (tmp_path / ".syncing").unlink()  # done: the pod may go
    out, _ = p.communicate(timeout=15)
    assert "not collected" in out


def test_deadman_keeps_a_pod_with_a_fresh_heartbeat(tmp_path):
    p = _deadman(tmp_path, PP_GRACE_S=1, PP_IDLE_S=1, PP_FRESH_S=1)
    _keep_touching(tmp_path / ".heartbeat", 3)  # an upload longer than the idle limit
    assert p.poll() is None
    out, _ = p.communicate(timeout=15)
    assert "idle" in out


def test_deadman_stops_a_stale_sync_marker(tmp_path):
    _ended_run(tmp_path, 60)
    m = tmp_path / ".syncing"
    m.touch()
    t = time.time() - 30
    os.utime(m, (t, t))  # PaperPath went away mid-sync: the marker is older than the idle limit
    out, _ = _deadman(tmp_path, PP_GRACE_S=1, PP_IDLE_S=2, PP_FRESH_S=1).communicate(timeout=15)
    assert "not collected" in out
