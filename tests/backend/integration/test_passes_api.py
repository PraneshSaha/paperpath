"""M7 (docs/phases/M7.md): PaperPath suggests primary papers and the learner decides; the five passes are the
learner's own and outlive the path; pass 2's dimensions are proposed only after an explicit choice and
never overwrite the learner's; the question bank; the Markdown export."""

# ruff: noqa: F811

from __future__ import annotations

from tests.backend.conftest import build
from tests.backend.integration.test_library_reader import wait_idle
from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.db.connect import open_connection


def _nodes(client, pid: str) -> list[dict]:
    return client.get(f"/api/paths/{pid}").json()["nodes"]


def _states(client, pid: str) -> dict[int, str]:
    return {n["paper_id"]: n["primary"] for n in _nodes(client, pid)}


def _sql(settings, q: str, *args) -> list:
    conn = open_connection(settings.db_path)
    try:
        with conn:
            return conn.execute(q, args).fetchall()
    finally:
        conn.close()


def test_suggestions_are_prompts_and_the_learners_choices_survive_a_rebuild(client, ai, settings):
    p = build(client)
    pid = p["id"]
    nodes = _nodes(client, pid)
    anchors = {n["paper_id"] for n in nodes if n["anchor"]}
    assert anchors, "the synthetic topic resolves some landmarks"
    st = _states(client, pid)
    # a topic path suggests its anchors; a suggestion isn't primary (no passes yet)
    assert {k for k, v in st.items() if v == "suggested"} == anchors
    assert all(n["passes"] is None for n in nodes)
    assert _sql(settings, "SELECT dims_status FROM paths WHERE id = ?", pid)[0][0] is None, (
        "no model call on a suggestion"
    )

    other = next(n["paper_id"] for n in nodes if not n["anchor"])
    dismissed, kept = sorted(anchors)[0], sorted(anchors)[1:]
    assert client.put(f"/api/paths/{pid}/primary/{other}", json={"value": True}).json()["state"] == "primary"
    assert (
        client.put(f"/api/paths/{pid}/primary/{dismissed}", json={"value": False}).json()["state"]
        == "dismissed"
    )
    marked = client.post(f"/api/paths/{pid}/primary/accept-all").json()["marked"]
    assert sorted(marked) == sorted(kept)  # exactly the remaining suggestions
    st = _states(client, pid)
    assert st[other] == "primary" and st[dismissed] == "dismissed" and all(st[k] == "primary" for k in kept)
    assert all(n["passes"] == ["open"] * 5 for n in _nodes(client, pid) if n["primary"] == "primary")

    # a rebuild mints new node ids; the choices are keyed on the paper, so they stay
    wait_idle(client, timeout=60)
    before = {n["id"] for n in _nodes(client, pid)}
    assert client.post(f"/api/paths/{pid}/retry?fresh=true").status_code == 200
    wait_idle(client, timeout=90)
    after = _nodes(client, pid)
    assert not before & {n["id"] for n in after}, "the rebuild made new nodes"
    st = _states(client, pid)
    assert other in st or dismissed in st, (
        "a decided paper is back after the rebuild, so this checks something"
    )
    if other in st:  # the rebuild may not pick the same papers; those it kept keep their choice
        assert st[other] == "primary"
    if dismissed in st:
        assert st[dismissed] == "dismissed"
        # "clear my choice" returns to the suggestion
        assert (
            client.put(f"/api/paths/{pid}/primary/{dismissed}", json={"value": None}).json()["state"]
            == "suggested"
        )

    # paper and folder paths make every chosen paper an anchor, so they suggest nothing
    _sql(settings, "UPDATE paths SET input_kind = 'papers' WHERE id = ?", pid)
    assert "suggested" not in _states(client, pid).values()
    # unknown paper → 404
    assert client.put(f"/api/paths/{pid}/primary/999999", json={"value": True}).status_code == 404


