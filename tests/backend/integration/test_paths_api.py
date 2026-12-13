"""M3 paths API end to end: build through the worker on the synthetic world with the dev agents,
then draft edits, finalise, list, concepts (docs/phases/M3.md §4)."""

from __future__ import annotations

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


STEPS = [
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


def tool_calls(trace_json: str) -> list[str]:
    """Tool names called in an agent run's saved trace (pydantic-ai message JSON)."""
    import json

    found: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("part_kind") == "tool-call":
                found.append(x.get("tool_name"))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(json.loads(trace_json))
    return found


def test_no_model_means_a_plain_reason(client):
    r = client.post("/api/paths", json={"topic": "R-CNN"})
    assert r.status_code == 409 and "needs an AI model" in r.json()["detail"]
    assert client.get("/api/paths/availability").json()["ok"] is False


def test_topic_build_gives_a_reviewable_draft(client, ai):
    av = client.get("/api/paths/availability").json()
    assert av["ok"] and av["subscription"] is False
    p = build(client)
    assert [s["step"] for s in p["steps"]] == STEPS and all(s["status"] == "ok" for s in p["steps"])
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        runs = {
            agent: (status, zlib.decompress(t).decode() if t else "")
            for agent, status, t in c.execute(
                "SELECT r.agent, r.status, t.trace_zlib FROM agent_runs r "
                "LEFT JOIN agent_run_traces t ON t.run_id = r.id"
            )
        }
        in_db = {r[0] for r in c.execute("SELECT title FROM papers")}
    # the topic step searched the database before answering; the web step ran (the fake can "search")
    assert runs["path_intent"][0] == "ok" and "search_papers" in tool_calls(runs["path_intent"][1])
    assert runs["path_web_scout"][0] == "ok"
    # the made-up web find matched nothing, so it left no trace (that the real ones make it into the path is
    # test_papers_the_web_recommends_make_it_into_the_path)
    assert "A field guide to imaginary detectors" not in in_db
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
    # add by DOI (resolved through the source; an off-topic paper the build left out): it lands once
    before_ids = {n["paper_id"] for n in client.get(f"/api/paths/{pid}").json()["nodes"]}
    r = client.post(f"/api/paths/{pid}/nodes", json={"ident": "doi:10.5555/dev.x2"})
    assert r.status_code == 201, r.text
    doi_pid = r.json()["paper_id"]
    assert doi_pid not in before_ids
    nodes = client.get(f"/api/paths/{pid}").json()["nodes"]
    assert [n["paper_id"] for n in nodes].count(doi_pid) == 1
    assert client.post(f"/api/paths/{pid}/nodes", json={"ident": "10.5555/dev.x2"}).status_code == 409
    # the build never saw this paper, so the draft's saved citations don't cover it: its links come from the
    # shared table, now and after any later reload
    import sqlite3

    from paperpath.pathbuilder import draft

    w = sqlite3.connect(client.app.app.state.settings.db_path)
    w.execute(
        "INSERT OR IGNORE INTO citations(citing_id, cited_id) VALUES (?, ?)", (doi_pid, spine["paper_id"])
    )
    w.commit()
    w.close()
    with client.app.app.state.runtime.db.read() as c:
        d = draft.load(c, pid)
    assert d.pool.graph.has_edge(draft.key(doi_pid), draft.key(spine["paper_id"]))
    # a node of another path can't be removed or moved through this one
    from paperpath.db.connect import open_connection

    conn = open_connection(client.app.app.state.settings.db_path)
    with conn:
        conn.execute(
            "INSERT INTO paths(id, title, status, created_at, updated_at) VALUES ('P2', 'Other', 'active', 'x', 'x')"
        )
        conn.execute(
            "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
            "status) VALUES ('m1','P2',?,'paper',0,0,0,0,'available')",
            (nodes[0]["paper_id"],),
        )
    conn.close()
    snap = client.get(f"/api/paths/{pid}").json()["nodes"]
    assert client.delete(f"/api/paths/{pid}/nodes/m1").status_code == 404
    assert client.patch(f"/api/paths/{pid}/nodes/m1", json={"stage": 0}).status_code == 404
    assert client.get(f"/api/paths/{pid}").json()["nodes"] == snap
    with client.app.app.state.runtime.db.read() as c:
        assert c.execute("SELECT path_id FROM path_nodes WHERE id = 'm1'").fetchone()[0] == "P2"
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
    assert len(new) == 3 and all(n["stage"] == last for n in new)  # in the stage you asked for
    assert all(n["why"].startswith("Dev note") and n["impl"] for n in new)
    from paperpath.ingest.records import PaperRecord
    from paperpath.pathbuilder.surveys import is_survey

    assert not any(is_survey(PaperRecord(title=n["title"])) for n in new)  # surveys stay out, as in the build
    # the page can show how it went: the stage and the papers it added (before: a toast, then nothing)
    rg = p2["regen"]
    assert (
        rg["status"] == "succeeded"
        and rg["stage"] == last
        and sorted(rg["added"]) == sorted(n["title"] for n in new)
    )


def test_regenerating_a_stage_never_adds_a_survey(client, ai):
    """Seen in the browser scenario: regenerating the last stage of this path added "Object detection in
    20 years: A survey", which the build itself had left out."""
    from paperpath.ingest.records import PaperRecord
    from paperpath.pathbuilder.surveys import is_survey

    p = build(client, topic="R-CNN and how object detection got fast", depth="standard")
    last = len(p["stages"]) - 1
    r = client.post(f"/api/paths/{p['id']}/regenerate-stage", json={"stage": last})
    assert r.status_code == 202
    wait_idle(client, timeout=60)
    p2 = client.get(f"/api/paths/{p['id']}").json()
    added = p2["regen"]["added"]
    assert p2["regen"]["status"] == "succeeded" and added
    assert not any(is_survey(PaperRecord(title=t)) for t in added), added
    in_stage = {n["title"] for n in p2["nodes"] if n["stage"] == last}
    assert set(added) <= in_stage, (added, in_stage)  # each one can be read in the stage you asked for


def test_regeneration_skips_a_paper_that_cant_be_read_in_that_stage(client, ai, monkeypatch):
    """A candidate the reading order won't let into the stage (here: Move to stage refuses SSD) is passed
    over for the next one, rather than added and left in another stage."""
    from paperpath.pathbuilder import draft

    real = draft.check_move

    def refuse_ssd(d, k, stage):
        if d.pool.cands[k].rec.title.startswith("SSD"):
            return "SSD builds on something later."
        return real(d, k, stage)

    monkeypatch.setattr(draft, "check_move", refuse_ssd)
    p = build(client, topic="R-CNN and how object detection got fast", depth="standard")
    last = len(p["stages"]) - 1
    client.post(f"/api/paths/{p['id']}/regenerate-stage", json={"stage": last})
    wait_idle(client, timeout=60)
    p2 = client.get(f"/api/paths/{p['id']}").json()
    added = p2["regen"]["added"]
    assert added and not any(t.startswith("SSD") for t in added), added  # fewer rather than a misfit
    assert set(added) <= {n["title"] for n in p2["nodes"] if n["stage"] == last}


def test_a_stage_regeneration_shows_what_it_waits_for_and_how_it_ended(client, ai, monkeypatch):
    """Seen live: a regeneration queued behind a path build (one worker runs one job at a time) and the page
    gave no sign of it. The path says it is queued and behind what, a failure says why, and an outcome
    from long ago is no longer shown."""
    import json
    import sqlite3

    p = build(client, depth="overview")
    pid = p["id"]
    assert p["regen"] is None
    from paperpath.jobs import queue

    monkeypatch.setattr(queue, "next_queued", lambda c: None)  # the worker leaves these rows alone
    db = sqlite3.connect(client.app.app.state.settings.db_path)

    def job(jid, kind, status, payload, created, **kw):
        db.execute(
            "INSERT INTO jobs(id, kind, status, progress, payload_json, created_at, started_at, ended_at, error, stage) "
            "VALUES (?,?,?,0,?,?,?,?,?,?)",
            (
                jid,
                kind,
                status,
                json.dumps(payload),
                created,
                kw.get("started"),
                kw.get("ended"),
                kw.get("error"),
                kw.get("step"),
            ),
        )
        db.commit()

    job(
        "b1",
        "path_build",
        "running",
        {"path_id": "other"},
        "2026-01-01T00:00:00.000+00:00",
        started="2026-01-01T00:00:01.000+00:00",
    )
    job(
        "r1", "path_regenerate_stage", "queued", {"path_id": pid, "stage": 0}, "2099-01-01T00:00:00.000+00:00"
    )
    rg = client.get(f"/api/paths/{pid}").json()["regen"]
    assert rg["status"] == "queued" and rg["stage"] == 0 and rg["waiting_for"] == "a path build"
    from datetime import UTC, datetime, timedelta

    just_now = datetime.now(UTC).isoformat(timespec="milliseconds")
    db.execute(
        "UPDATE jobs SET status = 'failed', ended_at = ?, error = ? WHERE id = 'r1'",
        (just_now, "Only a draft can be edited."),
    )
    db.execute("UPDATE jobs SET status = 'succeeded' WHERE id = 'b1'")
    db.commit()
    rg = client.get(f"/api/paths/{pid}").json()["regen"]
    assert rg["status"] == "failed" and rg["error"] == "Only a draft can be edited."
    long_ago = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="milliseconds")
    db.execute("UPDATE jobs SET ended_at = ? WHERE id = 'r1'", (long_ago,))
    db.commit()
    assert client.get(f"/api/paths/{pid}").json()["regen"] is None
    db.close()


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
    hit = [t for t in traces if INJECTION in t]
    assert hit, "the injected abstract should have been sent (as data)"
    for t in hit:
        i = t.index(INJECTION)
        start = t.rfind("<paper_excerpt", 0, i)
        assert start != -1 and t.find("</paper_excerpt>", start) > i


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
    assert steps == STEPS
    assert seen[-1]["type"] == "path.status" and seen[-1]["status"] == "draft"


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
    assert target is not None, "the synthetic world always has a side paper that can move"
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


