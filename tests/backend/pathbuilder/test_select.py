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


# ---- recency: Classics · Balanced · Recent, and a From year ----------------------------------------
def _spread_world():
    """30 on-topic papers, one a year from 1995 to 2024, plus vouched recent papers; two landmarks are old."""
    cands = [cand(f"P{y}", y, 0.8 + (y % 3) * 0.02, cent=0.1 + (y % 5) * 0.05) for y in range(1995, 2025)]
    recent = [
        cand(f"R{i}", 2026, 0.8, cites=300, publication_date=f"2026-0{i + 1}-01", venue="NeurIPS")
        for i in range(5)
    ]
    return pool_of(*cands, *recent, anchors=["P1998", "P2001", "P2015"])


def _pick(**kw):
    pool = _spread_world()
    chosen = select(pool, spec("standard"), [], Weights(), TODAY, **kw)
    return pool, chosen, [pool.cands[k].rec.year for k in chosen]


def test_recency_moves_the_whole_path_older_or_newer_and_sizes_the_frontier():
    from statistics import median

    picks = {r: _pick(recency=r) for r in ("classics", "balanced", "recent")}
    med = {r: median(y for y in years) for r, (_, _, years) in picks.items()}
    assert med["classics"] < med["balanced"] < med["recent"]
    fr = {r: sum(is_frontier(p.cands[k], TODAY) for k in ch) for r, (p, ch, _) in picks.items()}
    assert fr["classics"] <= fr["balanced"] < fr["recent"] and fr["recent"] >= 2
    for _, chosen, _ in picks.values():  # the landmarks stay whatever the focus, and the budget is the same
        assert {"P1998", "P2001", "P2015"} <= set(chosen)
        assert len(chosen) == DEPTH_BUDGET["standard"][1]


@pytest.mark.parametrize("keep", [True, False])
def test_a_from_year_leaves_out_older_papers_except_a_couple_of_foundations(keep):
    pool, chosen, _ = _pick(from_year=2012, keep_foundations=keep)
    early = [k for k in chosen if pool.cands[k].rec.year < 2012]
    assert len(early) <= 2 if keep else not early
    if keep:  # the landmarks the field builds on are the earlier papers it keeps
        assert early and set(early) <= {"P1998", "P2001"}
    assert "P2015" in chosen and len(chosen) == DEPTH_BUDGET["standard"][1]  # filled from the allowed years


def test_a_paper_you_chose_stays_even_before_the_from_year():
    pool = _spread_world()
    pool.cands["P1996"].origin.add("chosen")
    pool.anchors.append("P1996")
    chosen = select(pool, spec(), [], Weights(), TODAY, from_year=2015, keep_foundations=False)
    assert "P1996" in chosen
    assert all(pool.cands[k].rec.year >= 2015 for k in chosen if k != "P1996")


def test_a_story_prefers_what_the_method_built_on_and_what_built_on_it():
    """Two equally good papers per slot: the ones in the method's citation neighbourhood win in a story;
    without a method to centre on, the slightly higher-scoring strangers win."""
    pool = pool_of(
        cand("M", 2015, 0.9),
        *[cand(f"N{i}", 2010 + i, 0.80) for i in range(4)],  # cited by or citing M
        *[cand(f"X{i}", 2010 + i, 0.84) for i in range(4)],  # a little more relevant, unrelated to M
        anchors=["M"],
    )
    for i in range(4):
        pool.graph.add_edge("M", f"N{i}") if i < 2 else pool.graph.add_edge(f"N{i}", "M")
    story = set(select(pool, spec("overview"), [], Weights(), TODAY, around="M"))
    plain = set(select(pool, spec("overview"), [], Weights(), TODAY))
    n = DEPTH_BUDGET["overview"][1] - 1  # slots after the method itself
    assert len(story & {f"N{i}" for i in range(4)}) == min(4, n)
    assert len(plain & {f"X{i}" for i in range(4)}) > len(plain & {f"N{i}" for i in range(4)})


