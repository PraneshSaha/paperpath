"""The path builder on the OpenAlex route (no S2 key): same synthetic world, served as OpenAlex works."""

from __future__ import annotations

import numpy as np
import pytest
from tests.backend.pathbuilder.test_pipeline import DATES, SPEC, TODAY, WORLD

from paperpath.ingest.embed import FakeEmbedder
from paperpath.pathbuilder.builder import build
from paperpath.pathbuilder.checks import run_checks
from paperpath.pathbuilder.score import Weights, base_score
from paperpath.pathbuilder.source import OpenAlexScholar

ABSTRACT = {
    "X": "We predict protein structures from amino acid sequences with attention over residue pairs.",
}
DETECTION = "Object detection with convolutional networks: region proposals, bounding boxes and detectors."


def work(k: str) -> dict:
    title, year, refs, cites, _ = WORLD[k]
    pd = DATES.get(k)
    words = ABSTRACT.get(k, DETECTION).split()
    return {
        "id": f"https://openalex.org/W{k}",
        "title": title,
        "publication_year": year or int(pd[:4]),
        "publication_date": pd or f"{year}-06-01",
        "cited_by_count": cites,
        "ids": {"arxiv": f"https://arxiv.org/abs/00{k}"},
        "abstract_inverted_index": {w: [i] for i, w in enumerate(words)},
        "referenced_works": [f"https://openalex.org/W{r}" for r in refs],
    }


class FakeOAHttp:
    """Answers the OpenAlex /works queries the scholar makes, from WORLD."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def credentials(self):  # pragma: no cover - not used here
        return None

    async def get_json(self, url: str, params: dict | None = None, **_kw) -> dict:
        p = dict(params or {})
        self.calls.append(p)
        f, q = str(p.get("filter", "")), str(p.get("search", "")).lower()
        if f.startswith("openalex_id:"):
            keys = [x.removeprefix("W") for x in f.split(":", 1)[1].split("|")]
        elif f.startswith("doi:"):
            keys = [x.rsplit(".", 1)[-1].removeprefix("00") for x in f.split(":", 1)[1].split("|")]
        elif f.startswith("cites:"):
            target = f.split(":", 1)[1].removeprefix("W")
            keys = sorted((k for k, v in WORLD.items() if target in v[2]), key=lambda k: -WORLD[k][3])
        elif "from_publication_date" in f:
            keys = ["R1", "R2"]
        elif "type:review" in f:
            keys = ["SV"]
        elif "protein" in q:
            keys = ["X"]
        else:
            hit = [k for k, v in WORLD.items() if q and q in v[0].lower()]
            keys = hit or ["C", "Y", "D", "P"]
        keys = [k for k in keys if k in WORLD][: int(p.get("per-page", 25))]
        return {"results": [work(k) for k in keys]}


class FakeArxiv:
    async def search(self, q, max_results=8):
        from paperpath.ingest.records import PaperRecord

        return [PaperRecord(title=WORLD["B"][0], arxiv_id="00B")]


@pytest.fixture
async def oa_result():
    from paperpath.ingest.openalex import OpenAlex

    scholar = OpenAlexScholar(OpenAlex(FakeOAHttp()), FakeEmbedder())  # type: ignore[arg-type]
    return await build(SPEC, scholar, FakeArxiv(), today=TODAY)


async def test_openalex_route_builds_the_same_lineage(oa_result):
    res = oa_result
    assert res.source == "openalex"
    assert set(res.pool.cands) >= {"WA", "WB", "WC", "WD"}  # OpenAlex work ids are the pool keys
    titles = [res.pool.cands[k].rec.title for k in res.ordered.spine]
    assert titles.index("Fast R-CNN") < titles.index("Faster R-CNN: Towards real-time object detection")
    assert {"WA", "WB", "WC", "WD"} <= set(res.selected)  # anchors kept
    assert "WX" not in res.selected  # off-topic, despite its citations
    assert res.pool.graph.has_edge("WB", "WA")  # citation edges come from referenced_works
    checks = run_checks(res, TODAY)
    assert all(ok for _, ok, _ in checks), checks


async def test_without_influence_counts_the_build_scores_with_renormalised_weights(oa_result):
    """OpenAlex has no influential-citation counts: its build spreads that weight over the other signals,
    so a paper isn't marked down for a signal the source can't give."""
    w = Weights().without_influence()
    cands = list(oa_result.pool.cands.values())
    assert all(c.scores["influence"] == 0.0 for c in cands)
    assert all(c.score == base_score(c, w) for c in cands)
    # the renormalisation matters: the plain weights would score every scored paper lower
    assert any(base_score(c, Weights()) < c.score for c in cands)


async def test_with_influence_counts_the_build_keeps_the_plain_weights():
    from tests.backend.pathbuilder.test_pipeline import FakeArxiv as S2Arxiv
    from tests.backend.pathbuilder.test_pipeline import FakeOA, FakeS2

    from paperpath.pathbuilder.source import S2Scholar

    res = await build(SPEC, S2Scholar(FakeS2(), FakeOA()), S2Arxiv(), today=TODAY)
    cands = list(res.pool.cands.values())
    assert any(c.scores["influence"] > 0 for c in cands)
    assert all(c.score == base_score(c, Weights()) for c in cands)


@pytest.mark.parametrize("seed", range(25))
def test_without_influence_keeps_ratios_and_sums_to_one(seed):
    rng = np.random.default_rng(seed)
    raw = rng.dirichlet(np.ones(5))  # random weights summing to 1, influence included
    if seed == 0:
        raw = np.array([0.0, 0.0, 1.0, 0.0, 0.0])  # all weight on influence: nothing to spread it over
    w = Weights(*map(float, raw))
    r = w.without_influence()
    others = ("relevance", "citations", "centrality", "coverage")
    if sum(getattr(w, f) for f in others) == 0:
        assert r == w  # left as is rather than dividing by zero
        return
    assert r.influence == 0.0
    assert sum(getattr(r, f) for f in others) == pytest.approx(1.0)
    for f in others:  # each signal keeps its share of the non-influence weight
        assert getattr(r, f) == pytest.approx(getattr(w, f) / (1 - w.influence))
