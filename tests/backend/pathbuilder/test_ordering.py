"""Step 7 on small hand-built pools: the prerequisite DAG (cycle breaking), the spine, branches and preludes."""

from __future__ import annotations

import networkx as nx
import pytest

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.order import order, prereq_dag
from paperpath.pathbuilder.pool import Candidate, Pool
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, TopicSpec


def make_pool(papers: dict[str, tuple], anchors: list[str] = (), companions: set[str] = frozenset()) -> Pool:
    """papers: key -> (year, [keys it cites], score[, title])."""
    pool = Pool()
    for k, (year, refs, score, *title) in papers.items():
        rec = PaperRecord(
            title=title[0] if title else f"Paper {k}", s2_id=k, year=year, references=list(refs)
        )
        pool.cands[k] = Candidate(rec, origin={"seed"}, score=score)
    pool.anchors = list(anchors)
    pool.companions = set(companions)
    pool.build_graph()
    return pool


def spec(depth: str = "overview") -> TopicSpec:
    return TopicSpec(slug="t", title="t", core_query="q", subtopics=["s"], depth=depth)  # type: ignore[arg-type]


def assert_reading_order_valid(o, selected: list[str]) -> None:
    assert sorted(o.order) == sorted(selected)  # every selected paper, once
    idx = {k: i for i, k in enumerate(o.order)}
    assert all(idx[u] < idx[v] for u, v in o.dag.edges)  # prerequisites first
    assert nx.is_directed_acyclic_graph(o.dag)


# ---- cycle breaking ---------------------------------------------------------------------------------
def test_a_citation_cycle_is_broken_at_the_newest_prerequisite():
    # A (2015) cites B (2017): an updated preprint. B cites C, C cites A: a 3-cycle in "read first" edges
    pool = make_pool({"A": (2015, ["B"], 1), "B": (2017, ["C"], 1), "C": (2016, ["A"], 1)})
    dag, removed = prereq_dag(pool, ["A", "B", "C"])
    assert removed == [("B", "A")]  # "read B before A" goes: B is the newest prerequisite in the cycle
    assert nx.is_directed_acyclic_graph(dag)
    assert set(dag.edges) == {("A", "C"), ("C", "B")}  # the remaining edges are all kept


def test_concept_edges_that_close_a_cycle_are_broken_by_the_same_rule():
    pool = make_pool({"A": (2012, [], 1), "B": (2014, ["A"], 1), "C": (2018, ["B"], 1)})
    # the concept map claims C introduces something A uses: C → A closes A → B → C → A
    dag, removed = prereq_dag(pool, ["A", "B", "C"], extra=[("C", "A")])
    assert removed == [("C", "A")] and set(dag.edges) == {("A", "B"), ("B", "C")}


def test_two_separate_cycles_each_lose_one_edge_and_order_respects_the_rest():
    pool = make_pool(
        {
            "A": (2010, ["B"], 1),
            "B": (2011, ["A"], 1),  # A ⇄ B
            "C": (2012, ["A", "D"], 1),
            "D": (2013, ["C"], 1),  # C ⇄ D
        },
        anchors=["A"],
    )
    sel = ["A", "B", "C", "D"]
    o = order(pool, spec(), sel)
    assert sorted(o.removed_cycle_edges) == [("B", "A"), ("D", "C")]
    assert_reading_order_valid(o, sel)
    assert o.order.index("A") < o.order.index("B") and o.order.index("C") < o.order.index("D")


def test_papers_outside_the_selection_never_add_edges():
    pool = make_pool({"A": (2010, [], 1), "X": (2011, ["A"], 1), "B": (2012, ["X"], 1)})
    dag, removed = prereq_dag(pool, ["A", "B"])
    assert set(dag.nodes) == {"A", "B"} and list(dag.edges) == [] and removed == []


# ---- spine, branches, preludes ----------------------------------------------------------------------
def test_surveys_and_companions_never_sit_on_the_spine():
    pool = make_pool(
        {
            "A": (2010, [], 1.0),
            "B": (2012, ["A"], 1.0),
            "C": (2014, ["B"], 1.0),
            "S": (2013, ["B"], 9.0, "A survey of region detectors"),  # scores highest, on a B → D route
            "K": (2013, ["B"], 8.0, "Detection from first principles"),  # kept as a companion overview
            "D": (2016, ["C", "S", "K"], 1.0),
        },
        anchors=["A", "D"],
        companions={"K"},
    )
    sel = list(pool.cands)
    o = order(pool, spec(), sel)
    assert o.spine == ["A", "B", "C", "D"]  # the best-scoring route would run through S or K
    assert o.branches["S"] == "B" and o.branches["K"] == "B"
    assert_reading_order_valid(o, sel)


