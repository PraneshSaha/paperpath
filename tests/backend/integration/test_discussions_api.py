"""M10-2 (docs/phases/M10.md §10.8 Integration) with the dev model: your agents; a discussion's turns in
order, with rounds and @mentions; a tool call shown on the turn and wrapped as untrusted; Stop; the token
cap; saving to the journal and a summary; question and journal discussions; lists."""

# ruff: noqa: F811

from __future__ import annotations

import time
import zlib

from tests.backend.integration.test_impl_api import wait_for, world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401


def _settled(client, did, timeout=60):
    return wait_for(
        lambda: (d := client.get(f"/api/discussions/{did}").json()) and not d["running"] and d, timeout, 0.1
    )


def _agents(client):
    return {a["name"]: a for a in client.get("/api/agents/mine").json()["agents"]}


def test_your_agents(client):
    a = _agents(client)
    assert {"Skeptic", "Methodologist", "Scout", "Builder", "Reviewer"} <= set(a), a.keys()
    assert all(x["builtin"] for x in a.values()) and a["Scout"]["tools"] == [
        "journal",
        "papers",
        "library",
        "lookup",
    ]
    r = client.post(
        "/api/agents/mine",
        json={"name": "Contrarian", "speciality": "Argue the other side.", "tools": ["web", "journal"]},
    )
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["handle"] == "contrarian" and new["tools"] == ["journal", "web"] and not new["builtin"]
    assert client.post("/api/agents/mine", json={"name": "contrarian"}).status_code == 409
    assert client.post("/api/agents/mine", json={"name": "X", "tools": ["shell"]}).status_code == 422
    assert client.post("/api/agents/mine", json={"name": "All"}).status_code == 422
    assert client.patch(f"/api/agents/mine/{new['id']}", json={"speciality": "x" * 4001}).status_code == 422
    assert client.delete(f"/api/agents/mine/{a['Skeptic']['id']}").status_code == 409, "built-ins stay"
    assert client.delete(f"/api/agents/mine/{new['id']}").status_code == 200
    assert "Contrarian" not in _agents(client)
    g = client.get("/api/agents/tools").json()
    assert [x["id"] for x in g["groups"]] == ["journal", "papers", "library", "lookup", "cited", "web"]
    assert [x["id"] for x in g["groups"] if x["network"]] == ["lookup", "cited", "web"]


