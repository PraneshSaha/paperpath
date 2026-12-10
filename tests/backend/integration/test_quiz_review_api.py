"""M4 end to end through the API on the dev model: pregeneration at 70%, the hidden key, grading, gating,
retake, require-a-pass, review cards from misses / confusing highlights / Add to review, points and Today
(docs/phases/M4.md §4)."""

# ruff: noqa: F811  (pytest fixtures imported from the M3 tests)

from __future__ import annotations

import json
import math

import pytest
from tests.backend.integration.test_library_reader import upload, wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.db.connect import open_connection

NOW = "2026-03-01T00:00:00+00:00"


@pytest.fixture()
def world(client, ai, pdfs, settings):
    """An active path: A (stage 1, spine, has a PDF) → B (spine, locked); C is a branch off A (locked)."""
    a = upload(client, pdfs["gridpool"])["imported"][0]["paper_id"]
    wait_idle(client)
    conn = open_connection(settings.db_path)
    with conn:
        conn.execute(
            "INSERT INTO papers(id, title, created_at, updated_at, is_in_library) VALUES "
            "(901, 'Faster Things: Region Proposals That Learn', ?, ?, 1), (902, 'A Side Paper', ?, ?, 0)",
            (NOW, NOW, NOW, NOW),
        )
        conn.execute(
            "INSERT INTO paths(id, title, status, created_at, updated_at) VALUES ('P1', 'Pooling path', 'active', ?, ?)",
            (NOW, NOW),
        )
        rows = [
            ("n1", a, 0, 0, 1, None, "available"),
            ("n2", 901, 1, 1, 1, None, "locked"),
            ("n3", 902, 1, 2, 0, "n1", "locked"),
        ]
        for nid, pid, stage, order, spine, branch, st in rows:
            conn.execute(
                "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
                "branch_of, status) VALUES (?,?,?,?,?,?,?,0,?,?)",
                (nid, "P1", pid, "paper", stage, order, spine, branch, st),
            )
        conn.execute("INSERT INTO concepts(id, name) VALUES (77, 'RoI pooling')")
        conn.execute(
            "INSERT INTO paper_concepts(paper_id, concept_id, role) VALUES (?, 77, 'introduces')", (a,)
        )
    yield {"a": a, "conn": conn, "pdf": pdfs["gridpool"]}
    conn.close()


def read_to(client, pid: int, share: float) -> None:
    pages = client.get(f"/api/papers/{pid}/reader").json()["file"]["page_count"]
    for p in range(max(1, math.ceil(pages * share))):
        assert client.put(f"/api/papers/{pid}/progress", json={"page": p, "active_s": 15}).status_code == 200


def keys(conn, quiz_id: str) -> dict[str, dict]:
    return {
        r[0]: {"kind": r[1], **json.loads(r[2])}
        for r in conn.execute(
            "SELECT id, qtype, answer_key_json FROM quiz_questions WHERE quiz_id = ?", (quiz_id,)
        )
    }


def test_quiz_is_written_at_70_percent_and_hides_its_key(client, world):
    a = world["a"]
    assert client.get(f"/api/papers/{a}/reader").json()["nodes"][0]["id"] == "n1"
    read_to(client, a, 0.4)
    assert client.get("/api/quiz/node/n1").json()["status"] == "none"
    read_to(client, a, 0.75)
    wait_idle(client)
    q = client.get("/api/quiz/node/n1").json()
    assert q["status"] == "ready" and 5 <= len(q["questions"]) <= 8
    kinds = [x["kind"] for x in q["questions"]]
    assert kinds.count("mcq") == 3 and kinds.count("short") >= 2
    raw = json.dumps(q)
    for secret in ('"correct"', '"answer"', '"rubric"', "Model answer"):
        assert secret not in raw
    assert all(x["page"] >= 1 for x in q["questions"])
    assert any(x["concept"] and x["concept"]["name"] == "RoI pooling" for x in q["questions"])
    p = client.get("/api/paths/P1").json()
    n1 = next(n for n in p["nodes"] if n["id"] == "n1")
    assert n1["status"] == "reading" and n1["quiz"]["status"] == "ready"
    n2 = next(n for n in p["nodes"] if n["id"] == "n2")
    assert n2["unlock_hint"].startswith("Unlocks when you finish the quiz on")


