"""An ended SSH session's `kernels/<id>/` on its host (docs/phases/M9b.md, M9b-2b status): removed once
outputs/ is home; left (and said so) when outputs/ couldn't be brought home; at PaperPath's start the
folders of sessions known to have ended are cleared, and nothing else on the host is touched."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from tests.backend.fixtures import sshd
from tests.backend.integration.test_kernels_api import setup_nb, wait
from tests.backend.integration.test_kernels_ssh import with_master_gone

from paperpath.runners import remote
from paperpath.services import kernels

pytestmark = pytest.mark.skipif(not sshd.available(), reason="needs sshd")


@pytest.fixture
def host(tmp_path, monkeypatch):
    d = tmp_path / "sshd"
    sshd.start(d)
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    yield d
    sshd.stop(d)
    with_master_gone()


def folder(remote_dir: Path, sid: str) -> Path:
    k = remote_dir / "kernels" / sid / "work" / "outputs"
    k.mkdir(parents=True, exist_ok=True)
    (k / "r.txt").write_text("result")
    return remote_dir / "kernels" / sid


def add_session(settings, sid, eid, rel, runner_id, h, *, status="ended", end_reason="stopped", **ref):
    db = sqlite3.connect(settings.db_path)
    cfg = json.loads(db.execute("SELECT config_json FROM runners WHERE id = ?", (runner_id,)).fetchone()[0])
    db.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, end_reason, ref_json, "
        "env_hash, idle_timeout_s, started_at, ended_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (sid, eid, rel, runner_id, "ssh", status, end_reason, json.dumps({"kind": "ssh", "target": cfg, **ref}),
         h, 1800, "2026-12-22T10:00:00+00:00", "2026-12-22T10:30:00+00:00"),
    )  # fmt: skip
    db.commit()
    db.close()


def cleared(settings, sid) -> bool:
    db = sqlite3.connect(settings.db_path)
    (r,) = db.execute("SELECT ref_json FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
    db.close()
    return bool(json.loads(r).get("host_cleared"))


def test_ended_sessions_folders_are_cleared_at_start_and_nothing_else(app_client, settings, host, tmp_path):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c = app_client
    remote_dir = tmp_path / "remote"
    box = c.post(
        "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
    ).json()
    e, rel, _ = setup_nb(c, settings, ["print(1)"])
    h = c.get(f"/api/experiments/{e}").json()["nb_env"]["hash"]

    home = folder(remote_dir, "nbs-00000000000a")  # ended, outputs/ home → cleared
    never = folder(remote_dir, "nbs-00000000000b")  # ended before its kernel started → cleared
    stuck = folder(remote_dir, "nbs-00000000000c")  # ended, outputs/ couldn't come home → kept
    unknown = folder(remote_dir, "nbs-00000000000d")  # PaperPath has no such session → kept
    (remote_dir / "kernels" / "notes.txt").write_text("mine")
    (remote_dir / "runs").mkdir()
    add_session(settings, "nbs-00000000000a", e, rel, box["id"], h, spawned=True, pulled=["r.txt"])
    add_session(settings, "nbs-00000000000b", e, rel, box["id"], h, end_reason="failed")
    add_session(
        settings, "nbs-00000000000c", e, rel, box["id"], h, end_reason="lost", spawned=True, pulled=None
    )

    asgi = create_guarded_app(settings, token="tok")
    with TestClient(asgi, base_url="http://127.0.0.1:7878", headers={"x-paperpath-token": "tok"}):
        assert wait(lambda: not home.exists() and not never.exists(), 60)
        assert wait(
            lambda: cleared(settings, "nbs-00000000000a") and cleared(settings, "nbs-00000000000b"), 10
        )
    assert (stuck / "work" / "outputs" / "r.txt").is_file() and not cleared(settings, "nbs-00000000000c")
    assert (unknown / "work" / "outputs" / "r.txt").is_file()
    assert (remote_dir / "kernels" / "notes.txt").read_text() == "mine" and (remote_dir / "runs").is_dir()


def test_end_clears_the_folder_only_once_outputs_are_home(app_client, settings, host, tmp_path, monkeypatch):
    c = app_client
    rt = c.app.app.state.runtime  # type: ignore[attr-defined]
    k: kernels.Kernels = rt.parts["kernels"]
    remote_dir = tmp_path / "remote"
    box = c.post(
        "/api/runners/ssh", json={"host": sshd.ALIAS, "name": "Box", "remote_dir": str(remote_dir)}
    ).json()
    e, rel, _ = setup_nb(c, settings, ["print(1)"])
    h = c.get(f"/api/experiments/{e}").json()["nb_env"]["hash"]

    def wrap_up(sid: str) -> None:
        with rt.db.read() as db:
            s = kernels.session(db, sid)
        assert s is not None
        k.eids[sid] = e
        c.portal.call(k._wrap_up, s)  # type: ignore[union-attr]

    # outputs/ couldn't be brought home (the host went away mid-pull): the folder stays, the log says where
    kept = folder(remote_dir, "nbs-0000000000a1")
    add_session(settings, "nbs-0000000000a1", e, rel, box["id"], h, spawned=True)

    async def no_pull(*_a: object, **_k: object) -> None:
        raise remote.RemoteError("Couldn't connect")

    with monkeypatch.context() as m:
        m.setattr(k, "_pull_outputs", no_pull)
        wrap_up("nbs-0000000000a1")
    assert (kept / "work" / "outputs" / "r.txt").is_file() and not cleared(settings, "nbs-0000000000a1")
    log = (kernels.kdir(settings.home, e, "nbs-0000000000a1") / "session.log").read_text()
    assert "Files left on" in log and "kernels/nbs-0000000000a1" in log

    # outputs/ came home: the folder goes, the pulled files are here
    gone = folder(remote_dir, "nbs-0000000000a2")
    add_session(settings, "nbs-0000000000a2", e, rel, box["id"], h, spawned=True)
    wrap_up("nbs-0000000000a2")
    assert not gone.exists() and cleared(settings, "nbs-0000000000a2")
    pulled = settings.home / "experiments" / e / "sessions" / "nbs-0000000000a2" / "outputs" / "r.txt"
    assert pulled.read_text() == "result"
    assert (remote_dir / "kernels").is_dir()
