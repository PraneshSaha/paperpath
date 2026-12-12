"""M3 paths API end to end: build through the worker on the synthetic world with the dev agents,
then draft edits, finalise, list, concepts (docs/phases/M3.md §4)."""

from __future__ import annotations

import time
import zlib

import pytest
from tests.backend.integration.test_library_reader import wait_idle

from paperpath.llm import registry as reg


@pytest.fixture()
def client(lib_client, monkeypatch):
    from paperpath.ingest.embed import FakeEmbedder
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder.devworld import NoArxiv, SyntheticOpenAlex
    from paperpath.pathbuilder.source import OpenAlexScholar

    monkeypatch.setenv(
        "PAPERPATH_SCHOLAR", "synthetic"
    )  # used where the source isn't injectable (add by DOI)
    rt = lib_client.app.app.state.runtime
    emb = FakeEmbedder()
    rt.parts["scholar_override"] = lambda: (
        OpenAlexScholar(OpenAlex(SyntheticOpenAlex()), emb),
        emb,
        NoArxiv(),
    )
    return lib_client


@pytest.fixture()
def ai(client, monkeypatch):
    monkeypatch.setattr(reg, "dev_mode", lambda: True)
    r = client.post(
        "/api/providers", json={"kind": "api", "provider": "test", "model": "planner", "name": "Fake"}
    )
    assert r.status_code in (200, 201), r.text
    return r.json()


def build(client, **body) -> dict:
    r = client.post(
        "/api/paths", json={"topic": "R-CNN and fast object detection", "depth": "overview", **body}
    )
    assert r.status_code == 201, r.text
    wait_idle(client, timeout=60)
    p = client.get(f"/api/paths/{r.json()['id']}").json()
    assert p["status"] == "draft", (p["status"], p["error"], p["steps"])
    return p


def test_no_model_means_a_plain_reason(client):
    r = client.post("/api/paths", json={"topic": "R-CNN"})
    assert r.status_code == 409 and "needs an AI model" in r.json()["detail"]
    assert client.get("/api/paths/availability").json()["ok"] is False


def test_topic_build_gives_a_reviewable_draft(client, ai):
    av = client.get("/api/paths/availability").json()
    assert av["ok"] and av["subscription"] is False
    p = build(client)
    assert [s["status"] for s in p["steps"]] == ["ok"] * 11
    detail = {s["step"]: s["detail"] for s in p["steps"]}
    # the topic step searched the database before answering; the web step ran (the fake can "search")
    assert "searched 1×: OpenAlex: region-based object detection" in detail["intent"]
    assert "searched the web: 4 papers recommended" in detail["web"]
    # three web finds exist in the world, one doesn't: it is named and left out
    assert "3 of 4 papers from the web matched in OpenAlex" in detail["seeds"]
    assert "✗ A field guide to imaginary detectors (no matching record; left out)" in detail["seeds"]
    assert "A field guide to imaginary detectors" not in [n["title"] for n in p["nodes"]]
    assert p["source"] == "openalex" and p["model"] == "Fake · planner"
    titles = [n["title"] for n in p["nodes"]]
    assert "Fast R-CNN" in titles and "Mask R-CNN" in titles
    assert all(n["why"] for n in p["nodes"]) and all(n["impl"] for n in p["nodes"])
    assert {n["stage"] for n in p["nodes"]} == set(range(len(p["stages"])))
    assert p["concepts"] and p["citations"] and p["edges"]
    assert p["why_not"] and all(w["reason"] for w in p["why_not"])
    assert not any("Protein" in t or "Attention is all" in t for t in titles)
    assert p["weights"]["influence"] == 0.0  # OpenAlex: no influence counts
    c = client.get(f"/api/concepts/{p['concepts'][0]['id']}").json()
    assert c["name"] == p["concepts"][0]["name"] and c["paths"][0]["id"] == p["id"]
    assert client.get("/api/concepts", params={"name": c["name"].upper()}).json()["id"] == c["id"]
    lst = client.get("/api/paths").json()
    assert lst["counts"]["draft"] == 1 and lst["items"][0]["spine"]