def test_a_survey_in_the_middle_of_a_chain_does_not_cut_the_spine():
    pool = make_pool(
        {
            "A": (2010, [], 1.0),
            "B": (2012, ["A"], 1.0),
            "C": (2014, ["B"], 1.0),
            "S": (2015, ["C"], 5.0, "A survey of region detectors"),
            "D": (2016, ["C", "S"], 1.0),  # D cites C directly, and the survey of C
        },
        anchors=["A", "D"],
    )
    o = order(pool, spec(), list(pool.cands))
    assert o.spine == ["A", "B", "C", "D"]


def test_without_anchors_the_best_non_survey_paper_starts_the_spine():
    pool = make_pool(
        {
            "S": (2011, [], 9.0, "A survey of everything"),
            "A": (2010, [], 3.0),
            "B": (2012, ["A"], 2.0),
            "C": (2014, ["B"], 1.0),
            "Z": (2013, [], 1.5),  # unrelated by citation
        }
    )
    sel = list(pool.cands)
    o = order(pool, spec(), sel)
    assert o.spine[0] == "A"  # S scores higher but a survey never anchors
    assert o.spine == ["A", "B", "C"]  # the frontier tail follows A's descendants
    assert "S" not in o.spine and o.branches["Z"] == "B"  # Z hangs off the latest spine paper not newer
    assert_reading_order_valid(o, sel)


_PRELUDE_WORLD = {
    "A": (2010, [], 1.0),
    "B": (2012, ["A"], 1.0),
    "P": (2008, [], 0.1),  # older background C builds on, with nothing on the spine before it
    "C": (2014, ["B", "P"], 1.0),
    "D": (2016, ["C"], 1.0),
    "E": (2013, ["B"], 0.1),  # a branch of B
}


def test_a_prerequisite_of_the_spine_with_nothing_before_it_is_a_prelude():
    pool = make_pool(_PRELUDE_WORLD, anchors=["A", "D"])
    sel = list(pool.cands)
    o = order(pool, spec(), sel)
    assert o.spine == ["A", "B", "C", "D"]
    assert o.branches["P"] == "C" and o.branches["E"] == "B"  # P hangs before its first dependent
    # P is not read at the start just because it is the oldest: it comes after B, right before C's turn
    assert o.order.index("B") < o.order.index("P") < o.order.index("C")
    assert_reading_order_valid(o, sel)


def test_a_prelude_is_read_immediately_before_its_spine_paper():
    pool = make_pool(_PRELUDE_WORLD, anchors=["A", "D"])
    o = order(pool, spec(), list(pool.cands))
    assert o.order == ["A", "B", "E", "P", "C", "D"]


@pytest.mark.parametrize("anchors", [["P02", "P06"], ["P02", "P08"], ["P02", "P25"]])
@pytest.mark.parametrize("depth", list(DEPTH_BUDGET))
def test_the_spine_stays_within_the_depth_budget(depth, anchors):
    # a long chain (30 papers, each citing the previous), two anchors on it at varying distances
    papers = {f"P{i:02d}": (1990 + i, [f"P{i - 1:02d}"] if i else [], 1.0) for i in range(30)}
    pool = make_pool(papers, anchors=anchors)
    sel = list(pool.cands)
    o = order(pool, spec(depth), sel)
    spine_max, _ = DEPTH_BUDGET[depth]
    assert len(o.spine) <= spine_max
    assert o.spine[0] == anchors[0] and anchors[1] in o.spine
    assert [int(k[1:]) for k in o.spine] == sorted(int(k[1:]) for k in o.spine)  # along the chain
    assert sum(len(s) for s in o.stages) == len(o.spine) and o.stages[-1][0] == anchors[1]
    assert_reading_order_valid(o, sel)


# ---- topic shape: how the spine is cut into stages -------------------------------------------------
def _shaped(shape, focus=None, family=None, subtopics=("a", "b", "c")):
    from paperpath.pathbuilder.order import shape_stages
    from paperpath.pathbuilder.pool import Pool

    pool = Pool()
    pool.focus, pool.family = focus, dict(family or {})
    sp = spec().model_copy(update={"shape": shape, "subtopics": list(subtopics)})
    spine = ["P1", "P2", "M", "S1", "S2", "S3"]
    return spine, shape_stages(pool, sp, spine, anchors={"P1", "M", "S2"})


def test_a_story_is_cut_into_before_the_method_the_method_and_after():
    _, (stages, hints, approach) = _shaped("story", focus="M")
    assert stages == [["P1", "P2"], ["M"], ["S1", "S2", "S3"]]
    assert "why it came" in hints[0] and "shortcomings" in hints[2] and approach == ["", "", ""]
    # the method first: no empty "before" stage
    _, (stages, hints, _) = _shaped("story", focus="P1")
    assert stages == [["P1"], ["P2", "M", "S1", "S2", "S3"]] and "method itself" in hints[0]
    # a story whose method never reached the spine falls back to stages at anchors
    _, (stages, _, _) = _shaped("story", focus="elsewhere")
    assert stages == [["P1", "P2"], ["M", "S1"], ["S2", "S3"]]


