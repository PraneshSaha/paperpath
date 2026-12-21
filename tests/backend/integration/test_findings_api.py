"""M11-1 (docs/phases/M11.md §11.8, API): select several questions, test them in one experiment, record a
finding per question citing one run; each question shows its stage and verdict, the timeline and the
experiment show them, and the learner's verdict is required."""

# ruff: noqa: F811

from __future__ import annotations

from tests.backend.integration.test_impl_api import world  # noqa: F401
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401


def _q(client, text: str, paper: int) -> str:
    r = client.post("/api/research-items", json={"kind": "question", "text": text, "source_paper_id": paper})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_questions_to_findings_through_the_api(client, world):
    paper = world["a"]
    qs = [_q(client, t, paper) for t in ("Grid size?", "Pooling needed?", "Speed at 9x9?")]
    pre = client.get("/api/experiments/prefill", params={"item_ids": qs}).json()
    assert [i["id"] for i in pre["items"]] == qs and pre["papers"][0]["id"] == paper and pre["existing"] == []
    assert client.get("/api/experiments/prefill", params={"item_ids": [*qs, "ri-nope"]}).status_code == 404

    bad = client.post("/api/experiments", json={"title": "x", "item_ids": [qs[0], "ri-nope"]})
    assert bad.status_code == 404 and client.get("/api/experiments").json()["experiments"] == []  # atomic
    eid = client.post("/api/experiments", json={"title": "Grid study", "item_ids": qs[:2]}).json()["id"]
    assert client.put(f"/api/experiments/{eid}/items", json={"item_ids": [qs[2], qs[0]]}).status_code == 200
    e = client.get(f"/api/experiments/{eid}").json()
    assert [i["id"] for i in e["items"]] == qs and all(i["stage"] == "testing" for i in e["items"])
    assert client.get("/api/research-items", params={"stage": "testing"}).json()["counts"]["testing"] == 3

    c = world["conn"]
    with c:
        c.execute("INSERT INTO impl_runs(id, kind, status, runner_id, experiment_id, created_at) VALUES ('run-00000000000a','command','succeeded','local',?,'x')", (eid,))  # fmt: skip
    no_verdict = {"item_ids": qs, "body": "x", "experiment_id": eid}
    assert client.post("/api/findings", json=no_verdict).status_code == 422  # the learner sets it
    r = client.post("/api/findings", json={**no_verdict, "verdict": "supported", "body": "7x7 wins.",
                                            "run_id": "run-00000000000a", "metrics": {"ap_small": 0.247}})  # fmt: skip
    assert r.status_code == 201 and len(r.json()["ids"]) == 3
    bad_metrics = {**no_verdict, "verdict": "mixed", "metrics": {"x": "high"}}
    assert client.post("/api/findings", json=bad_metrics).status_code == 400

    fid = r.json()["ids"][0]
    assert client.patch(f"/api/findings/{fid}", json={"answers": True}).status_code == 200
    one = client.get(f"/api/research-items/{qs[0]}").json()
    assert one["stage"] == "answered" and one["findings"][0]["metrics"] == {"ap_small": 0.247}
    assert client.get(f"/api/research-items/{qs[1]}").json()["stage"] == "testing"
    assert client.get("/api/research-items/ri-nope").status_code == 404

    tl = client.get("/api/journal", params={"kind": "finding"}).json()["entries"]
    assert len(tl) == 3 and all(x["finding"]["verdict"] == "supported" for x in tl)
    mine = client.get("/api/journal", params={"item_id": qs[0]}).json()["entries"]
    assert [x["id"] for x in mine] == [fid]
    md = client.get(f"/api/experiments/{eid}/export").text
    assert "Questions under test" in md and "finding: supported, answers it" in md

    assert client.delete(f"/api/experiments/{eid}/items/{qs[2]}").status_code == 200
    assert client.get(f"/api/research-items/{qs[2]}").json()["stage"] == "open"
    assert client.delete(f"/api/findings/{fid}").status_code == 200
    assert client.get(f"/api/research-items/{qs[0]}").json()["stage"] == "testing"


def test_a_new_question_from_a_finding(client, world):
    paper = world["a"]
    a = _q(client, "Grid size?", paper)
    fid = client.post(
        "/api/findings", json={"item_ids": [a], "verdict": "mixed", "body": "Small objects only."}
    ).json()["ids"][0]
    r = client.post(
        "/api/research-items",
        json={"kind": "question", "text": "Why small objects?", "parent_finding_id": fid},
    )
    assert r.status_code == 201, r.text
    b = client.get(f"/api/research-items/{r.json()['id']}").json()
    assert b["raised_by"]["item"]["id"] == a and b["raised_by"]["verdict"] == "mixed"
    assert b["source"]["label"] == "From a finding" and [p["id"] for p in b["papers"]] == [
        paper
    ]  # its papers carry over
    assert (
        client.post(
            "/api/research-items",
            json={"kind": "question", "text": "x", "parent_finding_id": "fd-000000000000"},
        ).status_code
        == 404
    )
