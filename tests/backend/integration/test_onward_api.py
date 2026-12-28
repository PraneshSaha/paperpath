"""M8 (docs/phases/M8.md): paths built onward from what you've read. A question becomes a path that never
repeats a paper you've read (a failed quiz still counts as read), every read paper can be added back, a
quiz result outlives its path and carries over, and combining paths keeps unfinished primary papers."""

# ruff: noqa: F811

from __future__ import annotations

from tests.backend.conftest import build
from tests.backend.integration.test_library_reader import wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.db.connect import open_connection


def _sql(settings, q: str, *args) -> list:
    conn = open_connection(settings.db_path)
    try:
        with conn:
            return conn.execute(q, args).fetchall()
    finally:
        conn.close()


def _active(client, **body) -> dict:
    p = build(client, **body)
    assert client.post(f"/api/paths/{p['id']}/finalise").status_code == 200
    wait_idle(client, timeout=60)
    return client.get(f"/api/paths/{p['id']}").json()


def _read(settings, pid: str, n: int, status: str = "done") -> list[int]:
    """Mark the first n papers of a path read (as finishing their quizzes would)."""
    rows = _sql(
        settings, "SELECT id, paper_id FROM path_nodes WHERE path_id = ? ORDER BY order_idx LIMIT ?", pid, n
    )
    for nid, _ in rows:
        _sql(settings, "UPDATE path_nodes SET status = ? WHERE id = ?", status, nid)
    return [r[1] for r in rows]


def _item(client, **body) -> str:
    r = client.post("/api/research-items", json={"kind": "question", **body})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_a_question_becomes_a_path_that_never_repeats_what_youve_read(client, ai, settings):
    parent = _active(client)
    read = _read(settings, parent["id"], 3)
    failed = _read(settings, parent["id"], 4)[3:]  # the 4th: read, but its quiz went badly
    _sql(
        settings,
        "UPDATE path_nodes SET status = 'needs_review' WHERE path_id = ? AND paper_id = ?",
        parent["id"],
        failed[0],
    )
    linked = parent["nodes"][-1]["paper_id"]
    item = _item(
        client,
        text="Why do region proposals stay the bottleneck? " * 3,
        path_id=parent["id"],
        paper_ids=[linked],
    )

    pre = client.get(f"/api/research-items/{item}/extend").json()
    assert pre["parent_id"] == parent["id"] and pre["child"] is None
    known = [k["paper_id"] for k in pre["known"]]
    assert known[0] == linked, "the question's own papers come first"
    assert set(read) | set(failed) <= set(known), "a failed quiz still counts as read"
    assert any("needs review" in k["why"] for k in pre["known"] if k["paper_id"] == failed[0])

    r = client.post(f"/api/research-items/{item}/extend", json={"path_id": parent["id"], "known_ids": known})
    assert r.status_code == 201, r.text
    child_id = r.json()["id"]
    wait_idle(client, timeout=90)
    child = client.get(f"/api/paths/{child_id}").json()
    assert child["status"] == "draft", (child["error"], child["steps"])
    on = {n["paper_id"] for n in child["nodes"]}
    assert not on & set(known), "nothing you've read is on the new path"
    assert not {w["paper_id"] for w in child["why_not"]} & set(known), "read papers are listed apart"
    assert [k["paper_id"] for k in child["known"]] == known and not any(k["on_path"] for k in child["known"])
    assert child["parent"]["id"] == parent["id"] and child["extension_kind"] == "question"
    assert child["question"]["id"] == item and len(child["options"]["topic"]) <= 500

    # the question is linked and its stage is exploring (derived; the stored mark stays open); a second path
    # for it is refused with the first one's name
    it = next(i for i in client.get("/api/research-items").json()["items"] if i["id"] == item)
    assert it["stage"] == "exploring" and it["status"] == "open"
    again = client.post(f"/api/research-items/{item}/extend", json={"path_id": parent["id"], "known_ids": []})
    assert again.status_code == 409 and child["title"] in again.json()["detail"]

    # Add back: a read paper put on the draft on purpose, and it stays un-read for a fresh rebuild
    back = known[1]
    assert client.post(f"/api/paths/{child_id}/nodes", json={"paper_id": back}).status_code == 201
    child = client.get(f"/api/paths/{child_id}").json()
    assert back in {n["paper_id"] for n in child["nodes"]}
    assert back not in [k["paper_id"] for k in child["known"]] and back in child["options"]["kept_ids"]

    # a deleted child frees the question
    assert client.delete(f"/api/paths/{child_id}").status_code == 204
    pre = client.get(f"/api/research-items/{item}/extend").json()
    assert pre["child"] is None


def test_an_answered_question_stays_answered_and_a_question_needs_no_parent(client, ai, settings):
    parent = _active(client)
    paper = parent["nodes"][0]["paper_id"]
    item = _item(client, text="Can pooling be learned?", paper_ids=[paper])
    client.patch(f"/api/research-items/{item}", json={"status": "answered"})
    pre = client.get(f"/api/research-items/{item}/extend?path_id=").json()
    assert pre["parent_id"] is None and [k["paper_id"] for k in pre["known"]] == [paper]
    r = client.post(f"/api/research-items/{item}/extend", json={"path_id": None, "known_ids": [paper]})
    assert r.status_code == 201, r.text
    wait_idle(client, timeout=90)
    child = client.get(f"/api/paths/{r.json()['id']}").json()
    assert child["parent"] is None and child["question"]["status"] == "answered"
    assert paper not in {n["paper_id"] for n in child["nodes"]}


