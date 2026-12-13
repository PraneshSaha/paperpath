"""Pool.add: the same work under two ids (a preprint and its proceedings version) becomes one candidate."""

from __future__ import annotations

import pytest

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.pool import Pool


def preprint() -> PaperRecord:
    return PaperRecord(
        title="Fast R-CNN",
        openalex_id="W100",
        year=2015,
        publication_date="2015-04-30",
        arxiv_id="1504.08083",
        citation_count=900,
        references=["W1", "W2"],
    )


def proceedings() -> PaperRecord:
    return PaperRecord(
        title="Fast R-CNN.",  # the proceedings' own punctuation: same normalised title
        openalex_id="W200",
        year=2016,
        publication_date="2016-02-18",
        doi="10.1109/iccv.2015.169",
        citation_count=25000,
        abstract="This paper proposes a Fast Region-based Convolutional Network method.",
        references=["W2", "W3"],
        embedding=[0.1, 0.2, 0.3],
    )


@pytest.mark.parametrize("first_preprint", [True, False])
def test_a_preprint_and_its_proceedings_version_merge_into_one_candidate(first_preprint):
    pool = Pool()
    a, b = (preprint(), proceedings()) if first_preprint else (proceedings(), preprint())
    kept = pool.add(a, "seed")
    merged = pool.add(b, "forward")
    assert merged is kept and len(pool.cands) == 1
    keep_key, alias_key = ("W100", "W200") if first_preprint else ("W200", "W100")
    assert set(pool.cands) == {keep_key} and pool.alias == {alias_key: keep_key}
    r = merged.rec
    assert (r.year, r.publication_date) == (2015, "2015-04-30")  # the original, not the reprint
    assert r.citation_count == 25000  # the larger count
    assert set(r.references) == {"W1", "W2", "W3"} and len(r.references) == 3  # union, no duplicates
    assert r.arxiv_id == "1504.08083" and r.doi == "10.1109/iccv.2015.169" and r.abstract
    assert merged.origin == {"seed", "forward"}
    assert merged.vec is not None  # the proceedings record's embedding was kept


def test_citation_edges_go_through_the_alias():
    pool = Pool()
    pool.add(preprint(), "seed")
    pool.add(proceedings(), "seed")
    for k, refs in (("W1", []), ("W2", []), ("W3", []), ("W9", ["W200"]), ("W8", ["W100", "W200"])):
        pool.add(PaperRecord(title=f"Paper {k}", openalex_id=k, year=2017, references=refs), "forward")
    pool.build_graph()
    g = pool.graph
    assert "W200" not in g  # the alias is not a node of its own
    assert g.has_edge("W9", "W100")  # a paper citing the proceedings version cites the kept candidate
    assert list(g.successors("W8")) == ["W100"]  # citing both versions is one edge
    assert set(g.successors("W100")) == {"W1", "W2", "W3"}  # the merged references
    # the alias id arriving again, even under another title, lands on the kept candidate
    again = pool.add(PaperRecord(title="Fast R-CNN (ICCV version)", openalex_id="W200", year=2016), "web")
    assert again is pool.cands["W100"] and "web" in again.origin and len(pool.cands) == 6


def test_different_papers_and_unusable_records_are_not_merged():
    pool = Pool()
    pool.add(preprint(), "seed")
    other = pool.add(PaperRecord(title="Faster R-CNN", openalex_id="W300", year=2015), "seed")
    assert other is not None and set(pool.cands) == {"W100", "W300"} and pool.alias == {}
    assert pool.add(PaperRecord(title="No id at all", arxiv_id="1234.5678"), "seed") is None
    assert pool.add(PaperRecord(title="", openalex_id="W400"), "seed") is None
    assert set(pool.cands) == {"W100", "W300"}