def test_dimensions_are_proposed_once_chosen_and_never_overwrite_the_learners(client, ai, settings):
    p = build(client)
    pid = p["id"]
    paper = next(n["paper_id"] for n in p["nodes"])
    client.put(f"/api/paths/{pid}/primary/{paper}", json={"value": True})
    wait_idle(client, timeout=60)
    d = client.get(f"/api/paths/{pid}/dimensions").json()
    assert d["status"] == "ready" and len(d["dimensions"]) >= 3 and not d["suggestions"], d
    assert all(x["source"] == "agent" for x in d["dimensions"])

    # the learner edits one, adds one and answers one
    first = d["dimensions"][0]
    assert (
        client.put(
            f"/api/paths/{pid}/dimensions/{first['id']}", json={"name": "My encoder", "question": "Mine?"}
        ).status_code
        == 200
    )
    mine = client.post(
        f"/api/paths/{pid}/dimensions", json={"name": "Control rate", "question": "At what Hz?"}
    ).json()["id"]
    key = f"p2.{first['id']}"
    assert (
        client.put(
            f"/api/papers/{paper}/passes/answers/{key}", json={"text": "A ViT over patches."}
        ).status_code
        == 200
    )

    # "Propose more" adds suggestions beside them; nothing of the learner's changes
    client.post(f"/api/paths/{pid}/dimensions/propose", json={"more": True})
    wait_idle(client, timeout=60)
    d2 = client.get(f"/api/paths/{pid}/dimensions").json()
    names = [x["name"] for x in d2["dimensions"]]
    assert (
        "My encoder" in names
        and "Control rate" in names
        and len(d2["dimensions"]) == len(d["dimensions"]) + 1
    )
    assert d2["suggestions"] and not {s["name"].lower() for s in d2["suggestions"]} & {
        n.lower() for n in names
    }
    keep = d2["suggestions"][0]["id"]
    client.post(f"/api/paths/{pid}/dimensions/{keep}/keep")
    assert keep in [x["id"] for x in client.get(f"/api/paths/{pid}/dimensions").json()["dimensions"]]

    # removing a dimension keeps its answer (soft delete), and it leaves the comparison
    client.delete(f"/api/paths/{pid}/dimensions/{first['id']}")
    assert (
        client.get(f"/api/papers/{paper}/passes?path_id={pid}").json()["answers"][key]
        == "A ViT over patches."
    )
    cmp = client.get(f"/api/paths/{pid}/comparison").json()
    assert first["id"] not in [x["id"] for x in cmp["dimensions"]] and mine in [
        x["id"] for x in cmp["dimensions"]
    ]
    assert [r["paper_id"] for r in cmp["rows"]] == [paper]  # only primary papers


def test_with_no_model_nothing_is_proposed_and_the_path_says_why(client, ai, settings):
    p = build(client)
    pid = p["id"]
    assert client.delete(f"/api/providers/{ai['id']}").status_code == 204
    paper = p["nodes"][0]["paper_id"]
    client.put(f"/api/paths/{pid}/primary/{paper}", json={"value": True})
    d = client.get(f"/api/paths/{pid}/dimensions").json()
    assert d["status"] == "no_model" and d["error"] and d["dimensions"] == []
    assert not _sql(settings, "SELECT 1 FROM jobs WHERE kind = 'pass_dimensions'")
    # the learner can still add their own
    assert (
        client.post(
            f"/api/paths/{pid}/dimensions", json={"name": "Loss", "question": "What prevents collapse?"}
        ).status_code
        == 201
    )
    assert client.post(f"/api/paths/{pid}/dimensions/propose", json={"more": True}).status_code == 409


def test_answers_are_the_papers_and_outlive_the_path(client, ai, settings):
    p = build(client)
    pid = p["id"]
    paper = p["nodes"][0]["paper_id"]
    client.put(f"/api/paths/{pid}/primary/{paper}", json={"value": True})
    wait_idle(client, timeout=60)
    assert (
        client.put(f"/api/papers/{paper}/passes/answers/p1.problem", json={"text": "Slow detectors."}).json()[
            "strip"
        ][0]
        == "started"
    )
    assert (
        client.put(
            f"/api/papers/{paper}/passes/answers/p5.next", json={"text": "Try it on video."}
        ).status_code
        == 200
    )
    assert client.put(f"/api/papers/{paper}/passes/1/done", json={"done": True}).json()["strip"][0] == "done"
    assert client.put(f"/api/papers/{paper}/passes/answers/p9.x", json={"text": "no"}).status_code == 400
    assert client.put(f"/api/papers/{paper}/passes/6/done", json={"done": True}).status_code == 400
    view = client.get(f"/api/papers/{paper}/passes").json()
    assert view["path"]["id"] == pid and view["passes"][0]["title"] == "Understand the claim"

    md = client.get(f"/api/papers/{paper}/notes.md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert (
        "Slow detectors." in md.text
        and "Try it on video." in md.text
        and "What experiment would I perform next?" in md.text
    )

    # deleting the path doesn't delete the learner's writing
    assert client.delete(f"/api/paths/{pid}").status_code == 204
    view = client.get(f"/api/papers/{paper}/passes").json()
    assert view["answers"]["p1.problem"] == "Slow detectors." and 1 in view["done"] and view["path"] is None
    # an empty answer removes it
    client.put(f"/api/papers/{paper}/passes/answers/p1.problem", json={"text": "  "})
    assert "p1.problem" not in client.get(f"/api/papers/{paper}/passes").json()["answers"]


