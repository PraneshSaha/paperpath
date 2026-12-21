"""The SSH link to a kernel (docs/phases/M9b.md §9b.4, §9b.6): one `_pp_kcli` call per step, everything that
reaches the shell quoted or checked, the host's answer validated."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from paperpath.runners import remote
from paperpath.services import kernels
from paperpath.services import volumes as vol

SID = "nbs-0123456789ab"
H = "0123456789abcdef"


def link(monkeypatch, answers):
    calls = []

    async def sh(t, cmd, *, input_=None, timeout_s=120):
        calls.append((cmd, input_))
        return answers.pop(0)

    monkeypatch.setattr(remote, "sh", sh)
    return kernels.SshLink(remote.Target(host="lab-box", remote_dir="pp-dir"), H, SID), calls


def test_ids_are_checked_before_any_path_is_built():
    t = remote.Target(host="lab-box")
    for bad in ("nbs-; rm x", "../nbs-0123456789ab", "nbs-0123456789AB"):
        with pytest.raises(ValueError):
            kernels.SshLink(t, H, bad)
    with pytest.raises(vol.VolumeError):
        kernels.SshLink(t, "not-a-hash", SID)


def test_one_call_per_step_and_the_answer_is_validated(monkeypatch):
    ok = json.dumps({"state": {"alive": True}, "out": [[0, 1, 0, base64.b64encode(b'{"x":1}\n').decode()],
                                                         [0, "2", 0, "eA=="], [True, 3, 0, "eA=="]]})  # fmt: skip
    lk, calls = link(monkeypatch, [remote.Out(0, ok, ""), remote.Out(0, "", ""), remote.Out(0, "", "")])
    r = asyncio.run(lk.poll([[0, 1, 0]]))
    assert r["state"] == {"alive": True} and r["out"] == [[0, 1, 0, b'{"x":1}\n']]  # bad rows dropped
    cmd, data = calls[0]
    assert (
        "_pp_kcli.py poll" in cmd
        and f"kernels/{SID}" in cmd
        and '"$HOME"/pp-dir' in cmd
        and json.loads(data) == [[0, 1, 0]]
    )
    asyncio.run(lk.put(2, [{"seq": 0, "code": "x"}]))
    assert (
        " put " in calls[1][0]
        and calls[1][0].rstrip().endswith(" 2")
        and json.loads(calls[1][1])[0]["code"] == "x"
    )
    asyncio.run(lk.ctl("interrupt"))
    assert calls[2][0].rstrip().endswith("interrupt") and len(calls) == 3
    with pytest.raises(ValueError):
        asyncio.run(lk.ctl("shutdown; rm -rf x"))
    assert len(calls) == 3  # refused before anything was sent


def test_a_missing_kernel_folder_is_no_state_and_a_silent_host_is_an_error(monkeypatch):
    lk, _ = link(
        monkeypatch,
        [remote.Out(2, "", "No such file"), remote.Out(124, "", "timed out"), remote.Out(1, "", "boom")],
    )
    assert asyncio.run(lk.poll([])) == {"state": None, "out": []}  # reachable: it counts towards lost
    with pytest.raises(remote.RemoteError):
        asyncio.run(lk.poll([]))  # not reachable: it counts towards unreachable
    with pytest.raises(remote.RemoteError):
        asyncio.run(lk.ctl("keepalive"))
