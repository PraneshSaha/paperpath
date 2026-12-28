"""M18 lineage walk, citing query and dev world (docs/phases/M18.md §18.2.5, §18.4, §18.5, §18.7)."""

from __future__ import annotations

import pytest

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder import devworld, lineage
from paperpath.pathbuilder.pool import Match, Skip

A4 = PaperRecord(title=devworld.WORLD["A4"][0], openalex_id="W9A4")


class Recording(devworld.SyntheticOpenAlex):
    """The dev world, remembering every request's parameters and keyword arguments."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[dict, dict]] = []

    async def get_json(self, url, params=None, **kw):
        self.calls.append((dict(params or {}), kw))
        return await super().get_json(url, params, **kw)


class CountingEmbedder:
    def __init__(self) -> None:
        from paperpath.ingest.embed import FakeEmbedder

        self.inner, self.n = FakeEmbedder(), 0

    def embed(self, texts):
        self.n += len(texts)
        return self.inner.embed(texts)


def scholar(http=None, emb=None):
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder.source import OpenAlexScholar

    http = http or Recording()
    return OpenAlexScholar(OpenAlex(http), emb or CountingEmbedder()), http  # type: ignore[arg-type]


def keys(recs) -> set[str]:
    return {r.openalex_id.removeprefix("W9") for r in recs}


async def test_post_walk_stops_after_the_first_page_and_never_embeds():
    emb = CountingEmbedder()
    s, http = scholar(emb=emb)
    hits = await lineage.lineage_hits(s, A4, "robotic grasping", None, Skip(), lineage.POST)
    assert hits.new >= lineage.LINEAGE_MIN and not hits.complete
    assert len(http.calls) == 1, "hop 1 page 1 had two new papers: nothing more was asked"
    assert emb.n == 0, "the walk never embeds"
    assert all(kw.get("ttl_s") == 86400 for _, kw in http.calls), "a citing list grows: 1-day TTL"


async def test_preview_then_post_asks_nothing_new_and_bridges_ask_for_ids_only():
    s, http = scholar()
    pre = await lineage.lineage_hits(s, A4, "robotic grasping", None, Skip(), lineage.preview_budget(22))
    asked = [p for p, _ in http.calls]
    assert keys(pre.hop1.values()) == {"G1", "G2", "G3"} and keys(pre.hop2.values()) == {"G4", "G5", "G7"}
    assert pre.complete and pre.new == 6
    bridges = [p for p in asked if p.get("select") == "id"]
    assert len(bridges) == 1 and "search" not in bridges[0]
    assert all(p["select"] == devworld_lean() for p in asked if p.get("select") != "id")
    n = len(http.calls)
    await lineage.lineage_hits(s, A4, "robotic grasping", None, Skip(), lineage.POST)
    assert all(p in asked for p, _ in http.calls[n:]), "the POST check repeats the preview's requests: cached"


def devworld_lean() -> str:
    from paperpath.ingest.openalex import LEAN_SELECT

    return LEAN_SELECT


async def test_skipped_papers_count_apart_and_still_bridge():
    s, _http = scholar()
    skip = Skip(read=Match(ids={"W9G2"}), parent=Match(ids={"W9G1"}))
    hits = await lineage.lineage_hits(s, A4, "robotic grasping", None, skip, lineage.preview_budget(22))
    assert (hits.new, hits.read, hits.on_parent) == (4, 1, 1)
    assert "W9G5" in hits.hop2 and "W9G4" in hits.hop2, "G5 cites only G2 (read), G4 only G1 (on the parent)"
    assert not lineage.can_pick(hits.hop1["W9G2"], skip) and lineage.can_pick(hits.hop2["W9G5"], skip)


async def test_a_topic_filter_matches_without_the_words():
    s, http = scholar()
    hits = await lineage.lineage_hits(
        s, A4, "learned manipulation", "T9201", Skip(), lineage.preview_budget(22)
    )
    assert hits.new == 6
    assert all(
        "primary_topic.id:T9201" in p["filter"] and "search" not in p
        for p, _ in http.calls
        if p.get("select") != "id"
    )


async def test_citing_where_chunks_at_fifty_ids():
    s, http = scholar()
    recs = [PaperRecord(title="", openalex_id=f"W{i}") for i in range(120)]
    await s.citing_where(recs, fields="lean", limit=10)
    assert [p["filter"].count("|") + 1 for p, _ in http.calls] == [50, 50, 20]


async def test_group_topics_keys_come_back_short():
    from paperpath.ingest.openalex import OpenAlex

    total, topics = await OpenAlex(devworld.SyntheticOpenAlex()).group_topics("W9A4", 6)  # type: ignore[arg-type]
    assert total > 0 and topics and all(t["id"].startswith("T") and "/" not in t["id"] for t in topics)
    assert [t["count"] for t in topics] == sorted((t["count"] for t in topics), reverse=True)


def test_openalex_citing_is_gone():
    from paperpath.ingest.openalex import OpenAlex

    assert not hasattr(OpenAlex, "citing")
    with pytest.raises(ImportError):
        from paperpath.ingest.openalex import citing  # type: ignore[attr-defined]  # noqa: F401


async def test_dev_world_hides_the_lineage_from_plain_queries():
    dev = devworld.SyntheticOpenAlex()
    from paperpath.pathbuilder.source import SCHOLAR_SELECT

    plain = await dev.get_json("x/works", {"filter": "cites:W9A4", "select": SCHOLAR_SELECT, "per-page": 200})
    assert not {w["id"].rsplit("W9", 1)[1] for w in plain["results"]} & set(devworld.LINEAGE)
    ids = await dev.get_json("x/works", {"filter": "cites:W9A4", "select": "id", "per-page": 200})
    assert set(ids["results"][0]) == {"id"} and {w["id"].rsplit("W9", 1)[1] for w in ids["results"]} & set(
        devworld.LINEAGE
    )
    every = await dev.get_json("x/works", {"filter": "cites:W9A4", "search": "robotic grasping"})
    one = await dev.get_json("x/works", {"filter": "cites:W9A4", "search": "robotic traffic"})
    assert len(every["results"]) == 3 and one["results"] == [], "a search inside a filter needs every word"
    groups = await dev.get_json("x/works", {"filter": "cites:W9A4", "group_by": "primary_topic.id"})
    assert groups["group_by"][0]["key"].startswith("https://openalex.org/T")


def test_built_from_is_one_phrase_per_kind():
    from paperpath.services.paths import built_from

    phrases = [
        built_from("topic", {"topic": "x"}),
        built_from("topic", {"topic": "x", "parents": [{}, {}]}),
        built_from("papers", {"paper_ids": [1]}),
        built_from("folder", {"folder": "/f"}),
        built_from("expand", {"direction": "y"}),
    ]
    assert all(p.split()[0] in ("built", "expanded") for p in phrases) and len(set(phrases)) == 5


def test_title_is_the_short_name_and_the_direction():
    t = lineage.title_for("Representation Learning with Contrastive Predictive Coding (CPC)", None, "x" * 90)
    head, tail = t.split(" → ")
    assert head == "CPC" and len(tail) <= 60
