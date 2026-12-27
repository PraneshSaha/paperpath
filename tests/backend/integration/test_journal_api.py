"""M9a-2 (docs/phases/M9a.md §9.2): experiments from an idea, their folder and files, a local run that
snapshots the code, keeps outputs and adds a journal entry whose facts are read live, the SSH host, removal
that moves the folder aside, Clean up keeping an experiment's env, and the per-experiment export."""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest
from tests.backend.fixtures import sshd
from tests.backend.integration.test_impl_api import install, wait_for, world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.runners import envs

needs_uv = pytest.mark.skipif(envs.uv_binary() is None, reason="needs uv")

MAIN = """from pathlib import Path
import json, os, sys
Path("outputs").mkdir(exist_ok=True)
print("argv", sys.argv[1:])
print("python", os.path.basename(sys.executable))
Path("outputs/result.json").write_text(json.dumps({"ok": True}))
Path("outputs/sub").mkdir(exist_ok=True)
Path("outputs/sub/b.txt").write_text("b")
Path("outputs/metrics.json").write_text(json.dumps({"map": 0.58, "seeds": 3}))
"""


def _idea(world) -> str:
    c = world["conn"]
    with c:
        c.execute(
            "INSERT INTO research_items(id, kind, text, status, source_paper_id, created_at, updated_at) "
            "VALUES ('ri-1','experiment','Swap the pooling for a learned one. Then compare accuracy at 5 seeds.','open',?, 'x','x')",
            (world["a"],),
        )
    return "ri-1"


def _new(client, world) -> str:
    item = _idea(world)
    pre = client.get(f"/api/experiments/prefill?item_ids={item}").json()
    assert pre["title"] == "Swap the pooling for a learned one" and pre["papers"][0]["id"] == world["a"]
    assert pre["existing"] == [] and pre["items"][0]["id"] == item
    r = client.post("/api/experiments", json={"title": pre["title"], "hypothesis": pre["items"][0]["text"],
                                               "paper_ids": [p["id"] for p in pre["papers"]], "item_ids": [item]})  # fmt: skip
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    # the idea is under test there; its stored status is still the learner's own mark
    it = client.get(f"/api/research-items/{item}").json()
    assert (
        it["stage"] == "testing" and it["status"] == "open" and [e["id"] for e in it["experiments"]] == [eid]
    )
    assert [e["id"] for e in client.get(f"/api/experiments/prefill?item_ids={item}").json()["existing"]] == [
        eid
    ]
    return eid


def _run(client, eid: str, timeout: float = 240) -> dict:
    r = client.post(f"/api/experiments/{eid}/run")
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    return wait_for(
        lambda: (
            (x := client.get(f"/api/impl/runs/{rid}").json())["status"]
            not in ("queued", "provisioning", "running")
            and any(
                e["run"] and e["run"]["id"] == rid
                for e in client.get(f"/api/journal?experiment_id={eid}").json()["entries"]
            )
            and x
        ),
        timeout,
        0.5,
    )


