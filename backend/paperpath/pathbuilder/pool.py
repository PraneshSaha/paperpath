"""In-memory candidate pool shared by the pipeline steps (persisted by builder.py)."""

from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
import numpy as np

from paperpath.ingest.records import PaperRecord


@dataclass
class Candidate:
    rec: PaperRecord
    origin: set[str] = field(
        default_factory=set
    )  # seed | landmark | backward1 | backward2 | forward | recent | survey
    vec: np.ndarray | None = None
    db_id: int | None = None
    scores: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    reason: str = ""

    @property
    def key(self) -> str:
        assert self.rec.s2_id, "pool candidates are keyed by S2 id"
        return self.rec.s2_id


@dataclass
class Pool:
    cands: dict[str, Candidate] = field(default_factory=dict)
    anchors: list[str] = field(default_factory=list)  # landmark S2 ids, user-visible anchors
    seeds: list[str] = field(default_factory=list)
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)  # citing → cited, pool-induced
    log: list[str] = field(default_factory=list)

    def add(self, rec: PaperRecord, origin: str) -> Candidate | None:
        if not rec.s2_id or not rec.title:
            return None
        c = self.cands.get(rec.s2_id)
        if c is None:
            c = self.cands[rec.s2_id] = Candidate(rec)
        else:  # keep the richer record
            if rec.embedding and not c.rec.embedding:
                c.rec.embedding = rec.embedding
            if rec.references and not c.rec.references:
                c.rec.references = rec.references
        c.origin.add(origin)
        if c.rec.embedding and c.vec is None:
            c.vec = np.asarray(c.rec.embedding, dtype=float)
        return c

    def build_graph(self) -> None:
        g = nx.DiGraph()
        g.add_nodes_from(self.cands)
        for k, c in self.cands.items():
            for ref in c.rec.references:
                if ref in self.cands and ref != k:
                    g.add_edge(k, ref)
        self.graph = g