def test_a_map_starts_a_stage_where_the_family_changes_and_names_it():
    fam = {"P1": 0, "P2": 0, "M": 1, "S1": 1, "S2": 2, "S3": 2}
    spine, (stages, hints, approach) = _shaped("map", family=fam)
    assert stages == [["P1", "P2"], ["M", "S1"], ["S2", "S3"]]
    # no shared foundations: the first stage is a family too, named and offered for going deeper
    assert approach == ["a", "b", "c"] and "a" in hints[0] and "b" in hints[1]
    assert [k for s in stages for k in s] == spine  # stages stay contiguous: reading order is untouched


def test_a_maps_foundations_are_a_stage_of_their_own_named_for_no_family():
    from paperpath.pathbuilder.order import shape_stages
    from paperpath.pathbuilder.pool import Pool

    pool = Pool()
    pool.family = {"P1": 0, "P2": 2, "M": 1, "S1": 1, "S2": 2, "S3": 2}
    sp = spec().model_copy(update={"shape": "map", "subtopics": ["a", "b", "c"]})
    spine = ["P1", "P2", "M", "S1", "S2", "S3"]
    stages, hints, approach = shape_stages(pool, sp, spine, set(), foundations=2)
    assert stages == [["P1", "P2"], ["M", "S1"], ["S2", "S3"]]
    assert approach == ["", "b", "c"] and hints[0].startswith("the foundations")  # not labelled "a" or "c"


def test_a_map_that_zigzags_between_families_is_merged_down_to_at_most_one_stage_per_family_plus_one():
    fam = {"P1": 0, "P2": 1, "M": 0, "S1": 1, "S2": 0, "S3": 1}  # alternates every paper
    spine, (stages, _, approach) = _shaped("map", family=fam, subtopics=("a", "b"))
    assert len(stages) <= 3 and [k for s in stages for k in s] == spine
    assert all(a in ("a", "b") for a in approach)


def test_in_a_map_a_side_paper_joins_its_own_familys_stage_when_the_order_allows():
    """Spine: family a (A1, A2), then family b (B1, B2). Late side papers: X (family a, unrelated by
    citation, newest of all) would hang off the last spine paper; it now joins family a's stage. Y (family
    a) cites B1, so it can't be read in family a's stage, and stays after B1."""
    pool = make_pool(
        {
            "A1": (2010, [], 5.0),
            "A2": (2012, ["A1"], 5.0),
            "B1": (2014, ["A2"], 5.0),
            "B2": (2016, ["B1"], 5.0),
            "X": (2024, [], 1.0),
            "Y": (2023, ["B1"], 1.0),
        },
        anchors=["A1", "B2"],
    )
    pool.family = {"A1": 0, "A2": 0, "B1": 1, "B2": 1, "X": 0, "Y": 0}
    sp = spec("standard").model_copy(update={"shape": "map", "subtopics": ["a", "b"]})
    sel = list(pool.cands)
    o = order(pool, sp, sel)
    assert o.stages == [["A1", "A2"], ["B1", "B2"]] and o.stage_approach == ["a", "b"]
    assert o.branches["X"] in ("A1", "A2")  # its family's stage, not the last spine paper
    assert o.branches["Y"] in ("B1", "B2")  # builds on B1: can't move before it
    assert_reading_order_valid(o, sel)
    # without a map, the old rule: the latest spine paper not newer than it
    plain = order(pool, spec("standard"), sel)
    assert plain.branches["X"] == "B2"


def test_a_side_paper_follows_a_prerequisite_that_moved_to_a_later_family_stage():
    """H (family b) builds on A1, so it first hangs off family a's stage, then moves to family b's stage.
    Z (no family) builds on H: it must move with it, not stay in family a's stage while the reading order
    pushes it after H (seen live: a paper listed in stage 4 read after stage 6)."""
    pool = make_pool(
        {
            "A1": (2010, [], 5.0),
            "A2": (2012, ["A1"], 5.0),
            "B1": (2014, ["A2"], 5.0),
            "B2": (2016, ["B1"], 5.0),
            "H": (2011, ["A1"], 1.0),
            "Z": (2012, ["H"], 1.0),
        },
        anchors=["A1", "B2"],
    )
    pool.family = {"A1": 0, "A2": 0, "B1": 1, "B2": 1, "H": 1}
    sp = spec("standard").model_copy(update={"shape": "map", "subtopics": ["a", "b"]})
    sel = list(pool.cands)
    o = order(pool, sp, sel)
    stage = {k: i for i, st in enumerate(o.stages) for k in st}
    assert stage[o.branches["H"]] == 1  # its family's stage
    assert stage[o.branches["Z"]] >= stage[o.branches["H"]]  # never listed before what it builds on
    assert_reading_order_valid(o, sel)