def test_recent_keeps_the_oldest_quartile_out_of_the_fill():
    """The old papers are the strongest candidates here, so only the rule keeps them out: with Recent, a
    paper from the oldest quartile comes in as the foundation pick, never in the fill."""
    pool = pool_of(
        *[cand(f"O{y}", y, 0.95, cent=0.6, cites=5000) for y in range(1990, 2000)],  # old and strong
        *[cand(f"N{y}", y, 0.80, cent=0.1) for y in range(2000, 2030)],
    )
    chosen = select(pool, spec("standard"), [], Weights(), TODAY, recency="recent")
    ys = sorted(c.rec.year for c in pool.cands.values())
    q1 = ys[len(ys) // 4]
    old = [k for k in chosen if pool.cands[k].rec.year <= q1]
    assert len(old) == 1 and "foundational" in pool.cands[old[0]].reason
    assert len(chosen) == DEPTH_BUDGET["standard"][1]
    balanced = select(pool_of(*pool.cands.values()), spec("standard"), [], Weights(), TODAY)
    assert sum(pool.cands[k].rec.year <= q1 for k in balanced) > 1  # without Recent they do get in


def test_pickable_is_one_rule_on_topic_no_surveys_not_before_the_from_year():
    """The build's selection, the pedagogy pass's swaps and regenerating a stage all use this rule (each
    once had its own copy; regenerating let a survey in)."""
    from paperpath.pathbuilder.select import pickable, relevance_cut

    pool = pool_of(
        cand("ok", 2020, 0.9),
        cand("off", 2020, 0.01),
        cand("srv", 2020, 0.9),
        cand("old", 2009, 0.9),
    )
    pool.cands["srv"].rec.title = "Object detection in 20 years: A survey"
    p = {k: pickable(pool, pool.cands[k], from_year=2015) for k in pool.cands}
    assert p == {"ok": True, "off": False, "srv": False, "old": False}
    assert pickable(pool, pool.cands["old"])  # no From year: older papers are fine
    pool.survey_verdict["srv"] = False  # the survey check read it: a primary paper after all
    assert pickable(pool, pool.cands["srv"], from_year=2015)
    from paperpath.pathbuilder.select import MIN_RELEVANCE, MIN_RELEVANCE_CALIBRATED

    assert relevance_cut(pool) == MIN_RELEVANCE
    pool.calibrate = True  # local vectors, rescaled per pool: their own cut
    assert relevance_cut(pool) == MIN_RELEVANCE_CALIBRATED


# ---- M8: papers the learner has read are never picked -----------------------------------------------
def test_a_paper_youve_read_is_never_picked_whatever_route_it_could_take():
    """Known papers (docs/phases/M8.md §8.1) are skipped as a landmark, a foundation, a web find, a recent
    paper and in the fill; a paper you chose still wins. Matched by id or by title."""
    land = cand("LAND", 2015, 0.95, cent=0.9)  # a model landmark you've read
    land.origin = {"landmark", "seed"}
    found = cand("OLD", 1990, 0.9, cent=1.0)  # the most central old paper: the foundation pick
    web = cand("WEB", 2016, 0.9)
    web.origin = {"web"}
    fill = cand("FILL", 2017, 0.99, cent=0.8)  # the best fill candidate
    other_id = cand("DUP", 2018, 0.99, cent=0.8, openalex_id="W-dup")  # same paper, another id
    chose = cand("MINE", 2019, 0.9)  # you chose it and you've read it: chosen wins
    chose.origin = {"chosen"}
    rest = [cand(f"N{i}", 2000 + i, 0.8) for i in range(12)]
    pool = pool_of(land, found, web, fill, other_id, chose, *rest, anchors=["LAND", "MINE"])
    pool.known_ids = {"LAND", "OLD", "WEB", "FILL", "MINE"}
    pool.known_titles = {other_id.rec.title_norm}
    chosen = select(pool, spec(), [], Weights(), TODAY)
    assert "MINE" in chosen
    assert not {"LAND", "OLD", "WEB", "FILL", "DUP"} & set(chosen), chosen
    assert len(chosen) > 3, "the path still fills from the rest"


def test_with_nothing_read_the_selection_is_unchanged():
    def make():
        return pool_of(
            cand("A1", 2018, 0.9), *[cand(f"N{i}", 2000 + i, 0.8) for i in range(12)], anchors=["A1"]
        )

    a, b = make(), make()
    b.known_ids, b.known_titles = set(), set()
    assert select(a, spec(), [], Weights(), TODAY) == select(b, spec(), [], Weights(), TODAY)


def test_the_pool_cap_neither_counts_nor_centres_on_read_papers():
    from paperpath.pathbuilder.expand import cap

    known = [cand(f"K{i}", 2010, 0.9) for i in range(50)]
    new = [cand(f"C{i}", 2020, 0.9) for i in range(40)]
    for c in [*known, *new]:
        c.vec = (
            ON + rng.normal(scale=0.01, size=8)
            if c.key.startswith("K")
            else OFF + rng.normal(scale=0.3, size=8)
        )
    pool = pool_of(*known, *new)
    pool.seeds = [c.key for c in known[:5]] + [c.key for c in new[:3]]
    pool.known_ids = {c.key for c in known}
    cap(pool, limit=30)
    assert all(c.key in pool.cands for c in known), "read papers stay (why-not lists them)"
    assert sum(1 for k in pool.cands if k.startswith("C")) == 30, "the cap counts only new papers"


def test_a_saved_draft_remembers_which_papers_were_read():
    a = pool_of(cand("K", 2010, 0.9), cand("C", 2020, 0.9))
    a.known_ids = {"K"}
    m = a.order_meta("K")
    assert m.get("known") is True and "known" not in a.order_meta("C")
    b = Pool()
    b.restore_meta("p:7", m)
    assert b.is_known("p:7")