CASCADE = "Cascade R-CNN: Delving into high quality object detection"  # primary, but opens like a survey
LIST_SURVEY = "Object detection in 20 years: A survey"


def _judge(monkeypatch, kind):
    """The dev model's survey check answers `kind` for every paper (or fails, for kind=None)."""
    import re as _re

    from paperpath.llm import dev_fakes

    shown: list[str] = []

    def judge(text):
        if kind is None:
            raise RuntimeError("the survey check went away")
        blocks = _re.findall(r"<survey n=(\d+)>\s*(.*?) \(", text, _re.S)
        shown.extend(t for _, t in blocks)
        return {"checks": [{"paper": int(n), "kind": kind, "reason": "test"} for n, _ in blocks]}

    monkeypatch.setitem(dev_fakes.HANDLERS, "SurveyChecks", judge)
    return shown


def _step(p, step):
    return next(s for s in p["steps"] if s["step"] == step)


@pytest.mark.parametrize("kind", ["primary", "list"])
def test_the_survey_check_not_the_wording_decides_what_is_a_survey(client, ai, monkeypatch, kind):
    """Survey-like wording only sends a paper to the check, and the verdict decides whether it competes. A
    survey the source or the title plainly names stays off the path whatever the check says."""
    shown = _judge(monkeypatch, kind)
    p = build(client, depth="standard")
    titles = {n["title"] for n in p["nodes"]}
    assert CASCADE in shown and LIST_SURVEY in shown and "Fast R-CNN" not in shown
    assert (CASCADE in titles) == (kind == "primary")  # a strong paper: it's picked unless judged a survey
    assert LIST_SURVEY not in titles


