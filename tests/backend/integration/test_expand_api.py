"""M18 Part B: expand a path from one paper toward a direction (docs/phases/M18.md §18.7). Built through the
worker on the synthetic world with the dev agents: the dev world's LINEAGE works cite Faster R-CNN (A4)."""

# ruff: noqa: F811

from __future__ import annotations

import json
import zlib
from typing import ClassVar

from tests.backend.conftest import expand_parent
from tests.backend.integration.test_library_reader import wait_idle
from tests.backend.integration.test_paths_api import ai, client, tool_calls  # noqa: F401

GRASP = {"G1", "G2", "G3", "G4", "G5", "G7"}  # "robotic grasping" within 2 hops of A4 (G6 is hop 3)


def key(title_or_oa: str) -> str:
    return title_or_oa.removeprefix("W9")


def a4(p: dict) -> dict:
    return next(n for n in p["nodes"] if n["title"].startswith("Faster R-CNN"))


def oa_keys(client, path_id: str) -> set[str]:
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        return {
            key(r[0])
            for r in c.execute(
                "SELECT p.openalex_id FROM path_nodes n JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ?",
                (path_id,),
            )
        }


def expand(client, parent: dict, direction: str, **extra) -> dict:
    r = client.post(
        f"/api/paths/{parent['id']}/expand",
        json={"paper_id": a4(parent)["paper_id"], "direction": direction, **extra},
    )
    return {"status": r.status_code, **r.json()}


def built(client, pid: str) -> dict:
    wait_idle(client, timeout=60)
    return client.get(f"/api/paths/{pid}").json()


def test_robotic_grasping_builds_from_the_lineage_only(client, ai):
    parent = expand_parent(client)
    r = expand(client, parent, "robotic grasping")
    assert r["status"] == 201 and r["checked"] is True, r
    child = built(client, r["id"])
    assert child["status"] == "draft", (child["error"], child["steps"])
    assert all(s["status"] == "ok" for s in child["steps"])
    assert oa_keys(client, child["id"]) == GRASP, "every hit within 2 hops; G7 only through O1"
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        origins = {
            key(oa): set(json.loads(meta or "{}"))
            for oa, meta in c.execute(
                "SELECT p.openalex_id, cp.order_json FROM candidate_pool cp JOIN papers p ON p.id = cp.paper_id "
                "WHERE cp.path_id = ?",
                (child["id"],),
            )
        }
        row = c.execute(
            "SELECT seed_paper_id, extension_kind, input_kind, input_json, parent_path_id FROM paths WHERE id = ?",
            (child["id"],),
        ).fetchone()
        runs = [
            zlib.decompress(t).decode() if t else ""
            for (t,) in c.execute(
                "SELECT t.trace_zlib FROM agent_runs r LEFT JOIN agent_run_traces t ON t.run_id = r.id "
                "WHERE r.agent = 'path_intent' ORDER BY r.created_at"
            )
        ]
    assert "G6" not in origins and "O1" not in origins, "hop 3 and the bridge never join the pool"
    assert "A4" in origins and origins["A4"] >= {"seed"}
    assert all("hit" in m for k, m in origins.items() if k != "A4")
    assert row[0] == a4(parent)["paper_id"] and row[1] == "expand" and row[2] == "expand"
    inp = json.loads(row[3])
    assert inp["direction"] == "robotic grasping" and "skip_ids" not in inp and row[4] == parent["id"]
    assert [t for t in tool_calls(runs[-1]) if t != "final_result"] == [], "the topic step searched nothing"
    assert child["expansion"]["parent_node_id"] == a4(parent)["id"]
    assert child["expansion"]["seed"]["paper_id"] == a4(parent)["paper_id"]
    assert child["built_from"] == "expanded from a paper" and "→" in child["title"]
    # the parent counts it on the seed's node
    p2 = client.get(f"/api/paths/{parent['id']}").json()
    assert [x["id"] for x in a4(p2)["expanded"]] == [child["id"]]


