"""Rules behind which papers get picked: survey detection, top venues, the recent-paper bar."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.recent import recent_evidence, top_venue
from paperpath.pathbuilder.surveys import is_survey

TODAY = date(2026, 12, 12)


def cand(rec: PaperRecord, origin: tuple[str, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(rec=rec, origin=set(origin))


def test_a_survey_is_recognised_from_its_abstract_when_the_title_hides_it():
    hidden = PaperRecord(
        title="Deep RL for robot control", abstract="This paper reviews recent progress in deep RL."
    )
    primary = PaperRecord(
        title="Deep RL for robot control", abstract="We propose a new off-policy algorithm."
    )
    assert is_survey(hidden) and not is_survey(primary)
    assert is_survey(
        PaperRecord(title="Deep Reinforcement Learning for Robotic Manipulation-The state of the art")
    )
    assert not is_survey(PaperRecord(title="Scaling policies achieves state-of-the-art grasping"))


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