def test_fail_completes_with_review_then_retake_passes(client, world):
    conn = world["conn"]
    q = client.post("/api/quiz/paper/n1").json()
    wait_idle(client)
    q = client.get(f"/api/quiz/{q['id']}").json()
    k = keys(conn, q["id"])
    # answers saved as you go survive a reload
    first = q["questions"][0]["id"]
    assert (
        client.post(f"/api/quiz/{q['id']}/answer", json={"question_id": first, "response": "3"}).status_code
        == 204
    )
    assert client.get(f"/api/quiz/{q['id']}").json()["questions"][0]["response"] == "3"
    wrong = {
        x["id"]: str((k[x["id"]]["correct"] + 1) % 4) if x["kind"] == "mcq" else "no idea"
        for x in q["questions"]
    }
    out = client.post(f"/api/quiz/{q['id']}/submit", json={"answers": wrong})
    assert out.status_code == 200, out.text
    r = out.json()
    assert r["score"] < 0.7 and not r["passed"] and r["node"]["status"] == "needs_review"
    assert r["points"] == pytest.approx(5 + 10 * r["score"])
    assert all(x["result"] and x["answer"] for x in r["questions"]) and r["cards_added"] == len(
        q["questions"]
    )
    assert all(x["correct"] is not None for x in r["questions"] if x["kind"] == "mcq")
    # completion (not a pass) unlocks the next spine paper and the branch
    st = {n["id"]: n["status"] for n in client.get("/api/paths/P1").json()["nodes"]}
    assert st == {"n1": "needs_review", "n2": "available", "n3": "available"}
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE kind = 'paper_fetch' AND payload_json LIKE '%902%'"
        ).fetchone()[0]
        == 1
    )
    assert client.post(f"/api/quiz/{q['id']}/submit", json={"answers": wrong}).status_code == 409
    assert client.get("/api/concepts/77").json()["mastery"]["level"] == "weak"
    # retake: fresh questions, a pass clears "needs review", no second set of quiz points
    t = client.post(f"/api/quiz/{q['id']}/retake").json()
    assert t["id"] != q["id"] and t["status"] == "generating"
    wait_idle(client)
    t = client.get(f"/api/quiz/{t['id']}").json()
    assert t["attempt"] == 2
    assert not {x["prompt"] for x in t["questions"]} & {x["prompt"] for x in q["questions"]}
    k2 = keys(conn, t["id"])
    right = {
        x["id"]: str(k2[x["id"]]["correct"]) if x["kind"] == "mcq" else k2[x["id"]]["answer"]
        for x in t["questions"]
    }
    r2 = client.post(f"/api/quiz/{t['id']}/submit", json={"answers": right}).json()
    assert r2["passed"] and r2["node"]["status"] == "done" and r2["points"] == 0


def test_require_a_pass_keeps_the_next_paper_locked(client, world):
    assert client.put("/api/paths/P1/require-pass", json={"value": True}).json()["effective"] is True
    q = client.post("/api/quiz/paper/n1").json()
    wait_idle(client)
    q = client.get(f"/api/quiz/{q['id']}").json()
    r = client.post(f"/api/quiz/{q['id']}/submit", json={"answers": {}}).json()
    assert r["score"] == 0 and r["node"]["status"] == "retake"
    st = {n["id"]: n for n in client.get("/api/paths/P1").json()["nodes"]}
    assert st["n2"]["status"] == "locked" and st["n3"]["status"] == "locked"
    assert "GridPool" in st["n2"]["unlock_hint"]