# ---- helpers on the scratch DB --------------------------------------------------------------------------
NOW = "2026-12-27T10:00:00+00:00"


def _conn(client):
    from paperpath.db.connect import open_connection

    return open_connection(client.app.app.state.settings.db_path)


def paper(conn, k: str) -> int:
    """The papers row of dev-world work `k` (made as a build would, if no build stored it yet)."""
    from paperpath.pathbuilder import devworld

    r = conn.execute("SELECT id FROM papers WHERE openalex_id = ?", (f"W9{k}",)).fetchone()
    if r:
        return int(r[0])
    title = (devworld.LINEAGE.get(k) or devworld.WORLD[k])[0]
    cur = conn.execute(
        "INSERT INTO papers(title, openalex_id, doi, created_at, updated_at) VALUES (?,?,?,?,?)",
        (title, f"W9{k}", devworld.doi_of(k), NOW, NOW),
    )
    return int(cur.lastrowid or 0)


def done_on_other_path(client, *ks: str) -> None:
    conn = _conn(client)
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO paths(id, title, status, input_kind, created_at, updated_at) "
            "VALUES ('path-other', 'Other', 'active', 'topic', ?, ?)",
            (NOW, NOW),
        )
        for i, k in enumerate(ks):
            conn.execute(
                "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
                "status) VALUES (?,?,?,'paper',0,?,1,0,'done')",
                (f"pn-other-{k}", "path-other", paper(conn, k), 100 + i),
            )
    conn.close()


def finished_in_library(client, *ks: str) -> None:
    conn = _conn(client)
    with conn:
        for k in ks:
            conn.execute(
                "INSERT INTO reading_progress(paper_id, finished_at) VALUES (?, ?) "
                "ON CONFLICT(paper_id) DO UPDATE SET finished_at = excluded.finished_at",
                (paper(conn, k), NOW),
            )
    conn.close()


def on_parent(client, parent_id: str, *ks: str) -> None:
    conn = _conn(client)
    with conn:
        for i, k in enumerate(ks):
            conn.execute(
                "INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, "
                "status) VALUES (?,?,?,'paper',0,?,0,0,'locked')",
                (f"pn-par-{k}", parent_id, paper(conn, k), 200 + i),
            )
    conn.close()


def expand_rows(client) -> list[tuple]:
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        return c.execute("SELECT id, status FROM paths WHERE input_kind = 'expand'").fetchall()


# ---- exclusions, bridges, why-not ----------------------------------------------------------------------
def test_read_and_parent_papers_are_skipped_but_still_bridge(client, ai):
    parent = expand_parent(client)
    done_on_other_path(client, "G2")  # read on another path (hop 1): skipped, but G5 is reached through it
    finished_in_library(client, "G3")  # finished in the library only
    on_parent(client, parent["id"], "G4")
    pre = client.post(
        f"/api/paths/{parent['id']}/expand/preview",
        json={"paper_id": a4(parent)["paper_id"], "direction": "robotic grasping"},
    ).json()
    assert pre["checked"] and pre["read"] == 2 and pre["on_parent"] == 1 and pre["new"] == 3, pre
    r = expand(client, parent, "robotic grasping")
    assert r["status"] == 201, r
    child = built(client, r["id"])
    assert oa_keys(client, child["id"]) == {"G1", "G5", "G7"}, "nodes == the preview's new"
    why = {w["title"]: w["reason"] for w in child["why_not"]}
    g4 = next(t for t in why if t.startswith("Grasp proposals transferred"))
    assert why[g4].startswith("Already on"), why[g4]
    known = {k["title"] for k in child["known"]}
    assert any(t.startswith("Real-time grasp") for t in known), "BuiltOn lists the read papers it holds"


def test_topic_id_matches_members_without_the_words(client, ai):
    parent = expand_parent(client)
    body = {"paper_id": a4(parent)["paper_id"], "direction": "learned manipulation"}
    url = f"/api/paths/{parent['id']}/expand/preview"
    assert client.post(url, json=body).json()["new"] == 0
    assert client.post(url, json={**body, "topic_id": "T9201"}).json()["new"] == len(GRASP)
    assert client.post(url, json={**body, "topic_id": "https://openalex.org/T9201"}).status_code == 422