def test_without_the_survey_check_wording_alone_never_drops_a_paper(client, ai, monkeypatch):
    _judge(monkeypatch, None)
    p = build(client, depth="standard")
    titles = {n["title"] for n in p["nodes"]}
    assert p["status"] == "draft" and CASCADE in titles  # flagged by wording only: kept as a primary paper
    assert "Deep learning for generic object detection: A survey" not in titles  # no verdict, no overview
    assert "survey check failed" in _step(p, "select")["detail"]


def test_papers_the_web_recommends_make_it_into_the_path(client, ai):
    p = build(client, depth="standard")
    titles = {n["title"] for n in p["nodes"]}
    web_finds = {
        "Focal loss for dense object detection",
        "Cascade R-CNN: Delving into high quality object detection",
    }
    assert web_finds <= titles


def test_recency_and_from_year_are_kept_with_the_path_and_shape_the_build(client, ai, monkeypatch):
    """Recent + From 2019 without earlier foundations: every paper is from 2019 on, the topic step's prompt
    carried the focus, and the build log says what was asked."""
    from paperpath.llm import dev_fakes

    prompts: list[str] = []
    real = dev_fakes.HANDLERS["TopicSpecOut"]
    monkeypatch.setitem(dev_fakes.HANDLERS, "TopicSpecOut", lambda text: prompts.append(text) or real(text))
    p = build(client, depth="standard", recency="recent", from_year=2019, keep_foundations=False)
    assert p["options"]["recency"] == "recent" and p["options"]["from_year"] == 2019
    years = [n["year"] for n in p["nodes"] if n["year"]]
    assert years and min(years) >= 2019
    assert "from 2019 on only" in _step(p, "select")["detail"]
    assert prompts and all("<focus>" in t and "2019" in t for t in prompts)

    plain = build(client, depth="standard")  # the default leans neither way, so older papers come back
    assert (
        min(n["year"] for n in plain["nodes"] if n["year"]) < 2019
        and "focus:" not in _step(plain, "select")["detail"]
    )


