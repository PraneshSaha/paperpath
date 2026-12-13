"""Rules behind which papers get picked: survey detection, top venues, the recent-paper bar."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.recent import RECENT_RATE, cites_per_year, recent_evidence, top_venue
from paperpath.pathbuilder.score import months_since
from paperpath.pathbuilder.surveys import flagged, is_survey

TODAY = date(2026, 12, 12)


def cand(rec: PaperRecord, origin: tuple[str, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(rec=rec, origin=set(origin))


@pytest.mark.parametrize(
    ("title", "work_type", "survey", "sent_to_check"),
    [
        ("A survey of deep object detection", None, True, False),  # the title says it plainly
        ("Deep Reinforcement Learning for Robotic Manipulation: A Review", None, True, False),
        ("Object detection in 20 years: A survey", None, True, False),
        ("Robot learning from demonstration", "review", True, False),  # the source says so
        ("Region proposals: an overview and a faster method", None, False, True),  # a word, not a verdict
        ("Deep RL for manipulation - the state of the art", None, False, True),
        ("Scaling policies achieves state-of-the-art grasping", None, False, False),
        ("Fast R-CNN", None, False, False),
    ],
)
def test_rules_decide_only_clear_surveys_and_flag_the_rest_for_the_check(
    title, work_type, survey, sent_to_check
):
    rec = PaperRecord(title=title, work_type=work_type)
    assert is_survey(rec) == survey
    assert bool(flagged(rec)) == sent_to_check
    assert not (is_survey(rec) and flagged(rec))  # a paper is decided or flagged, never both


def test_top_venue_reads_every_place_a_paper_appeared():
    assert top_venue(
        PaperRecord(title="x", venues=["arXiv (Cornell University)", "Conference on Robot Learning"])
    )
    assert top_venue(PaperRecord(title="x", venues=["arXiv (Cornell University)"])) is None


def test_a_recent_paper_needs_someone_to_vouch_for_it():
    weak = PaperRecord(title="x", citation_count=2, publication_date="2026-03-01")
    assert recent_evidence(cand(weak), TODAY) is None
    assert recent_evidence(cand(weak, ("web",)), TODAY)  # a reading list recommends it
    fast = PaperRecord(title="x", citation_count=40, publication_date="2026-03-01")
    assert recent_evidence(cand(fast), TODAY)  # cited quickly for its age
    accepted = PaperRecord(title="x", citation_count=1, publication_date="2026-09-01", venue="ICLR")
    assert recent_evidence(cand(accepted), TODAY)


# ---- the recent-paper bar: boundaries --------------------------------------------------------------
def test_the_citation_rate_bar_is_inclusive_at_exactly_recent_rate():
    # published today: the age floor is one month, so the rate is citations × 12 per year
    at_bar = PaperRecord(title="x", citation_count=int(RECENT_RATE / 12), publication_date=TODAY.isoformat())
    below = PaperRecord(
        title="x", citation_count=int(RECENT_RATE / 12) - 1, publication_date=TODAY.isoformat()
    )
    assert cites_per_year(cand(at_bar), TODAY) == RECENT_RATE
    assert recent_evidence(cand(at_bar), TODAY)
    assert recent_evidence(cand(below), TODAY) is None


def test_the_rate_uses_the_paper_age():
    # the same 12 citations: enough at ~5 months old, not at ~11 months old
    young = PaperRecord(title="x", citation_count=12, publication_date="2026-07-12")
    old = PaperRecord(title="x", citation_count=12, publication_date="2026-01-12")
    assert recent_evidence(cand(young), TODAY) and recent_evidence(cand(old), TODAY) is None


@pytest.mark.parametrize(
    ("pub_date", "year", "months"),
    [
        (None, 2026, (TODAY - date(2026, 7, 1)).days / 30.44),  # no date: mid-year of its year
        ("2026-13-45", 2026, (TODAY - date(2026, 7, 1)).days / 30.44),  # an unparseable date: the same
        ("2026", 2026, (TODAY - date(2026, 7, 1)).days / 30.44),  # a bare year
        (None, None, (TODAY - date(TODAY.year, 7, 1)).days / 30.44),  # nothing at all: this year
    ],
)
def test_a_missing_or_broken_publication_date_falls_back_to_mid_year(pub_date, year, months):
    rec = PaperRecord(title="x", year=year, citation_count=10, publication_date=pub_date)
    assert months_since(cand(rec), TODAY) == pytest.approx(months)
    assert cites_per_year(cand(rec), TODAY) == pytest.approx(10 / (months / 12))


@pytest.mark.parametrize(
    ("venue", "expected"),
    [
        ("Nature", "Nature"),
        ("Nature Machine Intelligence", "Nature"),
        ("Nature Communications", None),
        ("Scientific Reports", None),
        ("Science", "Science"),
        ("Science Advances", None),
        ("Science Robotics", "Science Robotics"),
        ("Robotics: Science and Systems XIX", "RSS"),
        ("Journal of the Royal Statistical Society Series B (JRSS-B)", None),
        ("Proceedings of the RSS conference", "RSS"),
        ("IEEE Transactions on Robotics", "T-RO"),
        ("IEEE Robotics and Automation Letters", "RA-L"),
        ("Neural Computation", None),
        ("NeurIPS 2024 Workshop", "NeurIPS"),
        ("  Nature ", "Nature"),  # whitespace around an exact-match name
        ("", None),
    ],
)
def test_top_venue_boundaries(venue, expected):
    assert top_venue(PaperRecord(title="x", venue=venue)) == expected


@pytest.mark.parametrize(
    "venue",
    ["Annual Meeting of the Rural Sociological Society (RSS)", "Workshop on RSS Feeds and Syndication"],
)
def test_rss_is_not_matched_outside_robotics(venue):
    assert top_venue(PaperRecord(title="x", venue=venue)) is None


# ---- surveys: what an abstract says about itself --------------------------------------------------
@pytest.mark.parametrize(
    "abstract",
    [
        "In this survey we organise deep detectors into one-stage and two-stage families.",
        "This article provides a comprehensive review of reinforcement learning for robots.",
        "We review recent advances in diffusion models and outline open problems.",
        "A systematic survey of graph neural networks for chemistry.",
    ],
)
def test_a_survey_like_abstract_sends_the_paper_to_the_check_without_deciding(abstract):
    rec = PaperRecord(title="Deep things", abstract=abstract)
    assert not is_survey(rec) and "abstract opens" in (flagged(rec) or "")


@pytest.mark.parametrize(
    "abstract",
    [
        "We propose a new detector. Section 2 reviews related work and Section 3 presents the method.",
        "We introduce RoboNet. Unlike prior work, which we briefly review, our method needs no labels.",
        "Our approach outperforms the state of the art on COCO while running in real time.",
        "x" * 400 + " In this survey we compare methods.",  # beyond the opening: not how it describes itself
    ],
)
def test_a_primary_paper_that_mentions_related_work_is_not_even_sent_to_the_check(abstract):
    rec = PaperRecord(title="Fast detection", abstract=abstract)
    assert not is_survey(rec) and flagged(rec) is None


def test_a_primary_paper_that_reviews_existing_methods_in_passing_is_not_a_survey():
    rec = PaperRecord(
        title="Anchor-free detection",
        abstract="We propose an anchor-free detector. We review existing anchor-based methods and show "
        "where they fail, then introduce a centre-ness branch that fixes it.",
    )
    assert not is_survey(rec) and flagged(rec) is None