def test_suggestions_are_counted_topics_of_the_citing_papers(client, ai):
    parent = expand_parent(client)
    url = f"/api/paths/{parent['id']}/expand/suggestions?paper_id={a4(parent)['paper_id']}"
    s = client.get(url).json()
    assert s["state"] == "ok" and 2 <= len(s["topics"]) <= 6
    counts = [t["count"] for t in s["topics"]]
    assert counts == sorted(counts, reverse=True) and all(n <= s["citing_total"] for n in counts)
    assert all(t["id"].startswith("T") and t["id"][1:].isdigit() for t in s["topics"]), "short ids"
    assert "T9201" in {t["id"] for t in s["topics"]}
    ctx = client.get(f"/api/paths/{parent['id']}/expand/context?paper_id={a4(parent)['paper_id']}").json()
    assert ctx["parent_total"] == len({n["paper_id"] for n in parent["nodes"]}) - 1
    assert ctx["depth"] == parent["depth"] and ctx["parent_title"] == parent["title"]
    r = expand(client, parent, "robotic grasping")
    assert r["title"].startswith(ctx["seed_short"] + " → "), "the drawer's title is the one the path gets"
    wait_idle(client, timeout=60)


def test_suggestions_on_s2_and_unreachable(client, ai):
    parent = expand_parent(client)
    url = f"/api/paths/{parent['id']}/expand/suggestions?paper_id={a4(parent)['paper_id']}"
    rt = client.app.app.state.runtime
    keep = rt.parts["scholar_override"]
    rt.parts["scholar_override"] = _raising_sources(keep)
    try:
        assert client.get(url).json()["state"] == "unreachable"
        conn = _conn(client)
        with conn:
            conn.execute("UPDATE paths SET source = 's2' WHERE id = ?", (parent["id"],))
        conn.close()
        assert client.get(url).json() == {"state": "s2", "citing_total": 0, "topics": []}, "no request at all"
    finally:
        rt.parts["scholar_override"] = keep


def _raising_sources(keep):
    """The scholar override with an OpenAlex that never answers."""
    import httpx

    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder.source import OpenAlexScholar

    class Down:
        stats: ClassVar[dict[str, int]] = {"requests": 0}

        async def get_json(self, *_a, **_kw):
            raise httpx.ConnectError("down")

        async def aclose(self):
            return None

    def make():
        _s, emb, arxiv = keep()
        return OpenAlexScholar(OpenAlex(Down()), emb), emb, arxiv  # type: ignore[arg-type]

    return make


# ---- the preflight ---------------------------------------------------------------------------------------
def test_preflight_refuses_before_any_path_row(client, ai):
    parent = expand_parent(client)
    n0 = len(client.get("/api/paths").json()["items"])
    r = expand(client, parent, "protein folding")
    assert r["status"] == 409 and r["reason"] == "none"
    r = expand(client, parent, "mammograms")  # M2 only
    assert r["status"] == 409 and r["reason"] == "one"
    on_parent(client, parent["id"], "M1", "M2", "M3")
    r = expand(client, parent, "lesion detection")
    assert r["status"] == 409 and r["reason"] == "all_skipped"
    assert len(client.get("/api/paths").json()["items"]) == n0 and expand_rows(client) == []


def test_unreachable_builds_unchecked_then_fails_with_a_reason(client, ai):
    parent = expand_parent(client)
    rt = client.app.app.state.runtime
    keep = rt.parts["scholar_override"]
    rt.parts["scholar_override"] = _raising_sources(keep)
    try:
        r = expand(client, parent, "robotic grasping")
        assert r["status"] == 201 and r["checked"] is False
        child = built(client, r["id"])
    finally:
        rt.parts["scholar_override"] = keep
    assert child["status"] == "failed" and child["error"], "a failed build with Retry, not an empty draft"


