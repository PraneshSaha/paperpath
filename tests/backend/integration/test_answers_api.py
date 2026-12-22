"""M12-1 (docs/phases/M12.md §12.9): Find answers on the synthetic scholar world with the dev agents.

Fast R-CNN (A3) is the question's source. Its follow-ups in the dev world: the region-based papers that cite
it, Z1 (and Z1P, its abstract-less preprint), Z2 (no abstract), Z4 (an abstract that tries to break out of
the prompt's tags) and Z3, which cites only the arXiv version (A3P)."""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import time
import zlib

from tests.backend.integration.test_paths_api import ai, client  # noqa: F401

from paperpath.ingest.records import PaperRecord

QUESTION = "Does the fixed RoI pooling grid still help small objects at higher input resolution?"
QUOTE = "RoI pooling divides every region into a 7 by 7 grid and max-pools inside each cell."


def _rt(client):
    return client.app.app.state.runtime


def _paper(client, **kw) -> int:
    from paperpath.ingest import resolver

    with _rt(client).db.write_sync() as c:
        pid = resolver.upsert(c, PaperRecord(**kw))
        c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (pid,))
    return pid


def _fast_rcnn(client) -> int:
    return _paper(client, title="Fast R-CNN", year=2015, doi="10.5555/dev.a3", arxiv_id="1504.08083")


