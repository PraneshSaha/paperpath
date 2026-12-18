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
from paperpath.services.quiz import short_title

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
    # what unlocks a locked paper names the paper whose quiz is in the way (A), not the locked paper itself
    by_id = {n["id"]: n for n in p["nodes"]}
    blocker = short_title(by_id["n1"]["title"])
    assert by_id["n1"]["unlock_hint"] is None
    for nid in ("n2", "n3"):
        assert blocker in by_id[nid]["unlock_hint"]
        assert short_title(by_id[nid]["title"]) not in by_id[nid]["unlock_hint"]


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
    # the branch's paper isn't in the library, so opening it queued exactly one download, for it
    fetches = [
        json.loads(r["payload_json"]) for r in conn.execute("SELECT * FROM jobs WHERE kind = 'paper_fetch'")
    ]
    assert [f["paper_id"] for f in fetches] == [902]
    assert client.post(f"/api/quiz/{q['id']}/submit", json={"answers": wrong}).status_code == 409
    assert client.get("/api/concepts/77").json()["mastery"]["level"] == "weak"
    # M8: the result outlives the path, as the paper's best score
    paper = conn.execute("SELECT paper_id FROM path_nodes WHERE id = 'n1'").fetchone()[0]
    best = conn.execute(
        "SELECT best_score, path_title FROM paper_quiz_best WHERE paper_id = ?", (paper,)
    ).fetchone()
    assert best[0] == pytest.approx(r["score"]) and best[1]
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
    best = conn.execute("SELECT best_score FROM paper_quiz_best WHERE paper_id = ?", (paper,)).fetchone()
    assert best[0] == pytest.approx(r2["score"]) and best[0] >= 0.7


def test_require_a_pass_keeps_the_next_paper_locked(client, world):
    assert client.put("/api/paths/P1/require-pass", json={"value": True}).json()["effective"] is True
    q = client.post("/api/quiz/paper/n1").json()
    wait_idle(client)
    q = client.get(f"/api/quiz/{q['id']}").json()
    r = client.post(f"/api/quiz/{q['id']}/submit", json={"answers": {}}).json()
    assert r["score"] == 0 and r["node"]["status"] == "retake"
    st = {n["id"]: n for n in client.get("/api/paths/P1").json()["nodes"]}
    assert st["n2"]["status"] == "locked" and st["n3"]["status"] == "locked"
    assert short_title(st["n1"]["title"]) in st["n2"]["unlock_hint"]  # still waiting on A's quiz
    assert world["conn"].execute("SELECT COUNT(*) FROM jobs WHERE kind = 'paper_fetch'").fetchone()[0] == 0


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
    # today's points (0.5 review + 1 for the 55-word note) land on today's cell and nowhere else
    days = t["heatmap"]["days"]
    assert t["points"] == 1.5 and days[-1]["day"] == t["day"] and days[-1]["points"] == 1.5
    assert all(d["points"] == 0 for d in days[:-1])
    assert [d["day"] for d in days] == sorted({d["day"] for d in days})  # one cell per day, in order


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


def test_two_simultaneous_submits_grade_and_pay_once(client, world, monkeypatch):
    """Double-click on Submit: both requests reach the grader before either saves; only one is recorded."""
    import asyncio
    import threading

    conn = world["conn"]
    q = client.post("/api/quiz/paper/n1").json()
    wait_idle(client)
    q = client.get(f"/api/quiz/{q['id']}").json()
    k = keys(conn, q["id"])
    answers = {
        x["id"]: str((k[x["id"]]["correct"] + 1) % 4) if x["kind"] == "mcq" else "no idea"
        for x in q["questions"]
    }
    rt = client.app.app.state.runtime
    real_run = rt.factory.run
    arrived = []

    async def gated_run(agent_id, deps, **kw):
        if agent_id == "quiz_grade":
            arrived.append(agent_id)
            for _ in range(100):  # wait (≤5 s) until the other submit is grading too
                if len(arrived) >= 2:
                    break
                await asyncio.sleep(0.05)
        return await real_run(agent_id, deps, **kw)

    monkeypatch.setattr(rt.factory, "run", gated_run)
    out: list = []

    def submit():
        out.append(client.post(f"/api/quiz/{q['id']}/submit", json={"answers": answers}))

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(arrived) == 2, "both submits should have been grading at once"
    assert sorted(r.status_code for r in out) == [200, 409]
    ok = next(r.json() for r in out if r.status_code == 200)
    n_q = len(q["questions"])
    attempts = conn.execute(
        "SELECT COUNT(*) FROM quiz_attempts a JOIN quiz_sessions s ON s.id = a.session_id WHERE s.quiz_id = ?",
        (q["id"],),
    ).fetchone()[0]
    assert attempts == n_q
    assert (
        conn.execute("SELECT COUNT(*) FROM review_cards WHERE source_kind = 'quiz'").fetchone()[0]
        == ok["cards_added"]
        == n_q
    )
    quiz_events = conn.execute("SELECT points FROM activity_events WHERE kind = 'quiz'").fetchall()
    assert [round(p, 3) for (p,) in quiz_events] == [round(ok["points"], 3)]
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE kind = 'paper_fetch'").fetchone()[0] == 1