def test_the_question_bank(client, ai, settings):
    p = build(client)
    pid = p["id"]
    paper = p["nodes"][0]["paper_id"]
    empty = client.get("/api/research-items").json()
    # the New question form offers every live path, even with nothing in the bank yet
    assert empty["paths"] == [] and pid in {x["id"] for x in empty["all_paths"]}
    r = client.post(
        "/api/research-items",
        json={
            "kind": "question",
            "text": "Does it hold on small objects?",
            "path_id": pid,
            "source_paper_id": paper,
            "source_key": "p3.assumptions",
            "source_quote": "Assumes objects are large.",
        },
    )
    assert r.status_code == 201, r.text
    q1 = r.json()["id"]
    q2 = client.post(
        "/api/research-items", json={"kind": "experiment", "text": "Binned vs continuous outputs"}
    ).json()["id"]
    assert client.post("/api/research-items", json={"kind": "question", "text": "   "}).status_code == 400
    assert (
        client.post(
            "/api/research-items", json={"kind": "question", "text": "x", "path_id": "nope"}
        ).status_code
        == 404
    )

    items = client.get("/api/research-items").json()
    by_id = {i["id"]: i for i in items["items"]}
    assert by_id[q1]["quote"] == "Assumes objects are large." and by_id[q1]["source"]["label"] == "Pass 3"
    assert [x["id"] for x in by_id[q1]["papers"]] == [paper] and by_id[q1]["path"]["id"] == pid
    assert items["counts"]["all"] == 2 and items["counts"]["open"] == 2

    client.patch(f"/api/research-items/{q2}", json={"status": "answered"})  # answered by reading: by hand
    assert [i["id"] for i in client.get("/api/research-items?stage=answered").json()["items"]] == [q2]
    assert (
        client.patch(f"/api/research-items/{q2}", json={"status": "exploring"}).status_code == 422
    )  # derived only
    assert [i["id"] for i in client.get("/api/research-items?kind=question").json()["items"]] == [q1]
    assert [i["id"] for i in client.get(f"/api/research-items?paper_id={paper}").json()["items"]] == [q1]
    assert client.patch(f"/api/research-items/{q2}", json={"status": "maybe"}).status_code == 422

    # a revealed open problem can be sent in (once); a hidden one can't
    _sql(
        settings,
        "INSERT INTO open_problems(id, path_id, statement, why_hard, sources_json, is_revealed, created_at) "
        "VALUES ('op-hidden', ?, 'Hidden problem', 'Hard', '[]', 0, '2026-12-18')",
        pid,
    )
    _sql(
        settings,
        "INSERT INTO open_problems(id, path_id, statement, why_hard, sources_json, is_revealed, created_at) "
        "VALUES ('op-shown', ?, 'Tiny objects are hard', 'Strides lose detail', ?, 1, '2026-12-18')",
        pid,
        f'[{{"paper_id": {paper}}}]',
    )
    assert client.post("/api/open-problems/op-hidden/to-bank").status_code == 409
    a = client.post("/api/open-problems/op-shown/to-bank").json()["id"]
    assert client.post("/api/open-problems/op-shown/to-bank").json()["id"] == a
    it = next(i for i in client.get("/api/research-items").json()["items"] if i["id"] == a)
    assert (
        it["source"]["label"] == "Open problem"
        and it["path"]["id"] == pid
        and [x["id"] for x in it["papers"]] == [paper]
    )

    # deleting the path keeps the items (path link cleared)
    client.delete(f"/api/paths/{pid}")
    left = {i["id"]: i for i in client.get("/api/research-items").json()["items"]}
    assert left[q1]["path"] is None and q1 in left
    assert client.delete(f"/api/research-items/{q1}").status_code == 200
    assert q1 not in {i["id"] for i in client.get("/api/research-items").json()["items"]}


def test_a_question_noted_while_reading_is_tied_to_the_paper_and_page(client, ai, settings):
    p = build(client)
    paper = p["nodes"][0]["paper_id"]
    r = client.post(
        "/api/research-items",
        json={"kind": "experiment", "text": "Try k=1..12", "path_id": p["id"], "source_paper_id": paper,
              "source_key": "rd:4", "source_quote": "a different W_k for every step k", "paper_ids": [paper]},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    mine = client.get(f"/api/research-items?paper_id={paper}").json()["items"]
    item = next(i for i in mine if i["id"] == r.json()["id"])
    assert item["source"]["label"] == "Reading, p. 4" and item["quote"] and item["path"]["id"] == p["id"]