def test_a_slow_scholar_past_the_deadline_is_unchecked(client, ai, monkeypatch):
    import asyncio

    from paperpath.pathbuilder import devworld, lineage

    parent = expand_parent(client)
    real = devworld.SyntheticOpenAlex.get_json

    async def slow(self, url, params=None, **kw):
        await asyncio.sleep(0.3)
        return await real(self, url, params, **kw)

    monkeypatch.setattr(lineage, "DEADLINE_S", 0.1)
    monkeypatch.setattr(devworld.SyntheticOpenAlex, "get_json", slow)
    pre = client.post(
        f"/api/paths/{parent['id']}/expand/preview",
        json={"paper_id": a4(parent)["paper_id"], "direction": "robotic grasping"},
    ).json()
    assert pre["checked"] is False
    r = expand(client, parent, "robotic grasping")
    assert r["status"] == 201 and r["checked"] is False
    monkeypatch.setattr(devworld.SyntheticOpenAlex, "get_json", real)
    wait_idle(client, timeout=60)


# ---- gate, validation, duplicates, concurrency ----------------------------------------------------------
def test_gate_and_validation(client, ai):
    parent = expand_parent(client)
    pid = a4(parent)["paper_id"]
    url = f"/api/paths/{parent['id']}/expand"
    assert client.post(url, json={"paper_id": pid, "direction": "ro"}).status_code == 422
    assert client.post(url, json={"paper_id": 999999, "direction": "robotic grasping"}).status_code == 404
    first = expand(client, parent, "robotic grasping")
    assert first["status"] == 201
    again = expand(client, parent, "  Robotic   GRASPING ")
    assert again["status"] == 409, "the same direction, trimmed and case-folded"
    other = expand(client, parent, "lesion detection")
    assert other["status"] == 201, other
    wait_idle(client, timeout=60)
    draft = client.get(f"/api/paths/{first['id']}").json()
    assert draft["status"] == "draft"
    r = client.post(
        f"/api/paths/{draft['id']}/expand",
        json={"paper_id": draft["nodes"][0]["paper_id"], "direction": "x y z"},
    )
    assert r.status_code == 409, "a draft can't be expanded"
    p2 = client.get(f"/api/paths/{parent['id']}").json()
    grown = a4(p2)["expanded"]
    assert [x["id"] for x in grown] == [first["id"], other["id"]]
    assert all(x["total"] == len(client.get(f"/api/paths/{x['id']}").json()["nodes"]) for x in grown)
    assert {c["direction"] for c in p2["children"]} == {"robotic grasping", "lesion detection"}
    # a failed child stays listed (the client leaves it out of "→ n"), and its direction may be asked again
    conn = _conn(client)
    with conn:
        conn.execute("UPDATE paths SET status = 'failed' WHERE id = ?", (other["id"],))
    conn.close()
    p3 = client.get(f"/api/paths/{parent['id']}").json()
    assert {x["id"]: x["status"] for x in a4(p3)["expanded"]}[other["id"]] == "failed"
    again = expand(client, parent, "lesion detection")
    assert again["status"] == 201, again
    wait_idle(client, timeout=60)


def test_no_model_means_409(client):
    r = client.post("/api/paths/path-x/expand", json={"paper_id": 1, "direction": "robotic grasping"})
    assert r.status_code == 409 and "AI model" in r.json()["detail"]


def test_the_duplicate_check_runs_again_inside_the_write(client, ai, monkeypatch):
    from paperpath.api import expand as api

    parent = expand_parent(client)
    real = api._walk

    async def racing(rt, seed, body, skip, budget):  # another request made the same child meanwhile
        out = await real(rt, seed, body, skip, budget)
        conn = _conn(client)
        with conn:
            conn.execute(
                "INSERT INTO paths(id, title, status, input_kind, input_json, parent_path_id, extension_kind, "
                "seed_paper_id, created_at, updated_at) VALUES ('path-twin', 'Twin', 'queued', 'expand', ?, ?, "
                "'expand', ?, ?, ?)",
                (
                    json.dumps({"direction": "robotic grasping"}),
                    parent["id"],
                    a4(parent)["paper_id"],
                    NOW,
                    NOW,
                ),
            )
        conn.close()
        return out

    monkeypatch.setattr(api, "_walk", racing)
    r = expand(client, parent, "robotic grasping")
    assert r["status"] == 409
    assert [x[0] for x in expand_rows(client)] == ["path-twin"], "one path row"