def test_an_experiment_discussion(client, ai, world):
    a = _agents(client)
    sk, me = a["Skeptic"]["id"], a["Methodologist"]["id"]
    eid = client.post(
        "/api/experiments",
        json={"title": "Smaller grid", "hypothesis": "4x4 matches 7x7.", "paper_ids": [world["a"]]},
    ).json()["id"]
    client.post("/api/journal", json={"body": "First run looked fine.", "experiment_id": eid})
    r = client.post("/api/discussions", json={"kind": "experiment", "experiment_id": eid, "member_ids": [sk, me],
                                               "message": "Is the 4x4 grid enough?", "rounds": 2})  # fmt: skip
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    assert r.json()["posted"]["speakers"] == ["Skeptic", "Methodologist", "Skeptic", "Methodologist"]
    d = _settled(client, did)
    assert d["title"] == "Smaller grid" and [p["id"] for p in d["papers"]] == [world["a"]]
    agents_ = [t for t in d["turns"] if t["speaker"] == "agent"]
    assert [t["agent_name"] for t in agents_] == ["Skeptic", "Methodologist", "Skeptic", "Methodologist"]
    assert all(t["status"] == "ok" for t in agents_), [t["error"] for t in agents_]
    # each answer names the one before it: everyone saw the whole transcript so far
    assert "after Learner" in agents_[0]["text"] and "after Skeptic" in agents_[1]["text"]
    assert "round 2, after Methodologist" in agents_[2]["text"]
    assert d["tokens"] > 0 and all(t["input_tokens"] for t in agents_)

    # @mention: only the Methodologist answers; "use the journal" makes one journal tool call
    r = client.post(
        f"/api/discussions/{did}/messages", json={"text": "@methodologist use the journal, please"}
    )
    assert r.json()["speakers"] == ["Methodologist"]
    last = _settled(client, did)["turns"][-1]
    assert last["agent_name"] == "Methodologist" and "I checked the journal" in last["text"]
    assert [t["tool"] for t in last["tools"]] == ["journal_entries"] and last["tools"][0]["network"] is False
    trace = world["conn"].execute("SELECT trace_zlib FROM agent_run_traces WHERE run_id = ?", (last.get("agent_run_id") or
        world["conn"].execute("SELECT agent_run_id FROM discussion_turns WHERE id = ?", (last["id"],)).fetchone()[0],)).fetchone()  # fmt: skip
    assert b'<tool_result tool=\\"journal_entries\\">' in zlib.decompress(trace[0]), (
        "per-run tools are wrapped as untrusted"
    )
    assert (
        client.post(f"/api/discussions/{did}/messages", json={"text": "@scout thoughts?"}).status_code == 422
    )

    # save a turn to the journal: a note that says where it came from
    r = client.post(f"/api/discussions/{did}/turns/{agents_[0]['id']}/to-journal")
    assert r.status_code == 200, r.text
    e = next(
        x
        for x in client.get(f"/api/journal?experiment_id={eid}").json()["entries"]
        if x["id"] == r.json()["id"]
    )
    assert (
        e["source"]["agent"] == "Skeptic"
        and e["source"]["discussion"] == "Smaller grid"
        and e["discussion_id"] == did
    )
    s = client.post(f"/api/discussions/{did}/summary").json()["text"]
    assert "## Decisions" in s and "## Next experiments" in s
    assert client.post(f"/api/discussions/{did}/summary/save", json={"text": s}).status_code == 200

    # lists: by experiment, by paper; hidden once the experiment is removed
    assert [x["id"] for x in client.get(f"/api/discussions?experiment_id={eid}").json()["discussions"]] == [
        did
    ]
    assert did in [
        x["id"] for x in client.get(f"/api/discussions?paper_id={world['a']}").json()["discussions"]
    ]

    # Stop: the turn being written ends cancelled within 3 s; the next speaker never starts
    client.post(f"/api/discussions/{did}/messages", json={"text": "Think slowly about seeds."})
    wait_for(
        lambda: (t := client.get(f"/api/discussions/{did}").json()["turns"][-1])["speaker"] == "agent" and t,
        20,
        0.05,
    )
    time.sleep(0.5)
    t0 = time.time()
    assert client.post(f"/api/discussions/{did}/stop").json()["stopped"] is True
    d = _settled(client, did, 5)
    assert time.time() - t0 < 3
    tail = d["turns"][-1]
    assert tail["status"] == "cancelled" and tail["agent_name"] == "Skeptic", "Methodologist didn't start"
    assert d["turns"][-2]["speaker"] == "learner"

    # the cap: once spent, a new message is refused and says how to raise it
    used = client.get(f"/api/discussions/{did}").json()["tokens"]
    world["conn"].execute("UPDATE discussions SET token_cap = ? WHERE id = ?", (used + 500, did))
    world["conn"].commit()
    r = client.post(f"/api/discussions/{did}/messages", json={"text": "One more?"})
    assert r.status_code == 409 and "Preferences → Agents" in r.json()["detail"]

    assert client.delete(f"/api/experiments/{eid}").status_code == 200
    assert client.get(f"/api/discussions?experiment_id={eid}").json()["discussions"] == []