@pytest.mark.parametrize("bad", [{"from_year": 1700}, {"from_year": "soon"}, {"recency": "newest"}])
def test_a_bad_recency_choice_is_refused(client, ai, bad):
    r = client.post("/api/paths", json={"topic": "R-CNN", **bad})
    assert r.status_code == 422


def test_a_method_gets_a_story_and_a_field_gets_a_map_with_families_to_go_deeper(client, ai, monkeypatch):
    """Auto: "R-CNN" names one method, so the path is its story, cut before / the method / after, and the
    stage writer is told so. A longer topic names a field: a map whose stages are families of approaches,
    each offered for a deeper path. A learner's choice overrides the topic step."""
    from paperpath.llm import dev_fakes

    plans: list[str] = []
    real = dev_fakes.HANDLERS["PathPlan"]
    monkeypatch.setitem(dev_fakes.HANDLERS, "PathPlan", lambda text: plans.append(text) or real(text))

    story = build(client, topic="R-CNN", depth="standard")
    assert "shape: story of “Faster R-CNN" in _step(story, "intent")["detail"]
    by_stage: dict[int, list[str]] = {}
    for n in story["nodes"]:
        if n["spine"]:
            by_stage.setdefault(n["stage"], []).append(n["title"])
    method_stage = [s for s, ts in by_stage.items() if any(t.startswith("Faster R-CNN") for t in ts)]
    assert method_stage and by_stage[method_stage[0]] == [
        t for t in by_stage[method_stage[0]] if t.startswith("Faster")
    ]
    assert 0 < method_stage[0] < max(by_stage)  # something before it and something after it
    assert "<shape>the story of one method" in plans[-1] and "<method>Faster R-CNN</method>" in plans[-1]
    assert not any(s.get("approach") for s in story["stages"])

    field = build(client, topic="R-CNN and how object detection got fast", depth="standard")
    assert "shape: map of the field" in _step(field, "intent")["detail"]
    approaches = [s["approach"] for s in field["stages"] if s.get("approach")]
    assert approaches and set(approaches) <= {
        "two-stage detectors",
        "feature pyramids",
        "instance segmentation",
    }
    assert "<shape>a map of a field" in plans[-1]
    # the draft keeps what ordering needs: reloaded (as every edit does), the stages are the build's
    from paperpath.pathbuilder import draft

    with client.app.app.state.runtime.db.read() as c:
        d = draft.load(c, field["id"])
        o = draft.reorder(d, d.selected)
    assert d.pool.family and d.spec.shape == "map"
    assert len(o.stages) == len(field["stages"]) and o.stage_approach == [
        s["approach"] for s in field["stages"]
    ]
    built = {n["paper_id"]: n["stage"] for n in field["nodes"]}
    assert {pid: d.stage_of[draft.key(pid)] for pid in built} == built
    # another build stores a citation this build never had (the citations table is shared): a side paper
    # in an early stage now "cites" the last spine paper. The draft still orders with the build's own links
    # (seen live: a reload found a chain the build didn't and gave 5 stages for the build's 4)
    import networkx as nx

    last = o.spine[-1]
    side = next(
        k
        for k in o.order
        if k not in o.spine and d.stage_of[k] < d.stage_of[last] and k not in nx.ancestors(o.dag, last)
    )
    rt = client.app.app.state.runtime
    import sqlite3

    w = sqlite3.connect(rt.db.path)
    w.execute(
        "INSERT OR IGNORE INTO citations(citing_id, cited_id) VALUES (?, ?)",
        (d.pool.cands[side].db_id, d.pool.cands[last].db_id),
    )
    w.commit()
    w.close()
    with rt.db.read() as c:
        d2 = draft.load(c, field["id"])
        draft.reorder(d2, d2.selected)
    assert {pid: d2.stage_of[draft.key(pid)] for pid in built} == built
    # going deeper into a family builds a path about that family, with the same recency choice
    i = next(i for i, s in enumerate(field["stages"]) if s.get("approach"))
    r = client.post(f"/api/paths/{field['id']}/extend", json={"kind": "deeper", "ref": str(i)})
    assert r.status_code == 201 and r.json()["topic"].startswith(field["stages"][i]["approach"])
    wait_idle(client, timeout=60)

    forced = build(client, topic="R-CNN", depth="standard", shape="map")
    assert forced["options"]["shape"] == "map" and "shape: map" in _step(forced, "intent")["detail"]
    assert "you chose it" in _step(forced, "intent")["detail"]