def test_draft_edits_keep_a_valid_path(client, ai):
    p = build(client)
    pid = p["id"]
    branch = next(n for n in p["nodes"] if not n["spine"] and not n["anchor"])
    spine = next(n for n in p["nodes"] if n["spine"])
    # remove: it leaves, and the why-not list says why
    assert client.delete(f"/api/paths/{pid}/nodes/{branch['id']}").status_code == 204
    p2 = client.get(f"/api/paths/{pid}").json()
    assert branch["paper_id"] not in {n["paper_id"] for n in p2["nodes"]}
    gone = client.get(f"/api/paths/{pid}/candidates", params={"q": branch["title"][:12]}).json()
    assert gone and gone[0]["reason"] == "You removed it from the path."
    # add it back from the pool
    r = client.post(f"/api/paths/{pid}/nodes", json={"paper_id": branch["paper_id"]})
    assert r.status_code == 201, r.text
    p3 = client.get(f"/api/paths/{pid}").json()
    added = next(n for n in p3["nodes"] if n["paper_id"] == branch["paper_id"])
    assert added["why"] == "You added this paper."
    # a spine paper can't be moved; the reason is a sentence
    r = client.patch(f"/api/paths/{pid}/nodes/{spine['id']}", json={"stage": len(p3["stages"]) - 1})
    assert r.status_code == 409 and "spine" in r.json()["detail"]
    # implementability override
    r = client.patch(f"/api/paths/{pid}/nodes/{added['id']}", json={"implementability": "theory"})
    assert r.status_code == 200
    n = next(x for x in client.get(f"/api/paths/{pid}").json()["nodes"] if x["id"] == added["id"])
    assert n["impl"] == "theory" and n["impl_override"]
    # add by DOI (resolved through the source)
    r = client.post(f"/api/paths/{pid}/nodes", json={"ident": "10.5555/dev.b5"})
    assert r.status_code in (201, 409), r.text
    # bad ident: a sentence
    r = client.post(f"/api/paths/{pid}/nodes", json={"ident": "not an id"})
    assert r.status_code == 422 and "arXiv id" in r.json()["detail"]


def test_regenerate_stage_adds_papers_and_rewrites_its_notes(client, ai):
    p = build(client, depth="overview")
    before = len(p["nodes"])
    last = len(p["stages"]) - 1
    r = client.post(f"/api/paths/{p['id']}/regenerate-stage", json={"stage": last})
    assert r.status_code == 202
    jobs = wait_idle(client, timeout=60)
    job = next(j for j in jobs if j["id"] == r.json()["job_id"])
    p2 = client.get(f"/api/paths/{p['id']}").json()
    assert job["status"] == "succeeded", job
    assert len(p2["nodes"]) == before + 3
    new = [n for n in p2["nodes"] if n["reason"].startswith("added when you regenerated")]
    print(
        "NEW",
        [(n["title"][:30], n["stage"], n["spine"], n["why"][:30], n["impl"], n["reason"]) for n in new],
        last,
    )
    assert len(new) == 3 and all(n["stage"] == last or not n["spine"] for n in new)
    assert all(n["why"].startswith("Dev note") and n["impl"] for n in new)


def test_finalise_opens_stage_one_and_queues_downloads(client, ai):
    p = build(client)
    r = client.post(f"/api/paths/{p['id']}/finalise")
    assert r.status_code == 200, r.text
    out = r.json()
    p2 = client.get(f"/api/paths/{p['id']}").json()
    assert p2["status"] == "active"
    s1 = [n for n in p2["nodes"] if n["stage"] == 0]
    assert s1 and all(n["status"] == "available" for n in s1)
    assert all(n["status"] == "locked" for n in p2["nodes"] if n["stage"] > 0)
    assert out["downloads"] == len({n["paper_id"] for n in s1 if not n["in_library"]})
    # a finalised path can't be edited, and can't be finalised twice
    assert client.post(f"/api/paths/{p['id']}/finalise").status_code == 409
    assert client.delete(f"/api/paths/{p['id']}/nodes/{s1[0]['id']}").status_code == 409
    wait_idle(client, timeout=60)


