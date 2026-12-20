"""M9b-2a (docs/phases/M9b.md §R 1, 2, 4): a paid machine is held by a run or a notebook session. The cap,
the month's spend, runner removal and the orphan sweep's "live" all count sessions."""

from __future__ import annotations

import json

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.runners import runpod
from paperpath.services import experiments as ex
from paperpath.services import remote_runs as rr

NOW = "2026-12-20T10:00:00+00:00"


@pytest.fixture()
def c(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    c.execute("INSERT INTO runners(id, kind, name, config_json, is_default, created_at) VALUES ('runpod','runpod','RunPod',?,0,?)",
              (json.dumps({"monthly_cap": 10}), NOW))  # fmt: skip
    yield c
    c.close()


def session(c, home, sid, status="ready", runner="runpod", est=None, actual=None, ref=None):
    eid = ex.create(c, home, title=f"Exp {sid}")
    c.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, "
        "started_at, cost_estimate, cost_actual, ref_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            sid,
            eid,
            "a.ipynb",
            runner,
            runner,
            status,
            "0" * 16,
            1800,
            NOW,
            est,
            actual,
            json.dumps(ref or {}),
        ),
    )
    return eid


def run(c, rid, status="running", runner="runpod", est=None, ref=None):
    c.execute(
        "INSERT INTO impl_runs(id, kind, status, runner_id, cost_estimate, remote_ref_json, created_at) VALUES (?,?,?,?,?,?,?)",
        (rid, "command", status, runner, est, json.dumps(ref or {}), NOW),
    )


def test_lease_ids_pick_their_table_and_nothing_else():
    assert rr.lease_table("run-0123456789ab") == ("impl_runs", "remote_ref_json")
    assert rr.lease_table("val-0123456789ab")[0] == "impl_runs"
    assert rr.lease_table("nbs-0123456789ab") == ("notebook_sessions", "ref_json")
    for bad in ("nbs-XYZ", "run-0123456789ab; DROP", "exp-0123456789ab", ""):
        with pytest.raises(ValueError):
            rr.lease_table(bad)


def test_a_session_can_name_a_pod_and_is_recognised_as_ours():
    name = runpod.pod_name("nbs-0123456789ab", "a" * 12)
    assert runpod.is_ours(name, "a" * 12) and not runpod.is_ours(name, "b" * 12)


def test_cap_and_spend_count_live_sessions_only(c, tmp_path):
    session(c, tmp_path, "nbs-000000000001", est=3.0, actual=0.5)
    session(c, tmp_path, "nbs-000000000002", status="ended", est=9.0, actual=1.0)
    session(c, tmp_path, "nbs-000000000003", runner="local", est=None)
    assert rr.committed(c, "runpod") == pytest.approx(
        3.0
    )  # the live session's worst case; ended ones are spend
    assert rr.committed(c, "runpod", exclude="nbs-000000000001") == 0
    assert rr.month_spent(c, "runpod") == pytest.approx(0.5)  # what it has cost so far


def test_reserve_writes_a_sessions_estimate_and_refuses_over_the_cap(c, tmp_path):
    session(c, tmp_path, "nbs-000000000001", est=None)
    rr.reserve(c, "runpod", "nbs-000000000001", {"total": 6.0})
    assert (
        c.execute("SELECT cost_estimate FROM notebook_sessions WHERE id = 'nbs-000000000001'").fetchone()[0]
        == 6.0
    )
    run(c, "run-000000000001", status="provisioning")
    with pytest.raises(rr.RunnerError, match="notebook sessions"):  # 6 held by the session + 5 > the 10 cap
        rr.reserve(c, "runpod", "run-000000000001", {"total": 5.0})


def test_a_runner_with_a_live_session_stays_and_one_with_history_is_archived(c, tmp_path):
    session(c, tmp_path, "nbs-000000000001")
    with pytest.raises(rr.RunnerError, match="notebook kernel"):
        rr.remove_runner(c, "runpod")
    c.execute("UPDATE notebook_sessions SET status = 'ended'")
    assert rr.remove_runner(c, "runpod") == "archived"  # the session's history keeps the row


def test_live_handles_cover_runs_and_sessions_with_their_pod_names(c, tmp_path):
    session(c, tmp_path, "nbs-000000000001", ref={"name": "paperpath-aaaaaaaaaaaa-nbs-000000000001"})
    session(
        c,
        tmp_path,
        "nbs-000000000002",
        status="ended",
        ref={"name": "paperpath-aaaaaaaaaaaa-nbs-000000000002"},
    )
    run(c, "run-000000000001", ref={"name": "paperpath-aaaaaaaaaaaa-run-000000000001"})
    run(c, "run-000000000002", status="succeeded")
    live = rr.live_handles(c, "runpod")
    assert {"nbs-000000000001", "paperpath-aaaaaaaaaaaa-nbs-000000000001", "run-000000000001",
            "paperpath-aaaaaaaaaaaa-run-000000000001"} == live  # fmt: skip
