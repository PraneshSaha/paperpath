"""M15 (docs/phases/M15.md) through the API: POST /focus, the reader and the wide view sharing one slot, no
points for focus outside the reader, adding a node reattributes, the experiment milestones' routes publish on
real transitions only, a remote run's start is its First run, /learning-speed and /paths/{id}/experiments,
and the boot backfill skipping orphaned events with foreign keys on."""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.backend.conftest import build
from tests.backend.integration.test_impl_api import world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.services import focus

NOW = "2026-12-19T10:00:00+00:00"


def _clock(monkeypatch, start: int = 1_900_000_000):
    t = {"now": start}
    monkeypatch.setattr(focus, "_now_s", lambda now=None: t["now"])
    return t


def _spy(client):
    rt = client.app.app.state.runtime
    seen: list[tuple[str, dict]] = []
    original = rt.bus.publish

    def spy(type_, **data):
        seen.append((type_, data))
        return original(type_, **data)

    rt.bus.publish = spy
    return seen, lambda: setattr(rt.bus, "publish", original)


def _primary(world, path_id="P1"):
    with world["conn"] as c:
        c.execute(
            "INSERT INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,1,?)",
            (path_id, world["a"], NOW),
        )


def test_focus_needs_exactly_one_target_and_earns_no_points(client, world, monkeypatch):
    t = _clock(monkeypatch)
    a = world["a"]
    assert client.post("/api/focus", json={"active_s": 15}).status_code == 422
    assert (
        client.post(
            "/api/focus", json={"paper_id": a, "experiment_id": "exp-000000000000", "active_s": 15}
        ).status_code
        == 422
    )
    assert client.post("/api/focus", json={"paper_id": 999999, "active_s": 15}).status_code == 404
    c = world["conn"]
    points = c.execute("SELECT COUNT(*), COALESCE(SUM(points), 0) FROM activity_events").fetchone()
    assert client.post("/api/focus", json={"paper_id": a, "active_s": 15}).status_code == 204
    assert client.post("/api/focus", json={"paper_id": a, "active_s": 0}).status_code == 204  # nothing
    assert tuple(
        c.execute("SELECT COUNT(*), COALESCE(SUM(points), 0) FROM activity_events").fetchone()
    ) == tuple(points)
    # the reader and the wide view open on the same paper: one slot
    t["now"] += 15
    client.put(f"/api/papers/{a}/progress", json={"page": 0, "active_s": 15})
    client.post("/api/focus", json={"paper_id": a, "active_s": 15})
    rows = c.execute("SELECT surface FROM focus_slots WHERE paper_id = ? ORDER BY slot", (a,)).fetchall()
    assert [r[0] for r in rows] == ["passes", "read"]


def test_a_path_only_discussion_records_nothing(client, world, monkeypatch):
    _clock(monkeypatch)
    with world["conn"] as c:
        c.execute(
            "INSERT INTO discussions(id, title, kind, path_id, token_cap, created_at, updated_at) "
            "VALUES ('d-1', 'Socratic', 'socratic', 'P1', 1000, ?, ?)",
            (NOW, NOW),
        )
    assert client.post("/api/focus", json={"discussion_id": "d-1", "active_s": 15}).status_code == 204
    assert world["conn"].execute("SELECT COUNT(*) FROM focus_slots").fetchone()[0] == 0


def test_adding_a_node_fills_the_passes_of_earlier_slots(client, world, monkeypatch):
    t = _clock(monkeypatch)
    a = world["a"]
    _primary(world)
    with world["conn"] as c:
        c.execute("UPDATE paths SET archived_at = ? WHERE id = 'P1'", (NOW,))
    for _ in range(3):
        t["now"] += 15
        client.post("/api/focus", json={"paper_id": a, "active_s": 15})
    c = world["conn"]
    assert {r[0] for r in c.execute("SELECT pass_no FROM focus_slots WHERE paper_id = ?", (a,))} == {None}
    draft = build(client)
    r = client.post(f"/api/paths/{draft['id']}/nodes", json={"paper_id": a})
    assert r.status_code == 201, r.text
    assert {r[0] for r in c.execute("SELECT pass_no FROM focus_slots WHERE paper_id = ?", (a,))} == {1}


def test_learning_speed_and_the_passes_page_read_the_same_numbers(client, world, monkeypatch):
    t = _clock(monkeypatch)
    a = world["a"]
    _primary(world)
    for _ in range(4):
        t["now"] += 15
        client.put(f"/api/papers/{a}/progress", json={"page": 0, "active_s": 15})
    sp = client.get("/api/learning-speed").json()
    assert [p["paper_id"] for p in sp["papers"]] == [a]
    assert sp["current"][0]["paper_id"] == a and sp["current"][0]["pass"] == 1
    assert sp["papers"][0]["passes"][0]["active_s"] == 4 * focus.SLOT
    assert {r["pass"] for r in sp["trend"]} == {1, 2, 3, 4, 5, "e2e"}
    mine = client.get(f"/api/papers/{a}/passes").json()["time"]
    assert mine["passes"] == sp["papers"][0]["passes"] and mine["active_s"] == sp["papers"][0]["active_s"]


