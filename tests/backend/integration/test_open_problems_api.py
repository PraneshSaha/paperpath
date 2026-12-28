"""M6 open problems end to end on the dev model (docs/phases/M6.md §1.4–1.6): mined at finalise and hidden,
the stage locked until every spine paper is complete, a Socratic session (streamed turns, I'm done), the
assessment and reveal with +15 points once, and Extend from an open problem into a linked child path."""

# ruff: noqa: F811

from __future__ import annotations

import time
import zlib

from tests.backend.conftest import build
from tests.backend.integration.test_library_reader import wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.db.connect import open_connection


def wait_for(fn, timeout: float = 60, every: float = 0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise AssertionError("timed out")


def test_open_problems_stage(client, ai, settings):
    p = build(client)
    pid = p["id"]
    assert (
        client.get(f"/api/paths/{pid}/open-problems").json()["mining"]["status"] is None
    )  # not before finalise
    assert client.post(f"/api/paths/{pid}/finalise").status_code == 200
    wait_idle(client, timeout=60)
    st = client.get(f"/api/paths/{pid}/open-problems").json()
    assert st["mining"]["status"] == "ready" and st["mining"]["count"] >= 2, st["mining"]
    assert st["problems"] == [], "hidden until the reveal"
    assert not st["unlocked"] and st["spine_left"] == st["spine_total"] > 0
    assert st["prompt"].strip()

    # locked: a session can't start yet
    long = (
        "Small objects are still hard because downsampling loses detail, and detectors break under domain shift "
        "when the camera changes. I'm not sure real-time detection on phones is solved either."
    )
    r = client.post(f"/api/paths/{pid}/open-problems/session", json={"answer": long})
    assert r.status_code == 409
    assert client.get(f"/api/paths/{pid}/open-problems").json()["session"] is None  # nothing was started

    conn = open_connection(settings.db_path)
    with conn:
        conn.execute("UPDATE path_nodes SET status = 'done' WHERE path_id = ? AND is_on_spine = 1", (pid,))
    conn.close()
    st = client.get(f"/api/paths/{pid}/open-problems").json()
    assert st["unlocked"]

    assert (
        client.post(f"/api/paths/{pid}/open-problems/session", json={"answer": "too short"}).status_code
        == 422
    )
    sid = client.post(f"/api/paths/{pid}/open-problems/session", json={"answer": long}).json()["session_id"]

    def session() -> dict:
        return client.get(f"/api/paths/{pid}/open-problems").json()["session"]

    s = wait_for(lambda: (x := session())["turns"] == 1 and not x["running"] and x)
    assert s["status"] == "debating" and [t["who"] for t in s["transcript"]][:2][1] == "opponent"
    assert s["transcript"][0]["text"] == long and s["transcript"][1]["text"].strip()
    # the hidden problems never reach the page while debating
    assert client.get(f"/api/paths/{pid}/open-problems").json()["problems"] == []

    for reply in (
        "FPN's finest level is still coarse for tiny objects, because of the stride.",
        "Rare classes get few gradients.",
    ):
        assert client.post(f"/api/socratic/{sid}/reply", json={"text": reply}).status_code == 200
        n = session()["turns"]
        wait_for(lambda n=n: (x := session())["turns"] == n + 1 and not x["running"] and x)
    assert client.post(f"/api/socratic/{sid}/reply", json={"text": "  "}).status_code == 422

    assert client.post(f"/api/socratic/{sid}/done").status_code == 200
    s = wait_for(lambda: (x := session())["status"] == "assessed" and x)
    a = s["assessment"]
    assert all(
        1 <= a[k]["score"] <= 5 for k in ("coverage", "depth", "evidence", "calibration", "originality")
    )
    assert a["coverage"]["score"] >= 3 and a["total"] >= 5 and a["verdict"]
    assert s["points_awarded"] == 15
    st = client.get(f"/api/paths/{pid}/open-problems").json()
    probs = st["problems"]
    assert len(probs) >= 2 and all(x["revealed"] and x["sources"] for x in probs)
    assert all(x["sources"][0]["title"] for x in probs)
    assert client.post(f"/api/socratic/{sid}/reply", json={"text": "more"}).status_code == 409
    today = client.get("/api/streak").json()
    row = next(x for x in today["legend"] if x["kind"] == "open_problems")
    assert row["points"] == 15

    # a second session doesn't pay again
    sid2 = client.post(f"/api/paths/{pid}/open-problems/session", json={"answer": long}).json()["session_id"]
    wait_for(lambda: (x := session())["id"] == sid2 and x["turns"] == 1 and not x["running"])
    client.post(f"/api/socratic/{sid2}/done")
    s = wait_for(lambda: (x := session())["status"] == "assessed" and x)
    assert s["points_awarded"] == 0

    # Extend from an open problem: a child path, linked both ways
    op = probs[0]
    r = client.post(f"/api/paths/{pid}/extend", json={"kind": "open_problem", "ref": op["id"]})
    assert r.status_code == 201, r.text
    child = r.json()
    assert child["topic"] == op["statement"]
    wait_idle(client, timeout=60)
    c = client.get(f"/api/paths/{child['id']}").json()
    assert c["status"] == "draft", c.get("error")
    assert client.get(f"/api/paths/{pid}/open-problems").json()["problems"][0]["child_path_id"] == child["id"]
    assert (
        client.post(f"/api/paths/{pid}/extend", json={"kind": "open_problem", "ref": op["id"]}).status_code
        == 409
    )
    # the other kinds
    assert client.post(f"/api/paths/{pid}/extend", json={"kind": "frontier"}).status_code == 201
    assert client.post(f"/api/paths/{pid}/extend", json={"kind": "deeper", "ref": "99"}).status_code == 404
    wait_idle(client, timeout=60)


def test_socratic_stop_ask_again_and_reply_after_a_stop(client, ai, settings):
    """M10-1: Stop ends the opponent's turn without saving or counting it; Ask again re-runs it on the
    learner's last message; a reply after a stop joins that message, so the opponent never misses it."""
    p = build(client)
    pid = p["id"]
    client.post(f"/api/paths/{pid}/finalise")
    wait_idle(client, timeout=60)
    conn = open_connection(settings.db_path)
    with conn:
        conn.execute("UPDATE path_nodes SET status = 'done' WHERE path_id = ? AND is_on_spine = 1", (pid,))
    conn.close()

    def session() -> dict:
        return client.get(f"/api/paths/{pid}/open-problems").json()["session"]

    answer = (
        "Please answer slowly. Small objects are still hard because downsampling loses detail, and detectors "
        "break under domain shift when the camera changes."
    )
    sid = client.post(f"/api/paths/{pid}/open-problems/session", json={"answer": answer}).json()["session_id"]
    wait_for(lambda: session()["running"], 10, 0.05)
    time.sleep(0.6)  # some words are out
    t0 = time.time()
    assert client.post(f"/api/socratic/{sid}/stop").json()["stopped"] is True
    s = wait_for(lambda: (x := session()) and not x["running"] and x, 10, 0.1)
    assert time.time() - t0 < 3
    assert s["turns"] == 0 and [t["who"] for t in s["transcript"]] == ["learner"]  # nothing kept, not counted
    assert client.post(f"/api/socratic/{sid}/stop").json()["stopped"] is False  # nothing running

    # a reply now joins the unanswered message; the opponent answers once
    assert client.post(f"/api/socratic/{sid}/reply", json={"text": "Also: tiny datasets."}).status_code == 200
    s = wait_for(lambda: (x := session())["turns"] == 1 and not x["running"] and x)
    assert [t["who"] for t in s["transcript"]] == ["learner", "opponent"]
    assert (
        s["transcript"][0]["text"].startswith("Please answer slowly")
        and "tiny datasets" in s["transcript"][0]["text"]
    )

    # Ask again is only for an unanswered message
    assert client.post(f"/api/socratic/{sid}/again").status_code == 409
    client.post(f"/api/socratic/{sid}/reply", json={"text": "Push back slowly on that, please."})
    wait_for(lambda: session()["running"], 10, 0.05)
    time.sleep(0.4)
    client.post(f"/api/socratic/{sid}/stop")
    wait_for(lambda: not session()["running"], 10, 0.1)
    assert client.post(f"/api/socratic/{sid}/again").status_code == 200
    s = wait_for(lambda: (x := session())["turns"] == 2 and not x["running"] and x)
    assert [t["who"] for t in s["transcript"]] == ["learner", "opponent", "learner", "opponent"]

    # M10-3: the debate is a socratic discussion on the engine, invisible to the generic routes
    did = s["discussion_id"]
    assert did and client.get(f"/api/discussions/{did}").status_code == 404
    assert all(d["id"] != did for d in client.get("/api/discussions").json()["discussions"])
    assert client.post(f"/api/discussions/{did}/messages", json={"text": "hi"}).status_code == 404
    conn = open_connection(settings.db_path)
    rows = conn.execute(
        "SELECT speaker, status, agent_id FROM discussion_turns WHERE discussion_id = ? ORDER BY seq", (did,)
    ).fetchall()
    # stopped opponent turns are kept as cancelled (their tokens count) but not shown
    assert [r[1] for r in rows if r[0] == "agent"].count("cancelled") == 2
    assert {r[2] for r in rows if r[0] == "agent"} == {"ag-opponent"}
    assert conn.execute("SELECT COUNT(*) FROM agent_runs WHERE discussion_id = ?", (did,)).fetchone()[0] >= 4
    # no conversation store: the last turn is sent the papers, the problems and the tagged transcript
    run = conn.execute(
        "SELECT agent_run_id FROM discussion_turns WHERE discussion_id = ? AND status = 'ok' ORDER BY seq DESC LIMIT 1",
        (did,),
    ).fetchone()[0]
    trace = zlib.decompress(
        conn.execute("SELECT trace_zlib FROM agent_run_traces WHERE run_id = ?", (run,)).fetchone()[0]
    )
    conn.close()
    assert b"the sourced open problems" in trace and b"the path's papers" in trace
    assert trace.count(b'<turn speaker=\\"Learner\\">') >= 2 and b"tiny datasets" in trace
