"""M9b-2c rules without a pod (docs/phases/M9b.md §9b.4, §R 3, §R 12): the real dead-man script counts a live
kernel supervisor as busy, exits a grace after a kernel ends (stopping only its own folder's supervisors), and
treats a supervisor whose heartbeat went stale as gone; a session's billing bound; its idle limit and deadline."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from paperpath.runners import runpod
from paperpath.services import remote_runs

SID = "nbs-0123456789ab"


def deadman(base: Path, **env: str) -> subprocess.Popen[str]:
    e = {k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "USER", "LANG")}
    e.update(PP_BASE=str(base), PP_DEADLINE=str(time.time() + 600), PP_IDLE_S="1", PP_GRACE_S="1.5",
             PP_FRESH_S="1", PP_TICK_S="0.1")  # fmt: skip
    e.update(env)
    return subprocess.Popen([sys.executable, "-c", runpod.DEADMAN], env=e, stdout=subprocess.PIPE, text=True)


def state(base: Path, sid: str = SID, **st: object) -> None:
    d = base / "kernels" / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(st))


def sleeper(folder: Path) -> subprocess.Popen[bytes]:
    """A stand-in supervisor whose command line names `folder`/_pp_kernel.py, as the real one's does."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_pp_kernel.py").write_text("import time\ntime.sleep(120)\n")
    return subprocess.Popen([sys.executable, str(folder / "_pp_kernel.py"), str(folder)])


def test_deadman_keeps_a_pod_while_a_supervisor_lives_then_exits_a_grace_after_the_kernel_ends(tmp_path):
    base = tmp_path / "pp"
    state(base, alive=True, heartbeat=time.time())
    mine, other = sleeper(base / "kernels" / SID), sleeper(tmp_path / "elsewhere" / "kernels" / SID)
    beating = threading.Event()

    def beat() -> None:  # the supervisor's own heartbeat, as _pp_kernel writes it
        while not beating.is_set():
            state(base, alive=True, heartbeat=time.time())
            time.sleep(0.2)

    th = threading.Thread(target=beat, daemon=True)
    th.start()
    neighbour = deadman(tmp_path / "pp2", PP_IDLE_S="600")  # another pod's dead-man on the same machine
    p = deadman(base, PP_IDLE_S="3")  # the boot allowance; the grace after a kernel's end is shorter
    try:
        time.sleep(5)  # well past the idle limit and the grace, nobody touching .heartbeat
        assert p.poll() is None, p.stdout.read() if p.stdout else ""
        beating.set()
        th.join()
        ended = time.time()
        state(base, alive=False, heartbeat=ended, ended_at=ended, end_reason="idle")
        out, _ = p.communicate(timeout=20)
        took = time.time() - ended
        assert "not collected" in out and 1.5 <= took < 1.5 + 3, (out, took)
        assert mine.wait(timeout=10) is not None  # its exit stopped this folder's supervisor…
        assert other.poll() is None and neighbour.poll() is None  # …and nothing outside it
    finally:
        for x in (p, mine, other, neighbour):
            if x.poll() is None:
                x.kill()


def test_deadman_treats_a_stale_supervisor_as_gone(tmp_path):
    base = tmp_path / "pp"
    state(base, alive=True, heartbeat=time.time() - 3600)  # killed: never wrote an end
    p = deadman(base)
    out, _ = p.communicate(timeout=20)
    assert "(idle)" in out, out


def test_a_sessions_billing_bound_holds_unless_paperpath_released_the_pod():
    start = datetime(2026, 12, 21, 10, tzinfo=UTC)
    now = start + timedelta(hours=3)
    ref = {"deadline": (start + timedelta(hours=4)).isoformat(), "grace_s": 600,
           "bill_bound": (start + timedelta(minutes=50)).isoformat()}  # fmt: skip
    assert remote_runs.run_cost(1.2, start.isoformat(), ref, now) == pytest.approx(1.0)  # 50 min, not 3 h
    released = {**ref, "released_at": (start + timedelta(hours=2)).isoformat()}
    assert remote_runs.run_cost(1.2, start.isoformat(), released, now) == pytest.approx(2.4)  # it was there
    assert remote_runs.run_cost(1.2, start.isoformat(), {**ref, "bill_bound": None}, now) == pytest.approx(
        3.6
    )


def test_session_limits_default_and_refuse():
    assert remote_runs.session_limits({}) == {"idle_s": 1800, "deadline_s": 4 * 3600}
    assert remote_runs.session_limits({"idle_minutes": 15, "deadline_minutes": 60}) == {
        "idle_s": 900,
        "deadline_s": 3600,
    }
    for bad in (
        {"deadline_minutes": 24 * 60 + 1},
        {"deadline_minutes": 5},
        {"idle_minutes": 2},
        {"idle_minutes": "x"},
    ):
        with pytest.raises(remote_runs.RunnerError):
            remote_runs.session_limits(bad)