def test_question_and_journal_discussions(client, ai, world):
    a = _agents(client)
    c = world["conn"]
    with c:
        c.execute(
            "INSERT INTO research_items(id, kind, text, status, created_at, updated_at) VALUES ('ri-q','question','Why a fixed grid at all?','open','x','x')"
        )
        c.execute("INSERT INTO research_item_papers(item_id, paper_id) VALUES ('ri-q', ?)", (world["a"],))
    r = client.post(
        "/api/discussions",
        json={"kind": "question", "item_id": "ri-q", "member_ids": [a["Scout"]["id"]], "message": "Go"},
    )
    did = r.json()["id"]
    d = _settled(client, did)
    assert d["about"]["label"].startswith("Why a fixed grid") and [p["id"] for p in d["papers"]] == [
        world["a"]
    ]
    assert d["turns"][-1]["status"] == "ok"
    defaults = client.get("/api/discussions/defaults").json()
    assert (
        defaults["member_ids"] == [a["Skeptic"]["id"], a["Methodologist"]["id"]]
        and defaults["token_cap"] == 300_000
    )
    r = client.post("/api/discussions", json={"kind": "journal", "range_from": defaults["range_from"], "range_to": defaults["range_to"],
                                               "member_ids": [a["Reviewer"]["id"]]})  # fmt: skip
    assert r.status_code == 200 and client.get(f"/api/discussions/{r.json()['id']}").json()[
        "title"
    ].startswith("Journal")
    assert client.post("/api/discussions", json={"kind": "journal", "range_from": "2026-12-19", "range_to": "2026-01-01",
                                                  "member_ids": [a["Reviewer"]["id"]]}).status_code == 422  # fmt: skip
    assert (
        client.post(
            "/api/discussions", json={"kind": "socratic", "member_ids": [a["Reviewer"]["id"]]}
        ).status_code
        == 422
    )
    kinds = {x["kind"] for x in client.get("/api/discussions").json()["discussions"]}
    assert kinds == {"question", "journal"}


def test_look_back(client, ai, world):
    """M10-4: a Look back is a journal discussion the Reviewer leads: it opens with a question grounded in
    the entries; "Write it up" drafts the look-back sections; saved, the list says it's written up."""
    a = _agents(client)
    with world["conn"] as c:
        for i, body in enumerate(["Ran 4x4 once.", "4x4 looked fine on one seed."]):
            c.execute(
                "INSERT INTO journal_entries(id, kind, body_md, created_at, updated_at) VALUES (?, 'note', ?, ?, ?)",
                (f"je-lb{i}", body, "2026-12-15T10:00:00+00:00", "2026-12-15T10:00:00+00:00"),
            )
    rng = {"kind": "journal", "range_from": "2026-12-13", "range_to": "2026-12-19"}
    # only for the journal
    bad = client.post("/api/discussions", json={**rng, "kind": "question", "item_id": "x", "member_ids": [a["Skeptic"]["id"]], "preset": "look_back"})  # fmt: skip
    assert bad.status_code == 422
    r = client.post(
        "/api/discussions", json={**rng, "member_ids": [a["Skeptic"]["id"]], "preset": "look_back"}
    )
    did = r.json()["id"]
    d = _settled(client, did)
    # the Reviewer is always in, first, and opens; nobody else speaks until the learner does
    assert [m["name"] for m in d["members"]] == ["Reviewer", "Skeptic"]
    assert d["title"].startswith("Look back: 13 Dec") and d["preset"] == "look_back"
    assert [t["agent_name"] for t in d["turns"]] == ["Reviewer"] and "opening" in d["turns"][0]["text"]
    assert d["counts"]["entries"] >= 2
    client.post(f"/api/discussions/{did}/messages", json={"text": "@reviewer I set out to test 4x4."})
    d = _settled(client, did)
    assert [t["speaker"] for t in d["turns"]] == ["agent", "learner", "agent"]
    draft = client.post(f"/api/discussions/{did}/summary").json()["text"]
    assert "What I set out to do" in draft and "What's next" in draft
    row = lambda: next(x for x in client.get("/api/discussions").json()["discussions"] if x["id"] == did)  # noqa: E731
    assert row()["written_up"] is False
    assert client.post(f"/api/discussions/{did}/summary/save", json={"text": draft}).status_code == 200
    assert row()["written_up"] is True