def _map_pool(papers, family, anchors):
    pool = make_pool(papers, anchors=anchors)
    pool.family = family
    return pool, spec("standard").model_copy(update={"shape": "map", "subtopics": ["a", "b"]})


def test_a_map_reads_each_family_together_after_the_shared_foundations():
    """F is built on by both families; a and b grew side by side (a1 2020, b1 2021, a2 2022, b2 2023).
    In time order the stages would alternate a, b, a, b (seen live); a map reads F, then a, then b. X is
    built on only through F, but F builds on it, so it is part of the foundations too."""
    papers = {
        "X": (2014, [], 5.0),
        "F": (2017, ["X"], 5.0),
        "a1": (2020, ["F"], 5.0),
        "b1": (2021, ["F"], 5.0),
        "a2": (2022, ["a1"], 5.0),
        "b2": (2023, ["b1"], 5.0),
    }
    fam = {"X": 0, "F": 0, "a1": 0, "a2": 0, "b1": 1, "b2": 1}
    pool, sp = _map_pool(papers, fam, anchors=list(papers))
    sel = list(papers)
    o = order(pool, sp, sel)
    assert o.stages == [["X", "F"], ["a1", "a2"], ["b1", "b2"]] and o.stage_approach == ["", "a", "b"]
    assert_reading_order_valid(o, sel)


def test_grouping_families_never_puts_a_paper_before_what_it_builds_on():
    """a2 builds on b1 (and only family a does): family a can't be read in one go, so b comes between its
    two papers rather than a2 before b1."""
    papers = {
        "F": (2017, [], 5.0),
        "a1": (2020, ["F"], 5.0),
        "b1": (2021, ["F"], 5.0),
        "a2": (2022, ["a1", "b1"], 5.0),
        "b2": (2023, ["F"], 5.0),
    }
    fam = {"F": 0, "a1": 0, "a2": 0, "b1": 1, "b2": 1}
    pool, sp = _map_pool(papers, fam, anchors=list(papers))
    sel = list(papers)
    o = order(pool, sp, sel)
    assert o.spine == ["F", "a1", "b1", "b2", "a2"] and o.stages[0] == ["F"]
    assert_reading_order_valid(o, sel)


def _swap_with(stages_after):
    """_apply_swaps on a path whose re-ordering after the swap gives `stages_after`."""
    from types import SimpleNamespace

    from paperpath.pathbuilder.order import Ordered
    from paperpath.pathbuilder.pipeline import PathBuild

    def ordered(stages, chosen=("F", "a1", "a2", "b1", "b2", "s1")):
        spine = [k for st in stages for k in st]
        side = [k for k in chosen if k not in spine]
        n = len(stages)
        return Ordered(
            spine, {k: spine[-1] for k in side}, stages, nx.DiGraph(), [*spine, *side], [], [""] * n, [""] * n
        )

    pool = make_pool(
        {k: (2020, [], 1.0) for k in ("F", "a1", "a2", "b1", "b2", "s1", "s2", "c1")}, anchors=["F"]
    )
    fake = SimpleNamespace(
        pool=pool, _ordered=lambda spec, chosen, concepts: ordered(stages_after(chosen), chosen)
    )
    before = ordered([["F"], ["a1", "a2"], ["b1", "b2"]])
    return lambda remove, add: PathBuild._apply_swaps(
        fake, spec(), before, {}, {"swaps": [{"remove": remove, "add": add, "reason": "r"}], "notes": {}}
    )


def test_a_swap_that_keeps_every_stage_is_accepted_one_that_regroups_them_is_refused():
    """The pedagogy pass names the stages, then swaps; a swap that regroups the stages would leave the
    names over the wrong papers (seen live: same number of stages, every title shifted by one)."""
    same = _swap_with(lambda chosen: [["F"], ["a1", "a2"], ["b1", "b2"]])
    o = same("s1", "s2")  # a side paper for another: stages untouched
    assert "s2" in o.order and "s1" not in o.order
    spine_swap = _swap_with(lambda chosen: [["F"], ["a1", "c1"], ["b1", "b2"]])
    assert "c1" in spine_swap("a2", "c1").order  # a spine paper replaced in place: same stages
    regrouped = _swap_with(lambda chosen: [["F", "a1"], ["a2", "b1"], ["b2"]])  # still three stages
    o = regrouped("s1", "s2")
    assert "s1" in o.order and "s2" not in o.order  # refused: the path is unchanged