def _question(client, paper: int | None, text: str = QUESTION, kind: str = "question") -> str:
    body = {"kind": kind, "text": text, "source_quote": QUOTE}
    if paper:
        body["source_paper_id"] = paper
    r = client.post("/api/research-items", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _done(client, iid: str, timeout: float = 30, include_dismissed: bool = False) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        out = client.get(
            f"/api/research-items/{iid}/answers", params={"include_dismissed": include_dismissed}
        ).json()
        if out["search"] and out["search"]["status"] != "running":
            return out
        time.sleep(0.05)
    raise AssertionError(f"search still running: {out['search']}")


def _search(client, iid: str, **body) -> dict:
    r = client.post(f"/api/research-items/{iid}/answers/search", json=body)
    assert r.status_code == 202, r.text
    return _done(client, iid)


def _abstracts(client, iid: str) -> dict[str, str | None]:
    with _rt(client).db.read() as c:
        return {
            r[0]: json.loads(r[1]).get("abstract")
            for r in c.execute("SELECT id, record_json FROM answer_candidates WHERE item_id = ?", (iid,))
        }


def test_follow_ups_of_both_versions_ranked_with_verified_quotes(client, ai):
    seed = _fast_rcnn(client)
    iid = _question(client, seed)
    out = _search(client, iid)
    s, cands = out["search"], out["candidates"]
    assert s["status"] == "done" and s["ranked"] == "ai" and s["ok_at"], s
    assert s["seeds"] == [{"paper_id": seed, "title": "Fast R-CNN", "found": True}]
    titles = [c["title"] for c in cands]
    # follow-ups of the published work and of the arXiv version (Z3 cites only A3P)
    assert "Resolution-aware RoI pooling for small object detection" in titles
    assert any(c["origin"] == "follow_up" and c["cites"]["paper_id"] == seed for c in cands)
    # the seed itself (either version) never appears; the preprint/published pair is one candidate
    assert "Fast R-CNN" not in titles
    pair = [c for c in cands if c["title"].startswith("Region pooling at higher input resolution")]
    assert len(pair) == 1 and pair[0]["has_abstract"]
    # the AI's "may answer" carries a quote, and every quote shown is a span of its own abstract
    abstracts = _abstracts(client, iid)
    assert any(c["likely"] == "may_answer" for c in cands)
    for c in cands:
        if c["evidence"]:
            assert c["evidence"] in (abstracts[c["id"]] or ""), c
        if c["likely"] == "may_answer":
            assert c["evidence"], c
        if not c["has_abstract"]:  # title only: at most related, never a quote
            assert c["likely"] != "may_answer" and not c["evidence"], c
    assert any(not c["has_abstract"] for c in cands)  # abstract-less papers aren't all cut
    # ranked: likely ones first
    order = {"may_answer": 0, "related": 1, None: 2, "unlikely": 3}
    assert [order[c["likely"]] for c in cands] == sorted(order[c["likely"]] for c in cands)
    # the card shows it
    card = next(i for i in client.get("/api/research-items").json()["items"] if i["id"] == iid)
    shown = [c for c in cands if c["likely"] != "unlikely"]  # unlikely ones wait behind "Show N unlikely"
    assert card["answers"]["status"] == "done" and card["answers"]["count"] == len(shown)
    assert card["answers"]["likely"] == sum(c["likely"] == "may_answer" for c in cands)


def test_the_prompt_keeps_every_abstract_inside_its_tag(client, ai):
    iid = _question(client, _fast_rcnn(client))
    out = _search(client, iid)
    with _rt(client).db.read() as c:
        trace = c.execute(
            "SELECT t.* FROM agent_run_traces t JOIN agent_runs r ON r.id = t.run_id WHERE r.agent = 'answer_screen'"
        ).fetchone()
    text = zlib.decompress(next(x for x in trace if isinstance(x, bytes))).decode()
    n_papers = sum(1 for c in out["candidates"])
    # the injection abstract's own "</paper>" was neutralised: one closing tag per listed paper
    assert text.count("</paper>") == n_papers and "</paper_excerpt>" in text
    assert text.count("</paper_excerpt>") == 1
    z4 = next(c for c in out["candidates"] if c["title"].startswith("Faster region features"))
    assert "solves everything" not in (z4["evidence"] or "")


def test_no_provider_ranks_by_similarity_and_ai_failure_offers_retry(client, monkeypatch):
    iid = _question(client, _fast_rcnn(client))
    out = _search(client, iid)
    assert out["search"]["ranked"] == "similarity"
    sims = [c["similarity"] for c in out["candidates"]]
    assert out["candidates"] and all(c["likely"] is None and not c["screened"] for c in out["candidates"])
    assert sims == sorted(sims, reverse=True)
    # Retry ranking needs a model; with none it stays ranked by similarity
    assert client.post(f"/api/research-items/{iid}/answers/rank").status_code == 202
    assert _done(client, iid)["search"]["ranked"] == "similarity"


def test_ai_failure_keeps_the_list_and_retry_ranks_only(client, ai, monkeypatch):
    rt = _rt(client)
    real = rt.factory.run

    async def broken(agent_id, deps, **kw):
        if agent_id == "answer_screen":
            raise RuntimeError("the model returned nonsense")
        return await real(agent_id, deps, **kw)

    monkeypatch.setattr(rt.factory, "run", broken)
    iid = _question(client, _fast_rcnn(client))
    out = _search(client, iid)
    assert out["search"]["ranked"] == "ai_failed" and out["candidates"]
    before = {c["id"] for c in out["candidates"]}
    monkeypatch.setattr(rt.factory, "run", real)
    from paperpath.pathbuilder.devworld import SyntheticOpenAlex

    async def no_calls(*a, **kw):  # Retry ranking never asks OpenAlex again
        raise AssertionError("OpenAlex called on Retry ranking")

    monkeypatch.setattr(SyntheticOpenAlex, "get_json", no_calls)
    assert client.post(f"/api/research-items/{iid}/answers/rank").status_code == 202
    out = _done(client, iid)
    assert out["search"]["ranked"] == "ai" and {c["id"] for c in out["candidates"]} == before
    assert all(c["screened"] for c in out["candidates"])
    assert client.post(f"/api/research-items/{iid}/answers/rank").status_code == 409  # nothing left to rank


def test_dismiss_read_record_answer_and_search_again(client, ai):
    seed = _fast_rcnn(client)
    iid = _question(client, seed)
    out = _search(client, iid)
    cands = out["candidates"]
    z4 = next(c for c in cands if c["title"].startswith("Faster region features"))
    z2 = next(c for c in cands if c["title"].startswith("Notes on adaptive pooling"))
    assert client.patch(f"/api/answer-candidates/{z4['id']}", json={"dismissed": True}).status_code == 200
    out = client.get(f"/api/research-items/{iid}/answers").json()
    assert z4["id"] not in {c["id"] for c in out["candidates"]} and out["dismissed"] == 1
    shown = client.get(f"/api/research-items/{iid}/answers", params={"include_dismissed": True}).json()
    assert next(c for c in shown["candidates"] if c["id"] == z4["id"])["dismissed"]

    # Read now without a PDF source: in the library, no failing download queued, not linked to the question
    r = client.post(f"/api/answer-candidates/{z2['id']}/read")
    assert r.status_code == 200 and r.json()["job_id"] is None
    pid = r.json()["paper_id"]
    with _rt(client).db.read() as c:
        assert c.execute("SELECT is_in_library FROM papers WHERE id = ?", (pid,)).fetchone()[0] == 1
        assert not c.execute("SELECT 1 FROM jobs WHERE kind = 'paper_fetch'").fetchone()
    item = client.get(f"/api/research-items/{iid}").json()
    assert pid not in [p["id"] for p in item["papers"]] and item["stage"] == "open"
    read = next(
        c
        for c in client.get(f"/api/research-items/{iid}/answers").json()["candidates"]
        if c["id"] == z2["id"]
    )
    assert read["paper_id"] == pid and read["in_library"]

    # Record answer: a finding citing the paper, ticked → linked and answered
    f = client.post(
        "/api/findings",
        json={
            "item_ids": [iid],
            "verdict": "supported",
            "body": "Grid helps less at 1333 px.",
            "answers": True,
            "paper_id": pid,
        },
    )
    assert f.status_code == 201, f.text
    item = client.get(f"/api/research-items/{iid}").json()
    assert pid in [p["id"] for p in item["papers"]] and item["stage"] == "answered"

    # Search again: dismissed and read ones stay as they were, the read paper is never a seed
    again = _search(client, iid)
    assert again["search"]["seeds"] == [{"paper_id": seed, "title": "Fast R-CNN", "found": True}]
    assert again["dismissed"] == 1 and any(
        c["id"] == z2["id"] and c["paper_id"] == pid for c in again["candidates"]
    )
    # Undo the dismissal
    client.patch(f"/api/answer-candidates/{z4['id']}", json={"dismissed": False})
    assert client.get(f"/api/research-items/{iid}/answers").json()["dismissed"] == 0


def test_search_more_widely_adds_topic_results_and_keeps_rankings(client, ai):
    iid = _question(client, _fast_rcnn(client))
    first = _search(client, iid)
    assert not first["search"]["wider"]  # enough follow-ups: the topic search waits for the button
    kept = {c["id"]: (c["likely"], c["why"], c["evidence"]) for c in first["candidates"]}
    out = _search(client, iid, wider=True)
    assert out["search"]["wider"] and any(c["origin"] == "wider" for c in out["candidates"])
    now = {c["id"]: (c["likely"], c["why"], c["evidence"]) for c in out["candidates"]}
    assert all(now[k] == v for k, v in kept.items())  # earlier rankings kept
    assert len({c["title"] for c in out["candidates"]}) == len(out["candidates"])  # no duplicates


def test_no_seed_or_unknown_seed_searches_by_topic(client, ai):
    # typed question, no paper: the topic search runs by itself
    iid = _question(
        client, None, text="Does RoI pooling help small objects in region-based object detection?"
    )
    out = _search(client, iid)
    assert out["search"]["seeds"] == [] and out["search"]["wider"]
    assert out["candidates"] and all(c["origin"] == "wider" for c in out["candidates"])
    # a source paper OpenAlex doesn't know: said so, and searched by topic
    unknown = _paper(client, title="GridPool: shared-feature region pooling", year=2016)
    iid2 = _question(client, unknown)
    out2 = _search(client, iid2)
    assert out2["search"]["seeds"][0]["found"] is False and out2["search"]["wider"]
    # few follow-ups (DINO has two): the topic search joins them by itself
    dino = _paper(
        client, title="DINO: DETR with improved denoising anchor boxes", year=2023, doi="10.5555/dev.c3"
    )
    out3 = _search(client, _question(client, dino, text="Does denoising training speed up DETR convergence?"))
    origins = {c["origin"] for c in out3["candidates"]}
    assert out3["search"]["wider"] and origins == {"follow_up", "wider"}
    # terms that match nothing still get the follow-ups
    out4 = _search(client, _question(client, dino, text="Zyxw qwerty vbnm?"))
    assert {c["title"] for c in out4["candidates"] if c["origin"] == "follow_up"} >= {
        "Real-time detection transformers revisited"
    }


def test_experiment_ideas_and_one_search_per_question(client):
    from paperpath.services import answers

    idea = _question(client, None, text="Try a 4x4 grid", kind="experiment")
    assert client.post(f"/api/research-items/{idea}/answers/search", json={}).status_code == 400
    assert client.post("/api/research-items/ri-000000000000/answers/search", json={}).status_code == 404
    iid = _question(client, _fast_rcnn(client))
    rt = _rt(client)
    with rt.db.write_sync() as c:
        answers.begin(c, iid, "search")
        try:
            answers.begin(c, iid, "search")
            raise AssertionError("a second search was accepted")
        except answers.AnswerError as e:
            assert e.status == 409
    assert client.post(f"/api/research-items/{iid}/answers/search", json={}).status_code == 409
    # a restart leaves no running row, and a new search is accepted
    with rt.db.write_sync() as c:
        assert answers.sweep_interrupted(c) == 1
    s = client.get(f"/api/research-items/{iid}/answers").json()["search"]
    assert s["status"] == "failed" and s["error"]
    assert _search(client, iid)["search"]["status"] == "done"


def test_cancel_and_delete_mid_run_leave_nothing_running(client, monkeypatch):
    from paperpath.services import answers

    async def slow(self, q, have):
        await asyncio.sleep(30)

    monkeypatch.setattr(answers.Search, "gather", slow)
    iid = _question(client, _fast_rcnn(client))
    assert client.post(f"/api/research-items/{iid}/answers/search", json={}).status_code == 202
    time.sleep(0.2)
    assert client.get(f"/api/research-items/{iid}/answers").json()["search"]["status"] == "running"
    assert client.delete(f"/api/research-items/{iid}").status_code == 200
    with _rt(client).db.read() as c:
        assert not c.execute("SELECT 1 FROM answer_searches WHERE status = 'running'").fetchone()
    assert answers.tasks(_rt(client)) == {}


def test_outbound_requests_carry_key_terms_only(client, ai):
    from paperpath.pathbuilder.devworld import SyntheticOpenAlex

    sent: list[dict] = []
    real = SyntheticOpenAlex.get_json

    async def spy(self, url, params=None, **kw):
        sent.append({"url": url, **(params or {})})
        return await real(self, url, params, **kw)

    import pytest

    mp = pytest.MonkeyPatch()
    mp.setattr(SyntheticOpenAlex, "get_json", spy)
    try:
        iid = _question(client, None, text=QUESTION)
        _search(client, iid)
    finally:
        mp.undo()
    searches = [s["search"] for s in sent if s.get("search")]
    assert searches and all(len(q) <= 300 for q in searches)
    blob = json.dumps(sent).lower()
    assert "max-pools" not in blob and "7 by 7" not in blob  # the quote never leaves


def test_merging_papers_keeps_questions_findings_and_candidates(client):
    from paperpath.services import library

    src = _paper(client, title="GridPool placeholder", year=2016)
    dst = _paper(client, title="GridPool: shared-feature region pooling", year=2016, doi="10.5555/gp")
    iid = _question(client, src)
    other = _question(client, dst, text="Another question about pooling grids?")
    f = client.post(
        "/api/findings", json={"item_ids": [iid], "verdict": "mixed", "body": "x", "paper_id": src}
    )
    assert f.status_code == 201
    rt = _rt(client)
    with rt.db.write_sync() as c:
        c.execute(
            "INSERT INTO answer_candidates(id, item_id, work_key, record_json, origin, cites_paper_id, paper_id, created_at) "
            "VALUES ('ac-0000000000aa', ?, 'W1', '{}', 'follow_up', ?, ?, 'now')",
            (other, src, src),
        )
        library.merge_papers(c, src=src, dst=dst)
        assert (
            c.execute("SELECT source_paper_id FROM research_items WHERE id = ?", (iid,)).fetchone()[0] == dst
        )
        assert c.execute("SELECT paper_id FROM findings WHERE item_id = ?", (iid,)).fetchone()[0] == dst
        assert tuple(c.execute("SELECT cites_paper_id, paper_id FROM answer_candidates").fetchone()) == (
            dst,
            dst,
        )
        links = {tuple(r) for r in c.execute("SELECT item_id, paper_id FROM research_item_papers")}
    assert links == {(iid, dst), (other, dst)}