def test_two_concurrent_posts_make_one_path(client, ai, monkeypatch):
    import asyncio
    import threading

    from paperpath.api import expand as api

    parent = expand_parent(client)
    real = api._walk

    async def slow(*a):
        await asyncio.sleep(0.3)  # both requests are past the first check before either writes
        return await real(*a)

    monkeypatch.setattr(api, "_walk", slow)
    out: list[int] = []
    threads = [
        threading.Thread(target=lambda: out.append(expand(client, parent, "robotic grasping")["status"]))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out) == [201, 409] and len(expand_rows(client)) == 1
    wait_idle(client, timeout=60)


# ---- storage, merge, delete, rebuild ---------------------------------------------------------------------
def test_merge_moves_the_seed_and_delete_clears_it(client, ai):
    """`seed_paper_id` is a real paper reference: a merge (an import placeholder into the known paper) follows
    it, and deleting the paper leaves "a removed paper"."""
    from paperpath.services import library

    parent = expand_parent(client)
    r = expand(client, parent, "robotic grasping")
    built(client, r["id"])
    conn = _conn(client)
    with conn:
        ph = conn.execute(
            "INSERT INTO papers(title, created_at, updated_at) VALUES ('placeholder', ?, ?)", (NOW, NOW)
        )
        conn.execute("UPDATE paths SET seed_paper_id = ? WHERE id = ?", (ph.lastrowid, r["id"]))
        library.merge_papers(conn, src=int(ph.lastrowid or 0), dst=a4(parent)["paper_id"])
        assert (
            conn.execute("SELECT seed_paper_id FROM paths WHERE id = ?", (r["id"],)).fetchone()[0]
            == a4(parent)["paper_id"]
        )
        gone = conn.execute(
            "INSERT INTO papers(title, created_at, updated_at) VALUES ('gone', ?, ?)", (NOW, NOW)
        )
        conn.execute("UPDATE paths SET seed_paper_id = ? WHERE id = ?", (gone.lastrowid, r["id"]))
        conn.execute("DELETE FROM papers WHERE id = ?", (gone.lastrowid,))
    conn.close()
    child = client.get(f"/api/paths/{r['id']}").json()
    assert child["expansion"]["seed"] is None and child["expansion"]["parent_node_id"] is None


def test_rebuild_skips_papers_read_or_added_to_the_parent_since(client, ai):
    parent = expand_parent(client)
    r = expand(client, parent, "robotic grasping")
    assert oa_keys(client, built(client, r["id"])["id"]) == GRASP
    done_on_other_path(client, "G1")
    on_parent(client, parent["id"], "G3")
    assert client.post(f"/api/paths/{r['id']}/retry?fresh=true").status_code == 200
    child = built(client, r["id"])
    assert child["status"] == "draft", (child["error"], child["steps"])
    assert oa_keys(client, r["id"]) == GRASP - {"G1", "G3"}
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        inp = json.loads(c.execute("SELECT input_json FROM paths WHERE id = ?", (r["id"],)).fetchone()[0])
        g1 = c.execute("SELECT id FROM papers WHERE openalex_id = 'W9G1'").fetchone()[0]
    assert g1 in inp["known_ids"], "refresh_known's expand branch"