def test_an_unknown_shape_is_refused(client, ai):
    assert client.post("/api/paths", json={"topic": "R-CNN", "shape": "tree"}).status_code == 422


def test_each_path_step_runs_on_the_model_routed_to_it(client, ai):
    """Concepts routed to a second provider: the concept calls run there; topic and stage notes stay on the
    Path builder's provider. The roles page's API says what an unset step falls back to."""

    def add(model):
        r = client.post(
            "/api/providers", json={"kind": "api", "provider": "test", "model": model, "name": model}
        )
        return r.json()["id"]

    fast, builder = add("fast"), add("builder")  # the default stays the first provider (ai)
    routing = client.put("/api/routing", json={"path_builder": builder, "path_concepts": fast}).json()
    assert (
        routing["parents"]["path_concepts"] == "path_builder" and routing["routing"]["path_concepts"] == fast
    )
    p = build(client, depth="standard")
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        by_agent = dict(
            c.execute(
                "SELECT agent, group_concat(DISTINCT provider_id) FROM agent_runs "
                "WHERE agent IN ('path_intent','path_concepts','path_pedagogy') GROUP BY agent"
            ).fetchall()
        )
    assert p["status"] == "draft"
    assert by_agent["path_concepts"] == fast
    assert by_agent["path_intent"] == by_agent["path_pedagogy"] == builder  # unset: the Path builder's