def test_experiment_from_an_idea_files_and_rules(client, world):
    eid = _new(client, world)
    e = client.get(f"/api/experiments/{eid}").json()
    assert (
        e["status"] == "planned" and e["command"] == "python main.py" and e["papers"][0]["id"] == world["a"]
    )
    assert {f["path"] for f in e["files"]} == {"main.py", "requirements.txt"}
    folder = Path(e["folder"])
    assert folder == Path(world["home"]) / "experiments" / eid and (folder / "main.py").is_file()

    # files: edited through safe paths only
    assert (
        client.put(
            f"/api/experiments/{eid}/file", json={"path": "lib/util.py", "text": "X = 1\n"}
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/experiments/{eid}/file", params={"path": "lib/util.py"}).json()["text"] == "X = 1\n"
    )
    for bad in ("../x.py", "/etc/passwd", ".env", "runs/a.py", "outputs/a.py", "a/b/c/d.py", "x.exe"):
        assert (
            client.put(f"/api/experiments/{eid}/file", json={"path": bad, "text": ""}).status_code == 422
        ), bad
    # a file it can't open is listed, not editable
    (folder / "weights.bin").write_bytes(b"\0" * 10)
    listed = {f["path"]: f for f in client.get(f"/api/experiments/{eid}").json()["files"]}
    assert listed["weights.bin"]["editable"] is False and listed["lib/util.py"]["editable"] is True

    # requirements: option/URL/path lines are reported as left out, never installed
    client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt",
               "text": "numpy\n--extra-index-url https://x.example/simple\ngit+https://x.example/r.git\n./local\n# a comment\n"})  # fmt: skip
    env = client.get(f"/api/experiments/{eid}").json()["env"]
    assert set(env["dropped"]) == {
        "--extra-index-url https://x.example/simple",
        "git+https://x.example/r.git",
        "./local",
    }
    assert any(p.startswith("numpy") for p in env["packages"]) and not any(
        "://" in p for p in env["packages"]
    )

    # settings: status, command, time limit, runner (only this Mac or SSH)
    assert client.patch(f"/api/experiments/{eid}", json={"status": "nope"}).status_code == 422
    assert client.patch(f"/api/experiments/{eid}", json={"command": "python 'unclosed"}).status_code == 422
    assert client.patch(f"/api/experiments/{eid}", json={"timeout_s": 123}).status_code == 422
    assert (
        client.patch(
            f"/api/experiments/{eid}", json={"command": "python main.py --seed 3", "timeout_s": 600}
        ).status_code
        == 200
    )

    # notes: on the experiment, on a paper, or free; a note can't be empty
    assert client.post("/api/journal", json={"body": "a free thought"}).status_code == 200
    assert (
        client.post("/api/journal", json={"body": "on the paper", "paper_id": world["a"]}).status_code == 200
    )
    assert client.post("/api/journal", json={"body": "set up", "experiment_id": eid}).status_code == 200
    assert client.post("/api/journal", json={"body": "  "}).status_code == 422
    by_paper = client.get(f"/api/journal?paper_id={world['a']}").json()["entries"]
    assert {x["body"] for x in by_paper} == {"on the paper", "set up"}  # direct, and through the experiment
    assert [x["body"] for x in client.get(f"/api/journal?experiment_id={eid}").json()["entries"]] == [
        "set up"
    ]

    # listing and removal: moved aside, never deleted, and its entries leave the timeline
    assert [x["id"] for x in client.get("/api/experiments").json()["experiments"]] == [eid]
    with world["conn"] as c:  # a live run blocks removal
        c.execute(
            "INSERT INTO impl_runs(id, runner_id, status, created_at, kind, experiment_id) "
            "VALUES ('run-live', 'local', 'running', 'x', 'command', ?)",
            (eid,),
        )
    assert client.delete(f"/api/experiments/{eid}").status_code == 409 and folder.exists()
    with world["conn"] as c:
        c.execute("UPDATE impl_runs SET status = 'cancelled' WHERE id = 'run-live'")
    moved = client.delete(f"/api/experiments/{eid}").json()["moved_to"]
    assert moved and Path(moved).is_dir() and (Path(moved) / "main.py").is_file() and not folder.exists()
    assert ".trash-" in Path(moved).name
    assert client.get(f"/api/experiments/{eid}").status_code == 404
    assert client.get("/api/experiments").json()["experiments"] == []
    assert "set up" not in {x["body"] for x in client.get("/api/journal").json()["entries"]}


