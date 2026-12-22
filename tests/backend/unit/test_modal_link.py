"""M9b-3 (docs/phases/M9b.md §9b.4a, Fable R2-8, R3-4): the Mac doesn't trust what a Modal sandbox writes.
Parts are taken in order and only while they add up to what state.json says; a part with NUL bytes or one
that would pass `out_bytes` waits; an oversized state.json is ignored; whether the sandbox ended comes from
Modal's own poll."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from paperpath.runners import remote
from paperpath.services import kernels, remote_runs

SID = "nbs-0123456789ab"


class Vol:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.rc: int | None = None

    def read(self, install, path, max_bytes=None):
        d = self.files.get(path)
        return None if d is None or (max_bytes is not None and len(d) > max_bytes) else d

    def poll(self, sb):
        return self.rc


@pytest.fixture
def link(tmp_path, monkeypatch):
    v = Vol()
    monkeypatch.setattr(remote_runs, "modal_adapter", lambda: v)
    monkeypatch.setattr(kernels, "kdir", lambda home, eid, sid: tmp_path / sid)
    km = NS(home=tmp_path, modal={}, modal_side=lambda sid: km.modal.setdefault(sid, kernels.ModalSide()))
    s = {
        "id": SID,
        "experiment_id": "exp-1",
        "ref_json": json.dumps({"install": "abc", "sandbox_id": "sb-1"}),
    }
    ln = kernels.ModalLink(km, s)  # type: ignore[arg-type]
    return ln, v


def state(seqs, **st):
    return json.dumps({"bridge_at": 1.0, "in_applied": 0, "seqs": seqs,
                       "state": {"alive": True, "gen": 0, "ready": True, **st}}).encode()  # fmt: skip


def part(n):
    return f"{SID}/out/g0-s0/p{n:06d}.jsonl"


def test_parts_are_taken_in_order_and_only_while_they_add_up(link, tmp_path):
    ln, v = link
    line = b'{"t":"stream","name":"stdout","text":"a"}\n'
    b = json.loads(state([{"gen": 0, "seq": 0, "parts": 3, "out_bytes": 3 * len(line)}]))
    v.files[part(0)] = line
    v.files[part(2)] = line  # part 1 isn't visible yet: part 2 waits for it
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))
    mirror = tmp_path / SID / "gen-0" / "out" / "0.jsonl"
    assert mirror.read_bytes() == line
    v.files[part(1)] = line + b"\x00"  # padded: refused
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))
    assert mirror.read_bytes() == line
    v.files[part(1)] = line * 3  # would pass out_bytes: refused
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))
    assert mirror.read_bytes() == line
    v.files[part(1)] = line
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))
    assert mirror.read_bytes() == line * 3
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))  # nothing twice
    assert mirror.read_bytes() == line * 3
    # a new link (PaperPath restarted) picks the bookkeeping up, and a mirror longer than it is cut back
    with mirror.open("ab") as f:
        f.write(b"half")
    ln.m.mirror = None
    assert ln._mirror() == {"0-0": [3, 3 * len(line)]} and mirror.read_bytes() == line * 3


def test_a_request_larger_than_the_cell_cap_is_not_read(link, tmp_path):
    ln, v = link
    b = json.loads(state([{"gen": 0, "seq": 0, "parts": 1, "out_bytes": kernels.nbs_cell_cap() + 10**6}]))
    v.files[part(0)] = b"x\n"
    asyncio.run(ln._fill(b, [[0, 0, 0]], final=False))
    assert not (tmp_path / SID / "gen-0" / "out" / "0.jsonl").exists()


def test_state_is_bounded_and_an_end_comes_from_modal(link, monkeypatch):
    ln, v = link
    monkeypatch.setattr(kernels, "MODAL_STALE_S", 0.0)
    v.files[f"{SID}/state.json"] = state([], pad="x" * kernels.STATE_MAX)
    assert asyncio.run(ln.bridge()) is None  # too big: not read
    v.files[f"{SID}/state.json"] = b"\x00" * 10
    assert asyncio.run(ln.bridge()) is None
    # nothing new from the sandbox and Modal says it runs: unreachable, not lost
    with pytest.raises(remote.RemoteError):
        asyncio.run(ln.poll([]))
    v.rc = 0  # Modal says it ended, and the sandbox never said so: crashed
    st = asyncio.run(ln.poll([]))["state"]
    assert st["alive"] is False and st["end_reason"] == "crashed"