def test_unknown_and_cross_path_ids_are_404_and_change_nothing(client, world):
    """Ids that don't exist, or that belong to another path, are refused without touching anything."""
    conn = world["conn"]
    with conn:
        conn.execute(
            "INSERT INTO paths(id, title, status, created_at, updated_at) VALUES ('P2', 'Draft', 'draft', ?, ?)",
            (NOW, NOW),
        )
        conn.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
            "status) VALUES ('m1','P2',901,'paper',0,0,0,0,'available')"
        )
    snapshot = lambda: conn.execute("SELECT * FROM path_nodes ORDER BY id").fetchall()  # noqa: E731
    before = snapshot()
    # a node of P1 addressed through P2, and P2's node through P1
    assert client.patch("/api/paths/P2/nodes/n1", json={"implementability": "theory"}).status_code == 404
    assert client.patch("/api/paths/P1/nodes/m1", json={"implementability": "theory"}).status_code == 404
    for method, url in [
        ("get", "/api/paths/nope"),
        ("get", "/api/quiz/node/nope"),
        ("post", "/api/quiz/paper/nope"),
        ("get", "/api/quiz/nope"),
        ("post", "/api/quiz/nope/retake"),
        ("put", "/api/paths/nope/require-pass"),
        ("get", "/api/threads/nope"),
        ("delete", "/api/threads/nope"),
        ("get", "/api/library/papers/999999"),
        ("delete", "/api/library/papers/999999"),
        ("get", "/api/papers/999999/reader"),
        ("post", "/api/library/papers/999999/retry"),
        ("get", "/api/concepts/999999"),
        ("get", "/api/jobs/nope"),
        ("get", "/api/impl/levels/nope"),
        ("get", "/api/impl/runs/nope"),
        ("post", "/api/review/nope/rate"),
        ("post", "/api/review/nope/check"),
        ("post", "/api/review/cards"),
        ("patch", "/api/providers/nope"),
    ]:
        body = {
            "/api/paths/nope/require-pass": {"value": True},
            "/api/review/nope/rate": {"rating": "good"},
            "/api/review/nope/check": {"answer": "x"},
            "/api/review/cards": {"annotation_id": "an-000000000000"},
            "/api/providers/nope": {"name": "x"},
        }.get(url)
        r = getattr(client, method)(url, **({"json": body} if body is not None else {}))
        assert r.status_code == 404, (method, url, r.status_code, r.text)
    r = client.post("/api/quiz/nope/submit", json={"answers": {}})
    assert r.status_code == 404
    assert snapshot() == before
    assert conn.execute("SELECT COUNT(*) FROM quizzes").fetchone()[0] == 0


def test_review_count_and_streak_follow_the_rollover_hour(client, world, monkeypatch):
    """Days roll over at 04:00 local: reviews done at 03:30 count for the day before, and that day closes
    (met → streak 1) only once 04:00 passes. Due cards are counted against the clock."""
    from paperpath.ingest.pdf_text import extract

    def at(iso: str) -> None:
        monkeypatch.setenv("PAPERPATH_DEV", "1")
        monkeypatch.setenv("PAPERPATH_NOW", iso)

    h = client.get("/api/settings/habit").json()
    assert (
        client.put(
            "/api/settings/habit", json={**h, "daily_goal_floor": 1, "day_rollover_hour": 4}
        ).status_code
        == 200
    )
    at("2027-03-09T22:00:00+00:00")
    s = client.get("/api/streak").json()
    assert s["day"] == "2027-03-09" and s["goal"] == 1 and s["streak"]["current"] == 0

    f = client.get(f"/api/papers/{world['a']}/reader").json()["file"]
    ex = extract(world["pdf"])
    cards = []
    for page, phrase in ((0, "Running a deep network"), (1, "GridPool divides every region")):
        i = ex.pages[page].text.index(phrase)
        rects = ex.pages[page].span_box(i, i + len(phrase))
        a = client.post(
            f"/api/files/{f['id']}/annotations", json={"page": page, "rects": rects, "tag": "key"}
        )
        assert a.status_code == 201, a.text
        cards.append(client.post("/api/review/cards", json={"annotation_id": a.json()["id"]}).json()["id"])
    assert client.get("/api/review/count").json() == {"due": 2}

    at("2027-03-10T03:30:00+00:00")  # after midnight, before the rollover: still the 9th
    assert client.get("/api/review/count").json() == {"due": 2}
    for cid in cards:
        assert client.post(f"/api/review/{cid}/rate", json={"rating": "good"}).json()["points"] == 0.5
    assert client.get("/api/review/count").json() == {"due": 0}
    s = client.get("/api/streak").json()
    assert s["day"] == "2027-03-09" and s["points"] == 1.0 and s["met"] and s["streak"]["current"] == 1

    at("2027-03-10T04:30:00+00:00")  # past the rollover: the 9th is closed as met, the 10th is empty
    s = client.get("/api/streak").json()
    assert s["day"] == "2027-03-10" and s["points"] == 0 and not s["met"]
    assert s["streak"]["current"] == 1 and s["streak"]["longest"] == 1
    days = {d["day"]: d["points"] for d in client.get("/api/streak/heatmap").json()["days"]}
    assert days["2027-03-09"] == 1.0 and days["2027-03-10"] == 0

    at("2027-03-12T05:00:00+00:00")  # the 10th and 11th were missed and there is no freeze
    s = client.get("/api/streak").json()
    assert s["day"] == "2027-03-12" and s["streak"]["current"] == 0 and s["streak"]["longest"] == 1
    # the cards come back once the clock passes their next due time, not before
    nxt = client.get("/api/review/due").json()["next_due"]
    from datetime import datetime, timedelta

    due_at = datetime.fromisoformat(nxt)
    at((due_at - timedelta(minutes=1)).isoformat())
    assert client.get("/api/review/count").json()["due"] < 2
    at((due_at + timedelta(days=1)).isoformat())
    assert client.get("/api/review/count").json() == {"due": 2}
