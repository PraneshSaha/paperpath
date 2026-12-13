"""Step 5 on degenerate pools: no anchors, nothing on topic, missing years and vectors."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.pool import Candidate, Pool
from paperpath.pathbuilder.score import Weights, is_frontier, score_pool
from paperpath.pathbuilder.select import MIN_RELEVANCE, select
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, TopicSpec

TODAY = date(2026, 12, 12)
rng = np.random.default_rng(7)
ON, OFF = rng.normal(size=8), rng.normal(size=8)


def spec(depth: str = "standard") -> TopicSpec:
    return TopicSpec(slug="t", title="t", core_query="q", subtopics=["s"], depth=depth)  # type: ignore[arg-type]


def cand(k: str, year: int | None, rel: float, cent: float = 0.1, cites: int = 100, **rec) -> Candidate:
    c = Candidate(PaperRecord(title=f"Paper {k}", s2_id=k, year=year, citation_count=cites, **rec))
    c.origin = {"seed"}
    c.scores = {
        "relevance": rel,
        "citations": 0.5,
        "influence": 0.0,
        "centrality": cent,
        "coverage": 0.0,
        "velocity": 0.1,
        "frontier": 0.6 * rel,
    }
    return c


def pool_of(*cands: Candidate, anchors: list[str] = ()) -> Pool:
    p = Pool()
    for c in cands:
        p.cands[c.key] = c
    p.anchors = list(anchors)
    return p


def test_nothing_on_topic_means_a_short_path_of_only_the_anchors():
    pool = pool_of(
        cand("A1", 1995, 0.9),  # old enough to meet the foundational quota themselves
        cand("A2", 1996, 0.9),
        *[cand(f"N{i}", 2000 + i, 0.2, cent=0.5) for i in range(8)],  # well cited, central, off-topic
        cand("R", 2026, 0.3, cites=500, publication_date="2026-06-01", venue="NeurIPS"),  # vouched, off-topic
        anchors=["A1", "A2"],
    )
    chosen = select(pool, spec(), [], Weights(), TODAY)
    assert chosen == ["A1", "A2"]  # stops short rather than filling the budget with noise


@pytest.mark.xfail(
    strict=True,
    reason="BUG: select()'s foundational quota has no relevance guard: when no anchor is in the oldest "
    "quartile it takes the most central old paper even if it is off-topic (relevance 0.2 < 0.55 cut-off)",
)
def test_the_foundational_quota_never_takes_an_off_topic_paper():
    pool = pool_of(
        cand("A1", 2018, 0.9),
        cand("A2", 2019, 0.9),
        cand("OLD", 1995, 0.2, cent=1.0),  # the most central old paper, but about something else
        *[cand(f"N{i}", 2000 + i, 0.2) for i in range(6)],
        anchors=["A1", "A2"],
    )
    chosen = select(pool, spec(), [], Weights(), TODAY)
    assert [k for k in chosen if pool.cands[k].scores["relevance"] < MIN_RELEVANCE] == []


def test_without_anchors_selection_still_fills_with_on_topic_papers():
    pool = pool_of(
        *[cand(f"OLD{i}", 1990 + i, 0.56, cent=0.6 + i / 10) for i in range(4)],  # on topic, weaker
        *[cand(f"T{i}", 2005 + i, 0.9, cent=0.5) for i in range(14)],
        cand("OFF", 2012, 0.1, cent=1.0, cites=10**6),
        cand("REC", 2026, 0.95, cites=0, publication_date="2026-10-01"),  # recent, nobody vouches for it
    )
    total = DEPTH_BUDGET["standard"][1]
    chosen = select(pool, spec(), [], Weights(), TODAY)
    assert len(chosen) == total and len(set(chosen)) == total
    assert "OFF" not in chosen and "REC" not in chosen
    assert all(pool.cands[k].reason for k in chosen)
    # the foundational quota: exactly one of the oldest quartile, the most central of them
    assert [k for k in chosen if k.startswith("OLD")] == ["OLD3"]


@pytest.mark.parametrize("depth", list(DEPTH_BUDGET))
def test_missing_years_and_vectors_are_handled(depth):
    """End to end through scoring: papers without a vector can't be judged relevant, so only an anchor
    without one gets in; papers without a year never take the foundational slot."""
    pool = Pool()
    recs = [
        PaperRecord(
            title=f"On {i}",
            s2_id=f"T{i}",
            year=2000 + i,
            citation_count=50 + i,
            embedding=list(ON + 0.1 * rng.normal(size=8)),
            references=[f"T{i - 1}"] if i else [],
        )
        for i in range(25)
    ]
    recs += [
        PaperRecord(title="No vector anchor", s2_id="AV", year=2010, citation_count=10),
        PaperRecord(title="No vector, cited a lot", s2_id="NV", year=2005, citation_count=10**5),
        PaperRecord(title="No year", s2_id="NY", citation_count=500, embedding=list(ON)),
        PaperRecord(title="Off topic", s2_id="OFF", year=1990, citation_count=10**5, embedding=list(OFF)),
    ]
    for r in recs:
        pool.add(r, "seed")
    pool.seeds = [f"T{i}" for i in range(25)]
    pool.anchors = ["AV"]
    pool.build_graph()
    score_pool(pool, Weights(), TODAY)
    chosen = select(pool, spec(depth), [ON], Weights(), TODAY)
    _, total = DEPTH_BUDGET[depth]
    assert chosen[0] == "AV" and 1 < len(chosen) == len(set(chosen)) <= total
    assert "NV" not in chosen and "OFF" not in chosen
    assert all(pool.cands[k].vec is not None for k in chosen[1:])
    assert not ("NY" in chosen and "foundational" in pool.cands["NY"].reason)
    assert all(pool.cands[k].scores["relevance"] >= MIN_RELEVANCE for k in chosen[1:])
    assert not [
        k for k in chosen if is_frontier(pool.cands[k], TODAY) and "recent" not in pool.cands[k].reason
    ]