def test_locked_papers_have_no_quiz(client, world):
    assert client.post("/api/quiz/paper/n2").status_code == 409


def test_review_cards_from_highlights_check_and_rate(client, world):
    a = world["a"]
    f = client.get(f"/api/papers/{a}/reader").json()["file"]
    from paperpath.ingest.pdf_text import extract

    ex = extract(world["pdf"])
    p1 = ex.pages[1]
    m = p1.text.index("GridPool divides every region")
    r1 = p1.span_box(m, m + len("GridPool divides every region of interest into a 7 by 7 grid"))
    p0 = ex.pages[0]
    s0 = p0.text.index("Running a deep network")
    r0 = p0.span_box(s0, s0 + len("Running a deep network"))
    conf = client.post(f"/api/files/{f['id']}/annotations", json={"page": 1, "rects": r1, "tag": "confusing"})
    assert conf.status_code == 201, conf.text
    key = client.post(
        f"/api/files/{f['id']}/annotations",
        json={"page": 0, "rects": r0, "tag": "key", "note_md": "word " * 55},
    )
    assert key.status_code == 201, key.text
    due = client.get("/api/review/due").json()
    assert due["count"] == 1 and due["cards"][0]["kind"] == "highlight"
    assert due["cards"][0]["front"].endswith("Explain this.") and "back" not in due["cards"][0]
    assert client.post("/api/review/cards", json={"annotation_id": key.json()["id"]}).json()["created"]
    assert (
        client.post("/api/review/cards", json={"annotation_id": key.json()["id"]}).json()["created"] is False
    )
    # Add to review on the Confusing highlight doesn't make a second card for it
    assert (
        client.post("/api/review/cards", json={"annotation_id": conf.json()["id"]}).json()["created"] is False
    )
    cards = client.get("/api/review/due").json()["cards"]
    assert len(cards) == 2
    manual = next(x for x in cards if x["kind"] == "manual")
    hl = next(x for x in cards if x["kind"] == "highlight")
    # no thread on the confusing highlight yet: no back, so no grading
    chk = client.post(f"/api/review/{hl['id']}/check", json={"answer": "something"}).json()
    assert not chk["has_back"] and chk["suggested"] is None
    empty = client.post(f"/api/review/{manual['id']}/check", json={"answer": ""}).json()
    assert empty["suggested"] == "again" and set(empty["intervals"]) == {"again", "hard", "good", "easy"}
    good = client.post(f"/api/review/{manual['id']}/check", json={"answer": "word word word"}).json()
    assert good["graded"] and good["suggested"] == "easy"
    r = client.post(
        f"/api/review/{manual['id']}/rate",
        json={"rating": "good", "response": "word", "grade": good["score"]},
    ).json()
    assert r["points"] == 0.5 and r["remaining"] == 1
    t = client.get("/api/today").json()
    legend = {x["kind"]: x["points"] for x in t["legend"]}
    assert legend["review"] == 0.5 and legend["note"] == 1
    assert t["due"]["review"] == 1 and t["path"]["id"] == "P1" and t["path"]["now"]["id"] == "n1"
    assert len(t["heatmap"]["days"]) == 182 and t["why_text"]


def test_habit_settings_validate(client):
    h = client.get("/api/settings/habit").json()
    assert h["day_rollover_hour"] == 4 and h["require_quiz_pass"] is False
    bad = {**h, "daily_goal_ceiling": 5, "daily_goal_floor": 10}
    assert client.put("/api/settings/habit", json=bad).status_code == 422
    assert client.put("/api/settings/habit", json={**h, "reminder_time": "25:00"}).status_code == 422
    ok = client.put(
        "/api/settings/habit", json={**h, "daily_goal_floor": 20, "reminder_enabled": True}
    ).json()
    assert ok["daily_goal_floor"] == 20 and ok["reminder_enabled"] is True