def test_milestone_routes_publish_only_on_real_transitions(client, world, monkeypatch):
    _clock(monkeypatch)
    eid = client.post("/api/experiments", json={"title": "Pooling", "paper_ids": [world["a"]]}).json()["id"]
    e = client.get(f"/api/experiments/{eid}").json()
    assert e["milestones"]["coding_at"] is None and e["milestones"]["first_run_at"] is None
    main = (Path(e["folder"]) / "main.py").read_text()
    seen, undo = _spy(client)
    try:
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": main})  # unchanged
        assert client.get(f"/api/experiments/{eid}").json()["milestones"]["coding_at"] is None
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": main + "\nprint(2)\n"})
        client.put(f"/api/experiments/{eid}/file", json={"path": "main.py", "text": main + "\nprint(3)\n"})
        changed = [d for k, d in seen if k == "journal.changed" and d.get("experiment_id") == eid]
        assert len(changed) == 1  # the first changed save only
    finally:
        undo()
    assert client.get(f"/api/experiments/{eid}").json()["milestones"]["coding_at"]
    # a notebook's code cell edit is Started coding too
    e2 = client.post("/api/experiments", json={"title": "Notebook one"}).json()["id"]
    nb = client.post(f"/api/experiments/{e2}/notebooks", json={"name": "a.ipynb"})
    assert nb.status_code in (200, 201), nb.text
    path = nb.json().get("path", "a.ipynb")
    v = client.get(f"/api/experiments/{e2}/notebook", params={"path": path}).json()
    md = {"op": "insert", "type": "markdown", "source": "# notes", "id": "md-1"}
    client.patch(f"/api/experiments/{e2}/notebook", params={"path": path}, json={"ops": [md]})
    assert client.get(f"/api/experiments/{e2}").json()["milestones"]["coding_at"] is None
    first = v["cells"][0]["id"]
    out = client.patch(
        f"/api/experiments/{e2}/notebook",
        params={"path": path},
        json={"ops": [{"op": "set_source", "id": first, "source": "x = 1"}]},
    )
    assert out.status_code == 200 and "code_changed" not in out.json()
    assert client.get(f"/api/experiments/{e2}").json()["milestones"]["coding_at"]


def test_a_remote_run_reaching_running_is_the_first_run(client, world, monkeypatch, tmp_path):
    from paperpath.services import remote_runs

    rt = client.app.app.state.runtime
    eid = client.post("/api/experiments", json={"title": "Remote"}).json()["id"]
    folder = Path(client.get(f"/api/experiments/{eid}").json()["folder"])
    (folder / "train.py").write_text("print('mine')\n")  # code written outside the app
    with world["conn"] as c:
        c.execute(
            "INSERT INTO impl_runs(id, runner_id, experiment_id, status, created_at) VALUES ('run-000000000001', 'local', ?, 'queued', ?)",
            (eid, NOW),
        )

    class Drv:
        def __init__(self):
            self.rt = rt
            self.home = Path(rt.settings.home)

    async def go(**cols):
        await remote_runs._set_ref(Drv(), "run-000000000001", {}, **cols)

    asyncio.run(go(status="provisioning", started_at=NOW))  # RunPod's provisioning isn't a start
    assert client.get(f"/api/experiments/{eid}").json()["milestones"]["first_run_at"] is None
    asyncio.run(go(status="running"))
    m = client.get(f"/api/experiments/{eid}").json()
    assert (
        m["milestones"]["first_run_kind"] == "run"
        and m["milestones"]["coding_approx"]
        and m["status"] == "running"
    )


def test_path_experiments_route_and_learning_speed_rows_agree(client, world):
    eid = client.post("/api/experiments", json={"title": "On the path", "paper_ids": [world["a"]]}).json()[
        "id"
    ]
    client.patch(f"/api/experiments/{eid}", json={"status": "done"})
    one = client.get("/api/paths/P1/experiments").json()
    rows = {r["path_id"]: r for r in client.get("/api/learning-speed").json()["experiments"]["paths"]["rows"]}
    assert one["counts"]["done"] == rows["P1"]["done"] == 1
    assert one["papers_with"] == rows["P1"]["papers_with"] == 1
    assert [w["done"] for w in one["weeks"]] == rows["P1"]["weeks"]
    assert client.get("/api/paths/nope/experiments").status_code == 404


def test_boot_backfill_skips_orphaned_events_with_foreign_keys_on(tmp_path):
    from paperpath.db.connect import open_connection
    from paperpath.db.migrate import migrate

    db = tmp_path / "pp.db"
    conn = open_connection(db)
    migrate(conn, db_path=db)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO papers(id, title, created_at, updated_at) VALUES (1, 'P', ?, ?)", (NOW, NOW))
    for i, pid in enumerate((1, 1, 77)):  # 77: a paper merged away (activity_events has no FK)
        conn.execute(
            "INSERT INTO activity_events(id, ts, day, kind, points, idempotency_key, paper_id) VALUES (?,?,?,?,?,?,?)",
            (f"ev-{i}", f"2026-12-19T10:00:{i * 20:02d}+00:00", "2026-12-19", "read", 0.25, f"k{i}", pid),
        )
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    assert focus.backfill(conn)
    conn.commit()
    assert tuple(conn.execute("SELECT COUNT(*), COUNT(DISTINCT paper_id) FROM focus_slots").fetchone()) == (
        2,
        1,
    )
    assert json.loads(
        conn.execute("SELECT value_json FROM settings WHERE key = ?", (focus.BACKFILL_KEY,)).fetchone()[0]
    )
    conn.close()
