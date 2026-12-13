"""M5 end to end through the API on the dev model: authoring with validation (and its retry), the env
confirmation and install (a real uv venv with numpy + pytest), the workspace, runs, hints, Explain,
Show solution, points, a synthetic level-3 subset, training with TensorBoard events, and Stop
(docs/phases/M5.md §4)."""

# ruff: noqa: F811  (pytest fixtures imported from the M3 tests)

from __future__ import annotations

import time

import httpx
import pytest
from tests.backend.integration.test_library_reader import upload, wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.db.connect import open_connection
from paperpath.llm.dev_fakes import impl_level
from paperpath.runners import envs

NOW = "2026-03-01T00:00:00+00:00"
pytestmark = pytest.mark.skipif(envs.uv_binary() is None, reason="uv is needed to build exercise envs")


@pytest.fixture()
def world(client, ai, pdfs, settings):
    a = upload(client, pdfs["gridpool"])["imported"][0]["paper_id"]
    wait_idle(client)
    conn = open_connection(settings.db_path)
    with conn:
        conn.execute(
            "INSERT INTO paths(id, title, status, created_at, updated_at) VALUES ('P1', 'Pooling path', 'active', ?, ?)",
            (NOW, NOW),
        )
        conn.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
            "status, implementability) VALUES ('n1','P1',?,'paper',0,0,1,0,'available','full')",
            (a,),
        )
    yield {"a": a, "conn": conn, "home": settings.home}
    conn.close()


