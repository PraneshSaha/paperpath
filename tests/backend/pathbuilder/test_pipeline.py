"""End-to-end path builder over a synthetic citation world (no network)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.builder import build, persist
from paperpath.pathbuilder.checks import run_checks
from paperpath.pathbuilder.source import S2Scholar
from paperpath.pathbuilder.topicspec import TopicSpec

TODAY = date(2026, 11, 24)
rng = np.random.default_rng(0)
TOPIC = rng.normal(size=16)
OFF = rng.normal(size=16)


def vec(base, noise=0.25):
    return list(base + noise * rng.normal(size=16))


# id: (title, year, refs, citations, base vector)
WORLD = {
    "F": ("Gradient-based learning applied to document recognition", 1998, [], 40000, TOPIC),
    "I": ("ImageNet classification with deep convolutional networks", 2012, ["F"], 100000, TOPIC),
    "A": ("Rich feature hierarchies for accurate object detection", 2014, ["I", "F"], 30000, TOPIC),
    "S": ("Spatial pyramid pooling in deep convolutional networks", 2014, ["I", "A"], 9000, TOPIC),
    "B": ("Fast R-CNN", 2015, ["A", "S", "I"], 25000, TOPIC),
    "C": ("Faster R-CNN: Towards real-time object detection", 2015, ["B", "A", "S"], 50000, TOPIC),
    "Y": ("You only look once: unified real-time object detection", 2016, ["C", "A"], 30000, TOPIC),
    "P": ("Feature pyramid networks for object detection", 2017, ["C", "B"], 20000, TOPIC),
    "D": ("Mask R-CNN", 2017, ["C", "P", "B"], 28000, TOPIC),
    "E": ("End-to-end object detection with transformers", 2020, ["D", "C"], 12000, TOPIC),
    "R1": ("Open-vocabulary detection at scale", None, ["E", "D"], 60, TOPIC),
    "R2": ("Real-time detection transformers revisited", None, ["E"], 25, TOPIC),
    "SV": ("A survey of deep object detection", 2019, ["A", "B", "C", "D", "Y"], 3000, TOPIC),
    "X": ("Protein folding with attention", 2021, ["I"], 15000, OFF),
}
DATES = {"R1": "2026-05-10", "R2": "2026-02-01"}
VEC = {k: vec(v[4]) for k, v in WORLD.items()}


def rec(k, emb=True, refs=True):
    t, y, r, cites, _ = WORLD[k]
    pd = DATES.get(k)
    return PaperRecord(
        title=t,
        year=y or int(pd[:4]),
        s2_id=k,
        arxiv_id=f"00{k}",
        citation_count=cites,
        influential_citation_count=cites // 10,
        references=list(r) if refs else [],
        embedding=VEC[k] if emb else None,
        publication_date=pd,
        source="s2",
    )


class FakeS2:
    async def match(self, title):
        return next((rec(k) for k, v in WORLD.items() if v[0].lower().startswith(title.lower())), None)

    async def search(self, q, limit=10, year=None):
        if "protein" in q:
            return [rec("X")]
        if q.startswith("survey"):
            return [rec("SV")]
        return [rec(k) for k in ("C", "Y", "D", "P")][:limit]

    async def bulk(self, q, sort="", year=None, limit=100):
        return [rec("R1"), rec("R2")]

    async def batch(self, ids, references=True, embedding=False):
        out = []
        for i in ids:
            k = i.split(":", 1)[1].removeprefix("00") if ":" in i else i
            if k in WORLD:
                out.append(rec(k, emb=embedding, refs=references))
        return out


class FakeOA:
    async def work(self, ident):
        return PaperRecord(title="x", openalex_id="W" + ident[-2:])

    async def citing(self, oa_id, limit=25):
        return [
            PaperRecord(title=WORLD["E"][0], arxiv_id="00E"),
            PaperRecord(title=WORLD["X"][0], arxiv_id="00X"),
        ]


class FakeArxiv:
    async def search(self, q, max_results=8):
        return [PaperRecord(title=WORLD["B"][0], arxiv_id="00B")]


SPEC = TopicSpec(
    slug="rcnn",
    title="R-CNN family",
    core_query="region-based object detection",
    subtopics=["two-stage detectors", "feature pyramids", "instance segmentation"],
    landmarks=["Rich feature hierarchies", "Fast R-CNN", "Faster R-CNN", "Mask R-CNN"],
    must_include=[
        "Rich feature hierarchies for accurate object detection",
        "Fast R-CNN",
        "Faster R-CNN",
        "Mask R-CNN",
    ],
    depth="overview",
)


@pytest.fixture
async def result():
    return await build(SPEC, S2Scholar(FakeS2(), FakeOA()), FakeArxiv(), today=TODAY)


async def test_spine_follows_landmarks_and_checks_pass(result):
    titles = [result.pool.cands[k].rec.title for k in result.ordered.spine]
    assert (
        titles.index("Fast R-CNN")
        < titles.index("Faster R-CNN: Towards real-time object detection")
        < titles.index("Mask R-CNN")
    )
    checks = run_checks(result, TODAY)
    assert all(ok for _, ok, _ in checks), checks


async def test_selection_quotas_and_off_topic_guard(result):
    sel = set(result.selected)
    assert {"A", "B", "C", "D"} <= sel  # anchors always kept
    assert sel & {"R1", "R2"}  # frontier quota
    assert "X" not in sel  # off-topic despite many citations
    assert sel & {"F", "I"}  # foundational quota
    for k in result.selected:
        assert result.pool.cands[k].reason


async def test_branches_never_precede_their_prerequisites(result):
    idx = {k: i for i, k in enumerate(result.ordered.order)}
    for u, v in result.ordered.dag.edges:
        assert idx[u] < idx[v], (u, v)
    assert set(result.ordered.order) == set(result.selected)


async def test_persist_writes_draft_path(result, tmp_path):
    p = tmp_path / "pp.db"
    c = open_connection(p)
    migrate(c, p)
    c.execute("BEGIN")
    pid = persist(c, result, today=TODAY)
    c.execute("COMMIT")
    assert c.execute("SELECT status FROM paths WHERE id=?", (pid,)).fetchone()[0] == "draft"
    n_nodes = c.execute("SELECT count(*) FROM path_nodes WHERE path_id=?", (pid,)).fetchone()[0]
    assert n_nodes == len(result.selected)
    spine = c.execute("SELECT count(*) FROM path_nodes WHERE path_id=? AND is_on_spine=1", (pid,)).fetchone()[
        0
    ]
    assert spine == len(result.ordered.spine)
    assert c.execute("SELECT count(*) FROM candidate_pool WHERE path_id=?", (pid,)).fetchone()[0] == len(
        result.pool.cands
    )
    assert c.execute("SELECT count(*) FROM citations").fetchone()[0] == result.pool.graph.number_of_edges()
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []


async def test_report_renders(result):
    from paperpath.pathbuilder.report import render_report

    h = render_report(result, TODAY)
    assert h.startswith("<!doctype html>") and "Quality checks" in h and "Mask R-CNN" in h
    assert "Protein folding" in h and "Less related to this topic" in h  # rejected with a reason
    assert "prelude to" in h


async def test_paths_api_reads_a_persisted_path(result, app_client):
    rt = app_client.app.app.state.runtime
    async with rt.db.write() as c:
        pid = persist(c, result, today=TODAY)
    lst = app_client.get("/api/paths").json()["items"]
    assert [p["id"] for p in lst] == [pid]
    p = app_client.get(f"/api/paths/{pid}").json()
    assert p["status"] == "draft" and len(p["nodes"]) == len(result.selected)
    assert [n["order"] for n in p["nodes"]] == sorted(n["order"] for n in p["nodes"])
    assert sum(n["spine"] for n in p["nodes"]) == len(result.ordered.spine)
    assert app_client.get("/api/paths/nope").status_code == 404