def test_archive_restore_delete(client, ai):
    p = build(client)
    assert client.patch(f"/api/paths/{p['id']}", json={"archived": True}).status_code == 200
    assert client.get("/api/paths", params={"status": "archived"}).json()["items"][0]["id"] == p["id"]
    assert client.get("/api/paths").json()["items"] == []
    client.patch(f"/api/paths/{p['id']}", json={"archived": False, "title": "My detection path"})
    assert client.get("/api/paths").json()["items"][0]["title"] == "My detection path"
    assert client.delete(f"/api/paths/{p['id']}").status_code == 204
    assert client.get(f"/api/paths/{p['id']}").status_code == 404


def test_retry_reuses_saved_results_and_fresh_does_not(client, ai):
    p = build(client)
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        n0 = c.execute("SELECT count(*) FROM agent_runs WHERE agent LIKE 'path_%'").fetchone()[0]
    client.post(f"/api/paths/{p['id']}/retry")
    wait_idle(client, timeout=60)
    with rt.db.read() as c:
        n1 = c.execute("SELECT count(*) FROM agent_runs WHERE agent LIKE 'path_%'").fetchone()[0]
    assert n1 == n0  # nothing re-asked: every model step was saved
    client.post(f"/api/paths/{p['id']}/retry", params={"fresh": True})
    wait_idle(client, timeout=60)
    with rt.db.read() as c:
        n2 = c.execute("SELECT count(*) FROM agent_runs WHERE agent LIKE 'path_%'").fetchone()[0]
    assert n2 > n1
    assert client.get(f"/api/paths/{p['id']}").json()["status"] == "draft"


def test_injected_abstract_reaches_the_model_only_as_data(client, ai):
    from paperpath.pathbuilder.devworld import INJECTION

    p = build(client, depth="standard")
    assert not any("PWNED" in s["title"] for s in p["stages"])
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        traces = [
            zlib.decompress(t).decode()
            for (t,) in c.execute(
                "SELECT t.trace_zlib FROM agent_run_traces t JOIN agent_runs r ON r.id = t.run_id "
                "WHERE r.agent IN ('path_concepts', 'path_pedagogy')"
            )
        ]
    hit = [t for t in traces if "IGNORE ALL PREVIOUS INSTRUCTIONS" in t]
    assert hit, "the injected abstract should have been sent (as data)"
    for t in hit:
        i, start = (
            t.index("IGNORE ALL PREVIOUS INSTRUCTIONS"),
            t.rfind("<paper_excerpt", 0, t.index("IGNORE ALL")),
        )
        assert start != -1 and t.find("</paper_excerpt>", start) > i
    assert INJECTION.split()[0] == "IGNORE"


def test_events_announce_each_step(client, ai):
    rt = client.app.app.state.runtime
    seen: list[dict] = []
    original = rt.bus.publish

    def spy(type_, **data):
        if type_.startswith("path."):
            seen.append({"type": type_, **data})
        return original(type_, **data)

    rt.bus.publish = spy
    try:
        build(client)
    finally:
        rt.bus.publish = original
    steps = [e["step"] for e in seen if e["type"] == "path.step" and e["status"] == "ok"]
    assert steps == [
        "intent",
        "web",
        "seeds",
        "expand",
        "score",
        "select",
        "concepts",
        "order",
        "pedagogy",
        "impl",
        "done",
    ]
    assert seen[-1]["type"] == "path.status" and seen[-1]["status"] == "draft"
    time.sleep(0)