def test_a_quiz_result_outlives_its_path_and_carries_over(client, ai, settings):
    from paperpath.services.carry import record_quiz

    first = _active(client)
    passed, failed = first["nodes"][1]["paper_id"], first["nodes"][2]["paper_id"]
    conn = open_connection(settings.db_path)
    with conn:
        record_quiz(conn, passed, 0.86, first["title"])
        record_quiz(conn, failed, 0.62, first["title"])
        record_quiz(conn, passed, 0.40, "a lower retest")  # never lowers the best
    conn.close()
    assert client.delete(f"/api/paths/{first['id']}").status_code == 204  # the quizzes' path is gone

    second = build(client)
    on = {n["paper_id"]: n for n in second["nodes"]}
    assert passed in on and failed in on, "the same topic picks the same papers"
    assert client.post(f"/api/paths/{second['id']}/finalise").status_code == 200
    nodes = {n["paper_id"]: n for n in client.get(f"/api/paths/{second['id']}").json()["nodes"]}
    assert (
        nodes[passed]["status"] == "done"
        and "Passed on" in nodes[passed]["carried"]
        and "86%" in nodes[passed]["carried"]
    )
    assert nodes[failed]["status"] in ("needs_review", "retake") and "retest" in nodes[failed]["carried"]
    assert all(n["carried"] is None for k, n in nodes.items() if k not in (passed, failed))


def test_combining_paths_keeps_unfinished_primary_papers_and_skips_what_youve_read(client, ai, settings):
    a = _active(client)
    b = _active(client, topic="Region-based object detection")
    read = _read(settings, a["id"], 2)
    keep = a["nodes"][-1]["paper_id"]
    assert client.put(f"/api/paths/{a['id']}/primary/{keep}", json={"value": True}).status_code == 200
    wait_idle(client, timeout=60)

    assert client.get(f"/api/paths-combine/preview?ids={a['id']}").status_code == 422, "two at least"
    draft = build(client, topic="Mask R-CNN")
    bad = client.get(f"/api/paths-combine/preview?ids={a['id']},{draft['id']}")
    assert bad.status_code == 409 and "finalised" in bad.json()["detail"]
    pre = client.get(f"/api/paths-combine/preview?ids={a['id']},{b['id']}").json()
    assert [x["paper_id"] for x in pre["anchors"]] == [keep]
    known = [k["paper_id"] for k in pre["known"]]
    assert set(read) <= set(known) and keep not in known

    empty = client.post("/api/paths-combine", json={"parent_ids": [a["id"], b["id"]], "goal": "  "})
    assert empty.status_code == 422
    r = client.post(
        "/api/paths-combine",
        json={
            "parent_ids": [a["id"], b["id"]],
            "goal": "Fast detectors end to end",
            "anchor_ids": [keep],
            "known_ids": known,
        },
    )
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    wait_idle(client, timeout=90)
    c = client.get(f"/api/paths/{cid}").json()
    assert c["status"] == "draft", (c["error"], c["steps"])
    on = {n["paper_id"]: n for n in c["nodes"]}
    assert keep in on and on[keep]["primary"] == "primary", "kept, and still primary"
    assert not set(on) & set(known)
    assert c["built_from"] == "built from 2 combined paths" and [p["id"] for p in c["parents"]] == [
        a["id"],
        b["id"],
    ]
    assert [x["id"] for x in client.get(f"/api/paths/{a['id']}").json()["combined_into"]] == [cid]

    # a deleted parent keeps its name on the child, unlinked
    assert client.delete(f"/api/paths/{b['id']}").status_code == 204
    c = client.get(f"/api/paths/{cid}").json()
    assert c["parents"][1] == {"id": None, "title": b["title"]}


def test_a_long_question_is_cut_for_the_topic_and_kept_whole_as_context():
    from paperpath.services.onward import topic_of

    q = "Why do region proposals stay slow? " + "x" * 30 + ". " + "more words " * 600
    t = topic_of(q)
    assert len(t) <= 500 and q.startswith(t) and q[len(t)] == " ", "cut at a word (or sentence) end"
    early = "First. " + "word " * 200
    assert topic_of(early).endswith("word"), "a sentence end too near the start isn't used"
    late = "word " * 80 + "end of a sentence. " + "word " * 100
    assert topic_of(late).endswith("sentence."), "a late enough sentence end is"
    assert topic_of("Short one?") == "Short one?"


def test_a_carried_failure_must_be_retested_when_the_path_requires_a_pass(client, ai, settings):
    from paperpath.services.carry import record_quiz

    first = build(client)
    paper = first["nodes"][0]["paper_id"]
    conn = open_connection(settings.db_path)
    with conn:
        record_quiz(conn, paper, 0.5, "an older path")
    conn.close()
    assert client.put(f"/api/paths/{first['id']}/require-pass", json={"value": True}).status_code == 200
    assert client.post(f"/api/paths/{first['id']}/finalise").status_code == 200
    n = next(x for x in client.get(f"/api/paths/{first['id']}").json()["nodes"] if x["paper_id"] == paper)
    assert n["status"] == "retake" and "50%" in n["carried"] and "an older path" in n["carried"]
