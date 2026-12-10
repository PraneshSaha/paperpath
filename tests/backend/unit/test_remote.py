"""SSH/rsync argument building (nothing unquoted reaches a shell) and RunPod cost, caps and deadlines."""

from __future__ import annotations

import shlex
from datetime import UTC, datetime, timedelta

import pytest

from paperpath.runners import remote, runpod


@pytest.mark.parametrize(
    "kw",
    [
        {"host": "-oProxyCommand=touch /tmp/x"},
        {"host": "a b"},
        {"host": "h;rm"},
        {"host": "h", "user": "-l"},
        {"host": "h", "user": "a b"},
        {"host": "h", "remote_dir": "../up"},
        {"host": "h", "remote_dir": "a;b"},
        {"host": "h", "remote_dir": "$(x)"},
        {"host": "h", "remote_dir": "-x"},
        {"host": "h", "port": 0},
        {"host": "h", "key_path": "/no/such/key"},
        {"host": "h", "host_keys": "no"},
    ],
)
def test_target_refuses_odd_values(kw):
    with pytest.raises(remote.RemoteError):
        remote.Target(**kw)


def test_ssh_argv_is_an_argument_list_with_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("PAPERPATH_SSH_CONFIG", raising=False)
    key = tmp_path / "k"
    key.write_text("x")
    t = remote.Target(host="gpu.example.org", user="me", port=2222, key_path=str(key), remote_dir="~/pp")
    a = t.ssh_argv("echo hi")
    assert a[0] == "ssh" and a[-3:] == ["me@gpu.example.org", "--", "echo hi"]
    opts = " ".join(a)
    for o in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ControlMaster=no", "IdentitiesOnly=yes"):
        assert o in opts
    assert "-p 2222" in opts and f"-i {key}" in opts
    assert (
        remote.qbase(t) == '"$HOME"/pp'
        and t.remote("runs/run-0123456789ab/") == "me@gpu.example.org:pp/runs/run-0123456789ab/"
    )
    # a plain relative folder (the default) is under $HOME too, so it still resolves after a cd
    rel = remote.Target(host="h")
    assert rel.remote_dir == ".paperpath-remote" and remote.qbase(rel) == '"$HOME"/.paperpath-remote'
    r = t.rsync_argv("/local/", t.remote("x/"))
    assert r[:3] == ["rsync", "-a", "-e"] and shlex.split(r[3])[0] == "ssh"


def test_pod_targets_accept_new_keys_into_their_own_file(tmp_path):
    t = remote.Target(
        host="10.0.0.5", user="root", port=40022, host_keys="accept-new", known_hosts=str(tmp_path / "kh")
    )
    opts = " ".join(t.ssh_opts())
    assert "StrictHostKeyChecking=accept-new" in opts and f"UserKnownHostsFile={tmp_path / 'kh'}" in opts


def test_run_ids_and_quoting():
    for bad in ("run-xyz", "../run-0123456789ab", "run-0123456789ab;x", ""):
        with pytest.raises(remote.RemoteError):
            remote.check_run(bad)
    assert remote.check_run("val-0123456789ab")
    t = remote.Target(host="h", remote_dir="/data/my folder" if False else "/data/pp")
    assert remote.qbase(t) == "/data/pp"


def test_ssh_errors_are_sentences():
    t = remote.Target(host="box", port=22)
    e = remote.ssh_error(remote.Out(255, "", "Host key verification failed.\n"), t)
    assert "host key isn't known" in e and "ssh -p 22 box" in e
    assert "refused the key" in remote.ssh_error(
        remote.Out(255, "", "me@box: Permission denied (publickey).\n"), t
    )
    assert "Couldn't connect" in remote.ssh_error(
        remote.Out(255, "", "connect to host box port 22: Connection refused"), t
    )
    assert "changed" in remote.ssh_error(
        remote.Out(255, "", "WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!"), t
    )


def test_plan_run_budget_cap_and_deadline():
    # 10-minute level + 15 min setup at $0.50/hr: 25 min → $0.21, within a $5 budget and a $20 cap
    price, max_h, total, why = runpod.plan_run(
        price_per_gpu=0.5, count=1, run_timeout_s=600, budget=5, month_spent=0, monthly_cap=20
    )
    assert why is None and price == 0.5 and abs(max_h - 25 / 60) < 1e-9 and total == 0.21
    # the budget shortens the run: $0.40 at $1.20/hr = 20 min, enough for setup + a bit
    _, max_h, total, why = runpod.plan_run(
        price_per_gpu=0.6, count=2, run_timeout_s=7200, budget=0.4, month_spent=0, monthly_cap=20
    )
    assert why is None and abs(max_h - 0.4 / 1.2) < 1e-9 and total == 0.4
    # too little budget to even set up
    assert (
        "not enough"
        in runpod.plan_run(
            price_per_gpu=2, count=1, run_timeout_s=600, budget=0.3, month_spent=0, monthly_cap=20
        )[3]
    )
    # the monthly cap
    assert (
        "month's"
        in runpod.plan_run(
            price_per_gpu=1, count=1, run_timeout_s=7200, budget=5, month_spent=18, monthly_cap=20
        )[3]
    )
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert runpod.deadline_for(0.5, now) == now + timedelta(minutes=30)
    assert runpod.cost_of(1.2, now, now + timedelta(minutes=30)) == 0.6


def test_pod_names_and_ownership():
    assert runpod.pod_name("run-0123456789ab") == "paperpath-run-0123456789ab"
    with pytest.raises(runpod.RunPodError):
        runpod.pod_name("x")
    assert runpod.is_ours("paperpath-run-0123456789ab")
    assert not runpod.is_ours("paperpath-notes") and not runpod.is_ours("my-pod") and not runpod.is_ours(None)


def test_ssh_of_reads_direct_or_runtime_ports():
    assert runpod.ssh_of({"ssh": {"direct": {"host": "1.2.3.4", "port": 40022, "username": "root"}}}) == (
        "1.2.3.4",
        40022,
        "root",
    )
    assert runpod.ssh_of(
        {"runtime": {"ports": [{"private": 22, "public": 40100, "ip": "5.6.7.8", "type": "tcp"}]}}
    ) == ("5.6.7.8", 40100, "root")
    assert runpod.ssh_of({"runtime": None}) is None


def test_api_base_override_is_dev_only(monkeypatch):
    monkeypatch.setenv("PAPERPATH_RUNPOD_API", "http://127.0.0.1:1/v2")
    monkeypatch.delenv("PAPERPATH_DEV", raising=False)
    assert runpod.api_base() == runpod.API
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    assert runpod.api_base() == "http://127.0.0.1:1/v2"