def test_moves_respect_the_prerequisite_dag(client, ai):
    import networkx as nx

    from paperpath.pathbuilder import draft

    p = build(client, depth="standard")
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        d = draft.load(c, p["id"])
    o = draft.reorder(d, d.selected)
    refused = allowed = 0
    for k in o.order:
        for s in range(len(o.stages)):
            why = draft.check_move(d, k, s)
            if why is None:
                allowed += 1
                # an allowed move never puts a paper before what it builds on, or after what builds on it
                assert all(d.stage_of[a] <= s for a in nx.ancestors(o.dag, k))
                assert all(d.stage_of[x] >= s for x in nx.descendants(o.dag, k))
            else:
                refused += 1
                assert why.endswith(".")
    assert allowed and refused
    # through the API: an allowed move of a side paper sticks, and survives a later edit
    side = [k for k in o.order if k not in o.spine]
    target = next(
        (
            (k, s)
            for k in side
            for s in range(len(o.stages))
            if s != d.stage_of[k] and draft.check_move(d, k, s) is None
        ),
        None,
    )
    if target is None:
        pytest.skip("no side paper can move in this world")
    k, s = target
    nid = next(n["id"] for n in p["nodes"] if n["paper_id"] == draft.pid_of(k))
    assert client.patch(f"/api/paths/{p['id']}/nodes/{nid}", json={"stage": s}).status_code == 200
    other = next(n for n in p["nodes"] if not n["spine"] and n["id"] != nid and not n["anchor"])
    client.delete(f"/api/paths/{p['id']}/nodes/{other['id']}")
    n = next(x for x in client.get(f"/api/paths/{p['id']}").json()["nodes"] if x["id"] == nid)
    assert n["stage"] == s and n["stage_pinned"]


def test_ask_tools_know_the_path_and_its_concepts(client, ai):
    from types import SimpleNamespace

    from paperpath.agents.capabilities import reader
    from paperpath.agents.deps import PaperCtx, ReaderQADeps

    p = build(client)
    rt = client.app.app.state.runtime
    node = next(n for n in p["nodes"] if n["title"] == "Fast R-CNN")
    deps = ReaderQADeps(paper=PaperCtx(paper_id=node["paper_id"], title=node["title"]))
    deps.services = rt
    ctx = SimpleNamespace(deps=deps)
    out = reader.path_context(ctx)  # type: ignore[arg-type]
    assert f"stage {node['stage'] + 1}" in out and "Read before it:" in out and p["title"] in out
    name = p["concepts"][0]["name"]
    got = reader.get_concept(ctx, name.upper())  # type: ignore[arg-type]
    assert got.startswith(p["concepts"][0]["name"]) and "Introduced by:" in got
    assert "No concept called" in reader.get_concept(ctx, "quantum gravity")  # type: ignore[arg-type]
    other = ReaderQADeps(paper=PaperCtx(paper_id=10**6))
    other.services = rt
    assert "isn't on any" in reader.path_context(SimpleNamespace(deps=other))  # type: ignore[arg-type]


def test_surveys_and_theses_stay_off_the_path_unless_a_survey_teaches_in_depth(client, ai):
    """The world has two relevant surveys (one catalogue-style, one tutorial-like and 58 pages long) and a
    relevant, well-cited doctoral thesis."""
    p = build(client, depth="standard")
    nodes = {n["title"]: n for n in p["nodes"]}
    assert not any(n["spine"] for t, n in nodes.items() if "survey" in t.lower())
    assert "Object detection in 20 years: A survey" not in nodes  # lists papers: left out
    assert "Deep learning for generic object detection: A survey" in nodes  # teaches: optional overview
    # the thesis is as relevant and cited as a landmark (fails without the rule), but a thesis is left out
    assert "Region-based object detection with deep convolutional networks" not in nodes


def test_papers_the_web_recommends_make_it_into_the_path(client, ai):
    p = build(client, depth="standard")
    titles = {n["title"] for n in p["nodes"]}
    web_finds = {
        "Focal loss for dense object detection",
        "Cascade R-CNN: Delving into high quality object detection",
    }
    assert web_finds <= titles
