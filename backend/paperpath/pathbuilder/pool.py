"""In-memory candidate pool shared by the pipeline steps (persisted by builder.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import networkx as nx
import numpy as np

from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.source import key_of


def rec_ids(rec: PaperRecord, key: str | None = None) -> set[str]:
    """Every id a record goes by, in one key space: S2 and OpenAlex ids as they are, "doi:…", "arxiv:…"."""
    out = {x for x in (rec.s2_id, rec.openalex_id, key) if x}
    if rec.doi:
        out.add(f"doi:{rec.doi.lower()}")
    if rec.arxiv_id:
        out.add(f"arxiv:{rec.arxiv_id}")
    return out


def row_ids(r: dict[str, Any]) -> set[str]:
    """The same ids for a `papers` row (s2_id, openalex_id, doi, arxiv_id)."""
    rec = PaperRecord(
        title=r.get("title") or "", s2_id=r.get("s2_id"), openalex_id=r.get("openalex_id"),
        doi=r.get("doi"), arxiv_id=r.get("arxiv_id"),
    )  # fmt: skip
    return rec_ids(rec)


def matches(rec: PaperRecord, key: str | None, ids: set[str], titles: set[str]) -> bool:
    """`rec` is one of the papers in `ids`/`titles`: by any id, or by its normalised title (the same paper
    found under another id). The one rule for "already read" and "skipped" (M8, M18)."""
    return bool(rec_ids(rec, key) & ids) or bool(rec.title and rec.title_norm in titles)


@dataclass
class Match:
    """A set of papers to recognise: their ids (rec_ids form), titles (title_norm) and pool keys."""

    ids: set[str] = field(default_factory=set)
    titles: set[str] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)  # restored from a saved draft (keys are paper ids there)

    def hit(self, rec: PaperRecord, key: str | None = None) -> bool:
        return bool(key and key in self.keys) or matches(rec, key, self.ids, self.titles)


@dataclass
class Skip:
    """What an expansion never picks (M18 §18.2.8): the seed paper, the parent path's papers, the papers the
    learner has read. Skipped papers still bridge to hop 2; they are just never picked."""

    seed: Match = field(default_factory=Match)
    parent: Match = field(default_factory=Match)
    read: Match = field(default_factory=Match)
    parent_title: str = ""
    parent_gone: bool = False  # the parent path was deleted: only the seed and read papers are skipped

    def why(self, rec: PaperRecord, key: str | None = None) -> str | None:
        """ "seed" | "parent" | "read" | None (pickable as far as skipping goes)."""
        if self.seed.hit(rec, key):
            return "seed"
        if self.parent.hit(rec, key):
            return "parent"
        if self.read.hit(rec, key):
            return "read"
        return None


@dataclass
class Candidate:
    rec: PaperRecord
    origin: set[str] = field(
        default_factory=set
    )  # seed | landmark | chosen (by you) | web | backward1 | backward2 | forward | recent | survey
    vec: np.ndarray | None = None
    db_id: int | None = None
    scores: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    reason: str = ""
    fixed_key: str | None = None  # set when rebuilt from the database (keyed by paper id)

    @property
    def key(self) -> str:
        if self.fixed_key:
            return self.fixed_key
        k = key_of(self.rec)
        assert k, "pool candidates need an S2 or OpenAlex id"
        return k


@dataclass
class Pool:
    cands: dict[str, Candidate] = field(default_factory=dict)
    anchors: list[str] = field(default_factory=list)  # pool keys of the landmarks / chosen papers
    seeds: list[str] = field(default_factory=list)
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)  # citing → cited, pool-induced
    log: list[str] = field(default_factory=list)
    # duplicate works (a preprint and its proceedings version) map to the key that was kept
    alias: dict[str, str] = field(default_factory=dict)
    by_title: dict[str, str] = field(default_factory=dict)
    # local (non-SPECTER2) vectors bunch their cosines near the top: rescale them per pool (score/select)
    calibrate: bool = False
    companions: set[str] = field(default_factory=set)  # in-depth surveys kept as optional overviews
    # the survey check's answer for papers it read: key -> it is a survey. Unread papers go by the rules.
    survey_verdict: dict[str, bool] = field(default_factory=dict)
    # topic shape (select/order): the method a story is about, and each candidate's closest subtopic
    focus: str | None = None
    family: dict[str, int] = field(default_factory=dict)
    # papers the learner has already read (M8): never picked, the path builds onward from them. Matched by
    # id (S2 or OpenAlex) or title, so they count even when the scholar finds them under another id.
    known_ids: set[str] = field(default_factory=set)
    known_titles: set[str] = field(default_factory=set)
    known_keys: set[str] = field(
        default_factory=set
    )  # restored from a saved draft (keys are paper ids there)
    # M18: an expansion from one paper toward a direction. Only the lineage's direction matches are on topic
    # (`direction_hits`), and the seed and the parent path's papers are never picked (`skip`).
    mode: str = "topic"  # "topic" | "expand"
    direction_hits: set[str] = field(default_factory=set)
    seed_key: str | None = None
    skip: Skip = field(default_factory=Skip)

    def _matches(self, k: str, ids: set[str], titles: set[str]) -> bool:
        c = self.cands.get(k)
        if c is None:
            return k in ids
        return matches(c.rec, k, ids, titles)

    def is_known(self, k: str) -> bool:
        if k in self.known_keys:
            return True
        if not (self.known_ids or self.known_titles):
            return False
        return self._matches(k, self.known_ids, self.known_titles)

    def is_skipped(self, k: str) -> bool:
        """The seed or a paper on the parent path (an expansion; read papers are `is_known`)."""
        if self.mode != "expand":
            return False
        if k == self.seed_key:
            return True
        c = self.cands.get(k)
        rec = c.rec if c is not None else PaperRecord(title="")
        return self.skip.why(rec, k) in ("seed", "parent")

    def is_survey(self, k: str) -> bool:
        from paperpath.pathbuilder.surveys import is_survey

        return self.survey_verdict[k] if k in self.survey_verdict else is_survey(self.cands[k].rec)

    def order_meta(self, k: str) -> dict[str, Any]:
        """What ordering needs about `k` beyond its scores, saved with the draft (candidate_pool.order_json)."""
        m: dict[str, Any] = {}
        if k in self.family:
            m["family"] = self.family[k]
        if k == self.focus:
            m["focus"] = True
        if k in self.survey_verdict:
            m["survey"] = self.survey_verdict[k]
        if k in self.companions:
            m["companion"] = True
        if self.is_known(k):
            m["known"] = True
        if k in self.direction_hits:
            m["hit"] = True
        if k == self.seed_key:
            m["seed"] = True
        elif self.is_skipped(k):
            m["skip"] = True
        # the citations this build used, as paper ids. The shared citations table is the union of every
        # build's, so a draft reading it would order with links this build never had (seen live: a reload
        # found a chain the build didn't, and gave 5 stages for the build's 4)
        m["cites"] = sorted(
            {self.cands[r].db_id for r in self.graph.successors(k) if self.cands[r].db_id}
            if k in self.graph
            else set()
        )
        return m

    def restore_meta(self, k: str, m: dict[str, Any]) -> None:
        if isinstance(m.get("family"), int):
            self.family[k] = m["family"]
        if m.get("focus"):
            self.focus = k
        if isinstance(m.get("survey"), bool):
            self.survey_verdict[k] = m["survey"]
        if m.get("companion"):
            self.companions.add(k)
        if m.get("known"):
            self.known_keys.add(k)
        if m.get("hit"):
            self.direction_hits.add(k)
        if m.get("seed"):
            self.seed_key = k
            self.skip.seed.keys.add(k)
        if m.get("skip"):
            self.skip.parent.keys.add(k)

    def left_out(self, k: str) -> bool:
        """Never picked automatically (still in the pool, and addable by hand): surveys and theses."""
        from paperpath.pathbuilder.surveys import is_thesis

        return self.is_survey(k) or is_thesis(self.cands[k].rec)

    def canon(self, k: str) -> str:
        return self.alias.get(k, k)

    def add(self, rec: PaperRecord, origin: str) -> Candidate | None:
        k = key_of(rec)
        if not k or not rec.title:
            return None
        k = self.canon(k)
        same = self.by_title.get(rec.title_norm)
        if same is not None and same != k and same in self.cands:
            self.alias[k] = same  # the same paper under another id: merge into the one we have
            self._merge(self.cands[same], rec)
            k = same
        c = self.cands.get(k)
        if c is None:
            c = self.cands[k] = Candidate(rec)
            self.by_title.setdefault(rec.title_norm, k)
        else:  # keep the richer record
            if rec.embedding and not c.rec.embedding:
                c.rec.embedding = rec.embedding
            if rec.references and not c.rec.references:
                c.rec.references = rec.references
        c.origin.add(origin)
        if c.rec.embedding and c.vec is None:
            c.vec = np.asarray(c.rec.embedding, dtype=float)
        return c

    @staticmethod
    def _merge(c: Candidate, rec: PaperRecord) -> None:
        """Keep the earliest year (the original, not a reprint) and the larger citation count."""
        r = c.rec
        if rec.year and (not r.year or rec.year < r.year):
            r.year, r.publication_date = rec.year, rec.publication_date
        if (rec.citation_count or 0) > (r.citation_count or 0):
            r.citation_count = rec.citation_count
        r.arxiv_id = r.arxiv_id or rec.arxiv_id
        r.doi = r.doi or rec.doi
        r.abstract = r.abstract or rec.abstract
        r.references = list(dict.fromkeys([*r.references, *rec.references]))

    def build_graph(self) -> None:
        g = nx.DiGraph()
        g.add_nodes_from(self.cands)
        for k, c in self.cands.items():
            for ref in c.rec.references:
                ref = self.canon(ref)
                if ref in self.cands and ref != k:
                    g.add_edge(k, ref)
        self.graph = g
