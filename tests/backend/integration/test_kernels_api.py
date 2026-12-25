"""M9b-1b end to end on this Mac (docs/phases/M9b.md §9b.7): a real ipykernel behind the supervisor, driven
through the API. The notebook env is stood in for by this test's own python (it has ipykernel), so nothing
is installed."""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time

import pytest

pytest.importorskip("ipykernel")

from paperpath.services import kernels


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(kernels, "LOST_AFTER_S", 4.0)
    monkeypatch.setattr(kernels, "HEARTBEAT_S", 1.0)


def wait(f, timeout=60.0, every=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = f()
        if v:
            return v
        time.sleep(every)
    return None


def setup_nb(client, settings, sources):
    e = client.post("/api/experiments", json={"title": "Grid", "hypothesis": "", "paper_ids": []}).json()[
        "id"
    ]
    rel = client.post(f"/api/experiments/{e}/notebooks", json={"name": "explore"}).json()["path"]
    v = client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()
    first = v["cells"][0]["id"]
    ops = [{"op": "set_source", "id": first, "source": sources[0]}]
    prev = first
    for i, src in enumerate(sources[1:]):
        cid = f"c{i + 1}"
        ops.append({"op": "insert", "after": prev, "type": "code", "id": cid, "source": src})
        prev = cid
    v = client.patch(f"/api/experiments/{e}/notebook", params={"path": rel}, json={"ops": ops}).json()
    # stand in for the installed notebook env: a "python" that is this test's python
    h = client.get(f"/api/experiments/{e}").json()["nb_env"]["hash"]
    bindir = settings.home / "envs" / h / "bin"
    bindir.mkdir(parents=True)
    (bindir / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (bindir / "python").chmod(0o755)
    db = sqlite3.connect(settings.db_path)
    db.execute("UPDATE impl_envs SET status = 'ready' WHERE hash = ?", (h,))
    db.commit()
    db.close()
    return e, rel, [c["id"] for c in v["cells"]]


def nb(client, e, rel):
    return client.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()


def kernel_is(client, e, rel, status, timeout=60.0):
    return wait(lambda: (k := nb(client, e, rel)["kernel"]) and k["status"] == status and k, timeout)


def text(cell):
    return "".join(o.get("text", "") for o in cell.get("outputs") or [])


def supervisor_pids(settings, sid):
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [int(ln.split()[0]) for ln in out.splitlines() if "_pp_kernel.py" in ln and sid in ln]


def test_run_cells_batches_reattach_lost_and_stop(app_client, settings):
    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app

    c = app_client
    e, rel, ids = setup_nb(c, settings, ["x = 6 * 7\nprint(x)", "x", "1/0", "print('after')"])
    assert (
        c.post(
            f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [ids[0]]}
        ).status_code
        == 409
    )
    r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert (
        c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}).status_code == 409
    )  # one per notebook
    assert kernel_is(c, e, rel, "idle"), nb(c, e, rel)["kernel"]

    # one cell
    c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [ids[0]]})
    v = wait(lambda: (v := nb(c, e, rel)) and v["cells"][0]["execution_count"] == 1 and not v["marks"] and v)
    assert v and "42" in text(v["cells"][0])

    # run all: stops at the error, the rest is marked not run
    c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={})
    v = wait(lambda: (v := nb(c, e, rel)) and v["marks"].get(ids[3]) == "aborted" and v)
    assert v, nb(c, e, rel)["marks"]
    assert v["cells"][1]["outputs"][0]["text"] == "42" and v["cells"][2]["outputs"][0]["k"] == "error"
    assert text(v["cells"][3]) == ""

    # PaperPath closes mid-cell; the kernel goes on, the next start picks it up and applies the output once
    slow = "import time\nprint('a', flush=True)\ntime.sleep(4)\nprint('b')"
    c.patch(
        f"/api/experiments/{e}/notebook",
        params={"path": rel},
        json={"ops": [{"op": "set_source", "id": ids[3], "source": slow}]},
    )
    c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [ids[3]]})
    wait(lambda: nb(c, e, rel)["marks"].get(ids[3]) == "running", 20)
    c.__exit__(None, None, None)  # the runtime stops: followers cancelled, kernel untouched
    assert supervisor_pids(settings, sid)
    with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                    headers={"x-paperpath-token": "tok"}) as c2:  # fmt: skip
        v = wait(
            lambda: (v := nb(c2, e, rel)) and ids[3] not in v["marks"] and "b" in text(v["cells"][3]) and v,
            30,
        )
        assert v and text(v["cells"][3]).count("a\n") == 1 and v["kernel"]["status"] == "idle"

        # the supervisor dies without saying so: lost, its outputs stale, a journal entry for the session
        for pid in supervisor_pids(settings, sid):
            os.kill(pid, signal.SIGKILL)
        k = kernel_is(c2, e, rel, "lost", 30)
        assert k and k["end_reason"] == "lost"
        v = nb(c2, e, rel)
        assert v["marks"].get(ids[0]) == "stale" and "42" in text(v["cells"][0])  # outputs kept
        j = c2.get("/api/journal", params={"experiment_id": e}).json()["entries"]
        s = next(x for x in j if x["kind"] == "session")
        assert (
            s["session"]["notebook"] == rel
            and s["session"]["end_reason"] == "lost"
            and s["session"]["cells"] >= 4
        )

        # a new kernel; Stop ends it and the toolbar has no kernel
        sid2 = c2.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}).json()["id"]
        assert sid2 != sid and kernel_is(c2, e, rel, "idle")
        assert c2.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        assert wait(lambda: nb(c2, e, rel)["kernel"] is None, 30)
        assert not wait(lambda: supervisor_pids(settings, sid2), 5)


def test_a_kernel_attaches_volumes_and_keeps_what_it_wrote(app_client, settings):
    """M9c-1: a notebook kernel on this Mac gets the experiment's volumes like a run; Stop makes the
    read-write clone the next version, and a second kernel can't write the same volume meanwhile."""
    from tests.backend.fixtures.volumes import seed

    from paperpath.services import volumes as vol

    c = app_client
    src = "import os, pathlib\np = pathlib.Path(os.environ['PP_VOL_NBVOL'])\n(p / 'w.txt').write_text('from the kernel')\nprint(sorted(x.name for x in p.iterdir()))"
    e, rel, ids = setup_nb(c, settings, [src])
    v = c.post("/api/volumes", json={"name": "nbvol"}).json()
    seed(settings.home, v["id"], 1, "seed.txt", "s")
    c.put(f"/api/experiments/{e}/volumes", json={"volumes": [{"volume_id": v["id"], "mode": "rw"}]})
    assert c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}).status_code == 200
    assert kernel_is(c, e, rel, "idle")
    c.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [ids[0]]})
    out = wait(lambda: (t := text(nb(c, e, rel)["cells"][0])) and "w.txt" in t and t)
    assert out and "seed.txt" in out
    other = c.post(f"/api/experiments/{e}/notebooks", json={"name": "other"}).json()["path"]
    r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": other})
    assert r.status_code == 409 and "being written" in r.json()["detail"]
    c.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel})
    assert wait(lambda: c.get(f"/api/volumes/{v['id']}").json()["latest"] == 2, 30)
    v2 = vol.version_dir(settings.home, v["id"], 2)
    assert (v2 / "w.txt").read_text() == "from the kernel" and (v2 / "seed.txt").is_file()
    assert not (vol.version_dir(settings.home, v["id"], 1) / "w.txt").exists()