@needs_uv
def test_local_run_snapshot_outputs_entry_cleanup_export(client, world):
    eid = _new(client, world)
    e = client.get(f"/api/experiments/{eid}").json()
    folder = Path(e["folder"])
    client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
    client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": MAIN})
    client.patch(f"/api/experiments/{eid}", json={"command": "python main.py --seed 3"})
    (folder / "outputs").mkdir()
    (folder / "outputs" / "stale.txt").write_text("from before")  # outputs/ in the folder is never uploaded

    # the env must be installed (the same review-and-install as exercises)
    h = client.get(f"/api/experiments/{eid}").json()["env"]["hash"]
    r = client.post(f"/api/experiments/{eid}/run")
    assert r.status_code == 409 and "environment" in r.json()["detail"]
    install(client, h)

    run = _run(client, eid)
    assert run["status"] == "succeeded", run
    assert run["experiment_id"] == eid and run["workspace_id"] is None
    log = "\n".join(client.get(f"/api/impl/runs/{run['id']}").json()["log"])
    assert "argv ['--seed', '3']" in log and "python python" in log  # {python} became the env's python
    # outputs kept with the experiment; the code that produced them too
    kept = folder / "runs" / run["id"]
    assert (kept / "outputs" / "result.json").is_file() and (kept / "outputs" / "sub" / "b.txt").is_file()
    assert not (kept / "outputs" / "stale.txt").exists()
    assert (kept / "code" / "main.py").read_text() == MAIN and "--seed 3" in (
        kept / "code" / "COMMAND"
    ).read_text()
    # the run's entry reads its facts live
    ent = next(
        x for x in client.get("/api/journal?kind=run").json()["entries"] if x["run"]["id"] == run["id"]
    )
    assert (
        ent["experiment"]["id"] == eid
        and ent["run"]["status"] == "succeeded"
        and ent["run"]["runner_kind"] == "local"
    )
    assert any("argv" in ln for ln in ent["run"]["log_tail"]) and ent["body"] == ""
    # M11-3: the run's metrics are read after its entry is saved, and drafting from the run writes nothing
    runs = wait_for(
        lambda: (r := client.get(f"/api/experiments/{eid}").json()["runs"])[0]["metrics"] and r, 30, 0.3
    )
    assert runs[0]["metrics"] == {"map": 0.58, "seeds": 3} and runs[0]["metrics_error"] is None
    c = world["conn"]

    def count() -> list[int]:
        return [
            c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("findings", "journal_entries", "research_items")
        ]

    before = count()
    d = client.post(f"/api/runs/{run['id']}/draft-finding", json={"item_ids": ["ri-1"]})
    assert d.status_code == 200, d.text
    assert "0.58" in d.json()["text"] and not any(
        v in d.json()["text"].lower() for v in ("supported", "refuted")
    )
    assert count() == before
    assert (
        client.post("/api/runs/run-000000000000/draft-finding", json={"item_ids": ["ri-1"]}).status_code
        == 404
    )
    assert client.patch(f"/api/journal/{ent['id']}", json={"body": "Seed 3 works."}).status_code == 200
    assert client.delete(f"/api/journal/{ent['id']}").status_code == 409  # a run's entry stays
    # the experiment moved to running (its First run, M15); /runs lists it under the experiment
    got = client.get(f"/api/experiments/{eid}").json()
    assert got["status"] == "running"
    ms = got["milestones"]
    assert ms["coding_at"] and not ms["coding_approx"] and ms["first_run_kind"] == "run"
    # M15: running the untouched scaffold isn't the learner's code: no First run, the status stays planned
    other = client.post("/api/experiments", json={"title": "Untouched scaffold"}).json()["id"]
    (Path(client.get(f"/api/experiments/{other}").json()["folder"]) / "requirements.txt").write_text("")
    assert _run(client, other)["status"] == "succeeded"
    untouched = client.get(f"/api/experiments/{other}").json()
    assert untouched["status"] == "planned" and untouched["milestones"]["first_run_at"] is None
    listed = next(x for x in client.get("/api/runs").json()["runs"] if x["id"] == run["id"])
    assert listed["experiment"] == {"id": eid, "title": e["title"]} and listed["level"] is None
    # Clean up keeps the env an experiment uses
    comp = client.get("/api/compute").json()
    assert any(x["hash"] == h and x["in_use"] for x in comp["envs"]), comp["envs"]
    # export: the hypothesis, the run with its log, the note
    res = client.get(f"/api/experiments/{eid}/export")
    assert (
        res.headers["content-disposition"].endswith('.md"')
        and "attachment" in res.headers["content-disposition"]
    )
    md = res.text
    assert md.startswith(f"# {e['title']}") and run["id"] in md and "Seed 3 works." in md and "argv" in md

    # a failing command still gets its entry (every way a run ends)
    client.patch(f"/api/experiments/{eid}", json={"command": "python missing.py"})
    bad = _run(client, eid)
    assert bad["status"] == "failed"


@needs_uv
@pytest.mark.skipif(not sshd.available(), reason="needs /usr/sbin/sshd and rsync")
def test_ssh_run_brings_outputs_back(client, world, tmp_path, monkeypatch):
    d = tmp_path / "sshd"
    sshd.start(d)
    monkeypatch.setenv("PAPERPATH_SSH_CONFIG", str(d / "ssh_config"))
    try:
        h = client.post(
            "/api/runners/ssh",
            json={"host": sshd.ALIAS, "name": "Test box", "remote_dir": str(tmp_path / "remote")},
        ).json()
        eid = _new(client, world)
        client.put(f"/api/experiments/{eid}/file", json={"path": "requirements.txt", "text": ""})
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": MAIN})
        assert client.patch(f"/api/experiments/{eid}", json={"runner_id": h["id"]}).status_code == 200
        # RunPod isn't offered for experiments in M9a-2
        assert client.patch(f"/api/experiments/{eid}", json={"runner_id": "nope"}).status_code == 404
        run = _run(client, eid, timeout=400)  # no local env needed: the host builds its own
        assert run["status"] == "succeeded", client.get(f"/api/impl/runs/{run['id']}").json()["log"]
        assert run["remote"]["kind"] == "ssh"
        folder = Path(client.get(f"/api/experiments/{eid}").json()["folder"])
        assert (folder / "runs" / run["id"] / "outputs" / "result.json").is_file()
    finally:
        sshd.stop(d)