def test_reload_keeps_expand_rules_and_add_back_clears_the_skip(client, ai):
    from paperpath.pathbuilder import draft
    from paperpath.pathbuilder.select import pickable

    parent = expand_parent(client)
    on_parent(client, parent["id"], "G4")
    r = expand(client, parent, "robotic grasping")
    child = built(client, r["id"])
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        d = draft.load(c, child["id"])
        g4 = draft.key(c.execute("SELECT id FROM papers WHERE openalex_id = 'W9G4'").fetchone()[0])
    assert d.pool.mode == "expand" and d.pool.is_skipped(g4) and not pickable(d.pool, d.pool.cands[g4])
    assert d.pool.seed_key and d.pool.is_skipped(d.pool.seed_key)
    picks = [k for k, cand in d.pool.cands.items() if pickable(d.pool, cand)]
    assert picks and all(k in d.pool.direction_hits for k in picks)
    add = client.post(f"/api/paths/{child['id']}/nodes", json={"paper_id": draft.pid_of(g4)})
    assert add.status_code == 201, add.text
    with rt.db.read() as c:
        d2 = draft.load(c, child["id"])
    assert not d2.pool.is_skipped(g4), "added back by hand: no longer skipped"


def test_count_equals_build_for_an_all_recent_and_a_large_lineage(client, ai, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from paperpath.pathbuilder import devworld

    recent = (datetime.now(UTC).date() - timedelta(days=60)).isoformat()
    for k, v in list(devworld.LINEAGE.items()):
        monkeypatch.setitem(devworld.LINEAGE, k, (v[0], 2026, v[2], 5, v[4], recent))
    for i in range(8):  # more matches than a Quick path holds
        monkeypatch.setitem(
            devworld.LINEAGE, f"G{10 + i}",
            (f"Grasp study number {i} on real arms", 2026, ["A4"], 3, f"Study {i}: {devworld.GRASP}.", recent),
        )  # fmt: skip
    parent = expand_parent(client)
    pre = client.post(
        f"/api/paths/{parent['id']}/expand/preview",
        json={"paper_id": a4(parent)["paper_id"], "direction": "robotic grasping"},
    ).json()
    r = expand(client, parent, "robotic grasping")
    child = built(client, r["id"])
    assert child["status"] == "draft", (child["error"], child["steps"])
    from paperpath.pathbuilder.topicspec import DEPTH_BUDGET

    total = DEPTH_BUDGET[parent["depth"]][1]
    assert pre["new"] >= total and len(child["nodes"]) == min(pre["new"], total)


def test_extend_and_expand_label_the_build(client, ai):
    parent = expand_parent(client)
    r = expand(client, parent, "robotic grasping")
    rt = client.app.app.state.runtime
    with rt.db.read() as c:
        labels = dict(c.execute("SELECT id, model_label FROM paths").fetchall())
    assert labels[parent["id"]] == labels[r["id"]] == "Fake · planner"
    e = client.post(f"/api/paths/{parent['id']}/extend", json={"kind": "frontier"})
    assert e.status_code == 201
    with rt.db.read() as c:
        assert (
            c.execute("SELECT model_label FROM paths WHERE id = ?", (e.json()["id"],)).fetchone()[0]
            == "Fake · planner"
        )
    wait_idle(client, timeout=60)


def test_the_build_asks_its_source_for_the_lineage_only(client, ai):
    parent = expand_parent(client)
    rt = client.app.app.state.runtime
    keep = rt.parts["scholar_override"]
    seen: list[str] = []

    class Recording:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            v = getattr(self._inner, name)
            if callable(v) and not name.startswith("_"):

                async def call(*a, **kw):
                    seen.append(name)
                    return await v(*a, **kw)

                return call
            return v

    def make():
        s, emb, arxiv = keep()
        return Recording(s), emb, arxiv

    r = expand(client, parent, "robotic grasping")
    built(client, r["id"])
    rt.parts["scholar_override"] = make
    try:
        seen.clear()
        assert client.post(f"/api/paths/{r['id']}/retry?fresh=true").status_code == 200
        child = built(client, r["id"])
    finally:
        rt.parts["scholar_override"] = keep
    assert child["status"] == "draft", (child["error"], child["steps"])
    assert set(seen) <= {"citing_where", "fetch", "match", "by_arxiv", "text_vectors"}, set(seen)
    assert "citing_where" in seen and not {"search", "recent", "surveys"} & set(seen)