def wait_for(fn, timeout: float = 180, every: float = 0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise AssertionError("timed out")


def level(client, lid: str) -> dict:
    r = client.get(f"/api/impl/levels/{lid}")
    assert r.status_code == 200, r.text
    return r.json()


def settle(client, lid: str, timeout: float = 180) -> dict:
    """Wait until a level stops authoring/validating."""
    return wait_for(
        lambda: (lv := level(client, lid))["status"] not in ("authoring", "validating") and lv, timeout
    )


def install(client, h: str) -> None:
    assert client.post(f"/api/impl/envs/{h}/install").json()["status"] in ("installing", "ready")
    wait_for(lambda: client.get(f"/api/impl/envs/{h}").json()["status"] in ("ready", "failed"))
    st = client.get(f"/api/impl/envs/{h}").json()
    assert st["status"] == "ready", st


def run(client, lid: str, kind: str = "tests", timeout: float = 120) -> dict:
    r = client.post(f"/api/impl/levels/{lid}/run", json={"kind": kind})
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    return wait_for(
        lambda: (
            (x := client.get(f"/api/impl/runs/{rid}").json())["status"] not in ("queued", "running") and x
        ),
        timeout,
    )


def solution_of(level_no: int) -> dict[str, str]:
    d = impl_level(f"Write level {level_no} why your previous attempt failed validation")
    return {f["path"]: f["content"] for f in d["solution"]}


def test_implement_levels_end_to_end(client, world):
    n = client.get("/api/impl/node/n1").json()
    assert [x["applies"] for x in n["levels"]] == [True, True, True]
    assert [x["can_open"] for x in n["levels"]] == [True, False, False]
    assert client.post("/api/impl/node/n1/levels/2").status_code == 409  # builds on level 1

    # authoring: the env isn't there yet, so the level waits for your confirmation
    lid = client.post("/api/impl/node/n1/levels/1").json()["level_id"]
    wait_idle(client)
    lv = settle(client, lid)
    assert lv["status"] == "needs_env", lv
    env = lv["env"]
    assert [p["name"] for p in env["packages"]] == ["numpy", "pytest"]
    assert all(p["allowlisted"] and p["pinned"] for p in env["packages"])
    install(client, env["hash"])
    wait_idle(client)
    lv = settle(client, lid)
    assert lv["status"] == "ready", lv
    assert lv["solution"] is None and lv["tests"] and "def test_iou_half_overlap" in lv["tests"][0]["content"]
    assert [f["path"] for f in lv["files"]] == ["ops.py"] and "TODO" in lv["files"][0]["content"]

    # the workspace refuses paths outside it and the read-only tests
    for bad in ("../x.py", "/etc/passwd", "tests/test_ops.py", "a/b/c/d.py", "x.sh", ".hidden.py"):
        r = client.put(f"/api/impl/levels/{lid}/files", json={"path": bad, "content": "x"})
        assert r.status_code == 400, (bad, r.text)

    # the skeleton fails; Explain one failure; hints escalate to three
    res = run(client, lid)
    assert res["status"] == "failed" and res["result"]["passed"] == 0 and res["result"]["total"] == 6
    assert res["log"], "the console log is kept"
    failing = res["result"]["tests"][0]
    assert failing["outcome"] == "failed" and "NotImplementedError" in failing["message"]
    ex = client.post(f"/api/impl/levels/{lid}/explain", json={"test": failing["id"]})
    assert ex.status_code == 200 and "test_iou_identical_boxes" in ex.json()["text"]
    texts = [client.post(f"/api/impl/levels/{lid}/hint").json() for _ in range(3)]
    assert [t["n"] for t in texts] == [1, 2, 3] and "```python" in texts[2]["text"]
    assert client.post(f"/api/impl/levels/{lid}/hint").status_code == 409

    # write the answer: all pass, 4 points once
    sol = solution_of(1)
    assert (
        client.put(
            f"/api/impl/levels/{lid}/files", json={"path": "ops.py", "content": sol["ops.py"]}
        ).status_code
        == 200
    )
    res = run(client, lid)
    assert res["status"] == "succeeded" and res["result"]["passed"] == 6, res
    lv = level(client, lid)
    assert lv["passed"] and not lv["assisted"] and lv["points_awarded"] == 4
    run(client, lid)
    assert level(client, lid)["points_awarded"] == 4
    # one impl event worth 4, on today's ring, however often the passing tests are re-run
    events = world["conn"].execute("SELECT points FROM activity_events WHERE kind = 'impl'").fetchall()
    assert [p for (p,) in events] == [4.0]
    today = client.get("/api/streak").json()
    assert next(x for x in today["legend"] if x["kind"] == "impl")["points"] == 4

    # reset brings the skeleton back
    r = client.post(f"/api/impl/levels/{lid}/files/reset", json={"path": "ops.py"})
    assert "TODO" in r.json()["content"]

    # level 2: the first draft's test is wrong, validation catches it, the second draft is used
    lid2 = client.post("/api/impl/node/n1/levels/2").json()["level_id"]
    wait_idle(client, timeout=120)
    lv2 = settle(client, lid2)
    assert lv2["status"] == "ready" and lv2["attempts"] == 2, lv2
    assert "[[5, 7], [13, 15]]" in lv2["tests"][0]["content"]
    # Show solution: the level is assisted, so it's worth half
    sol2 = client.post(f"/api/impl/levels/{lid2}/solution").json()["files"]
    assert sol2[0]["path"] == "roi.py"
    client.put(f"/api/impl/levels/{lid2}/files", json={"path": "roi.py", "content": sol2[0]["content"]})
    res = run(client, lid2)
    assert res["status"] == "succeeded", res
    lv2 = level(client, lid2)
    assert lv2["assisted"] and lv2["points_awarded"] == 3

    # Stop kills a run that would otherwise sleep for a minute
    client.put(
        f"/api/impl/levels/{lid2}/files",
        json={"path": "roi.py", "content": "import time\ntime.sleep(60)\n" + sol2[0]["content"]},
    )
    rid = client.post(f"/api/impl/levels/{lid2}/run", json={"kind": "tests"}).json()["run_id"]
    assert (
        client.post(f"/api/impl/levels/{lid2}/run", json={"kind": "tests"}).status_code == 409
    )  # one at a time
    wait_for(lambda: client.get(f"/api/impl/runs/{rid}").json()["status"] == "running")
    time.sleep(1.0)
    t0 = time.time()
    assert client.post(f"/api/impl/runs/{rid}/stop").json()["stopped"]
    r = wait_for(lambda: (x := client.get(f"/api/impl/runs/{rid}").json())["status"] == "cancelled" and x, 15)
    assert time.time() - t0 < 10 and r["status"] == "cancelled"


def test_level3_trains_on_a_synthetic_subset_with_tensorboard(client, world, settings):
    conn = world["conn"]
    lids = {}
    for lvl in (1, 2):  # earlier levels must be ready; their envs are shared
        lids[lvl] = client.post(f"/api/impl/node/n1/levels/{lvl}").json()["level_id"]
        wait_idle(client, timeout=120)
        lv = settle(client, lids[lvl])
        if lv["status"] == "needs_env":
            install(client, lv["env"]["hash"])
            wait_idle(client, timeout=120)
            lv = settle(client, lids[lvl])
        assert lv["status"] == "ready", lv
    lid = client.post("/api/impl/node/n1/levels/3").json()["level_id"]
    wait_idle(client, timeout=120)
    lv = settle(client, lid)
    assert lv["status"] == "needs_env" and "tensorboard" in [p["name"] for p in lv["env"]["packages"]]
    install(client, lv["env"]["hash"])
    wait_idle(client, timeout=300)
    lv = settle(client, lid, timeout=300)
    assert lv["status"] == "ready", lv
    assert lv["subset"] and lv["subset"]["n_samples"] == 400  # the synthetic set's default subset
    assert lv["threshold"].startswith("training accuracy")

    # the subset index is deterministic and is an index, not a copy
    path = conn.execute(
        "SELECT index_path FROM dataset_subsets WHERE id = ?", (lv["subset"]["id"],)
    ).fetchone()[0]
    assert path.endswith(".json") and str(settings.home) in path

    # the dataset estimate for a real set (no download in tests)
    est = client.post("/api/impl/datasets/estimate", json={"name": "mnist", "n": 600}).json()
    assert est["download_bytes"] == 12_000_000 and est["fraction"] == 0.01
    gated = client.post(f"/api/impl/levels/{lid}/dataset", json={"name": "ImageNet", "n": 100})
    assert gated.status_code == 409 and "Attach folder" in gated.json()["detail"]

    # train with the solution: events land under the workspace's TensorBoard folder
    sol = solution_of(3)
    client.put(f"/api/impl/levels/{lid}/files", json={"path": "train.py", "content": sol["train.py"]})
    res = run(client, lid, "train", timeout=180)
    assert res["status"] == "succeeded", res
    assert any("final accuracy" in x for x in res["log"])
    ws = lv["workspace_id"]
    st = client.get(f"/api/tensorboard/{ws}").json()
    assert st["has_runs"] and not st["running"]
    r = client.post(f"/api/tensorboard/{ws}/start")
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("http://127.0.0.1:")
    assert httpx.get(url, timeout=10).status_code == 200
    assert client.post(f"/api/tensorboard/{ws}/heartbeat").json()["running"]
    assert client.post(f"/api/tensorboard/{ws}/stop").json()["stopped"]
    assert not client.get(f"/api/tensorboard/{ws}").json()["running"]

    # the tests pass and the level is worth 10
    res = run(client, lid, timeout=180)
    assert res["status"] == "succeeded", res
    assert level(client, lid)["points_awarded"] == 10

    # Compute: two envs, both in use
    comp = client.get("/api/compute").json()
    assert len(comp["envs"]) == 2 and all(e["in_use"] for e in comp["envs"]) and comp["disk_bytes"] > 0
    assert comp["runners"][0]["id"] == "local"


def test_nothing_to_implement(client, world):
    world["conn"].execute("UPDATE path_nodes SET implementability = 'theory' WHERE id = 'n1'")
    world["conn"].commit()
    n = client.get("/api/impl/node/n1").json()
    assert n["implementability"] == "none" and not any(x["applies"] for x in n["levels"])
    assert client.post("/api/impl/node/n1/levels/1").status_code == 409


def test_attach_folder_validates_the_path_and_never_copies(client, world, tmp_path):
    """Attach folder (gated sets): only an existing absolute folder is accepted, for a level that exists;
    the folder is recorded where it is and left untouched."""
    conn = world["conn"]
    lid = client.post("/api/impl/node/n1/levels/1").json()["level_id"]
    data = tmp_path / "imagenet"
    (data / "train" / "n01440764").mkdir(parents=True)
    (data / "train" / "n01440764" / "a.JPEG").write_bytes(b"\xff\xd8not really a jpeg")
    a_file = data / "train" / "n01440764" / "a.JPEG"
    before = {p: p.stat().st_mtime_ns for p in data.rglob("*")}

    def attached() -> list:
        return conn.execute("SELECT path FROM datasets WHERE name = 'ImageNet'").fetchall()

    body = {"name": "ImageNet", "n": 100}
    for bad in ("imagenet", "backend", str(tmp_path / "missing"), str(a_file), str(data / ".." / "nope")):
        r = client.post(f"/api/impl/levels/{lid}/dataset/attach", json={**body, "folder": bad})
        assert r.status_code == 400, (bad, r.text)
    r = client.post("/api/impl/levels/nope/dataset/attach", json={**body, "folder": str(data)})
    assert r.status_code == 404
    r = client.post(
        f"/api/impl/levels/{lid}/dataset/attach", json={"name": "NoSuchSet", "n": 1, "folder": str(data)}
    )
    assert r.status_code == 404
    assert attached() == []  # none of the refused requests recorded anything

    r = client.post(f"/api/impl/levels/{lid}/dataset/attach", json={**body, "folder": str(data)})
    assert r.status_code == 200, r.text
    assert [tuple(x) for x in attached()] == [(str(data),)]
    client.post(f"/api/impl/levels/{lid}/dataset/stop")
    wait_idle(client, timeout=60)
    assert {p: p.stat().st_mtime_ns for p in data.rglob("*")} == before  # read only: nothing moved or added
    assert not any(world["home"].rglob("a.JPEG"))  # and nothing copied into PaperPath's home
