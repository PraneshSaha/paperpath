"""Expanding from one paper toward a direction (docs/phases/M18.md §18.2.4–18.2.8).

An expansion picks only papers in the seed paper's forward citation lineage: papers that cite it (hop 1) or
cite a paper that does (hop 2), and that OpenAlex matches to the direction (a full-text search inside a
`cites:` filter, or the picked topic's `primary_topic.id`). One walk, `lineage_hits`, serves the drawer's
preview, the POST check and the build's expand step; only the budget differs. One record rule, `can_pick`,
decides what counts and what the build may pick, so the count and the build agree.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from paperpath.ingest.openalex import TOPIC_TTL_S
from paperpath.ingest.records import PaperRecord, title_norm
from paperpath.pathbuilder.pool import Match, Pool, Skip, rec_ids, row_ids
from paperpath.pathbuilder.source import Scholar

LINEAGE_MIN = 2  # select's own minimum: a one-paper path can't be ordered
LINEAGE_TTL_S = TOPIC_TTL_S  # a citing list grows: lineage answers are at most a day old
PAGE = 50
HOP2_BATCH = 50
DEADLINE_S = 10.0  # the preview and the POST check: past this, the path is built unchecked
READ_MAX = 500


@dataclass(frozen=True)
class Budget:
    """How far a walk goes: hop-1 pages of 50, how many most-cited direct citers bridge to hop 2, and the
    number of new papers that ends it early (None: never)."""

    hop1_pages: int
    bridges: int
    stop_at: int | None


POST = Budget(1, 50, LINEAGE_MIN)
BUILD = Budget(4, 100, None)


def preview_budget(total: int) -> Budget:
    return Budget(1, 50, total)


@dataclass
class LineageHits:
    hop1: dict[str, PaperRecord] = field(default_factory=dict)  # OpenAlex id → record
    hop2: dict[str, PaperRecord] = field(default_factory=dict)
    new: int = 0  # records `can_pick` accepts
    read: int = 0
    on_parent: int = 0
    complete: bool = True  # False: the walk stopped at its budget, so there may be more
    bridges: int = 0  # how many papers hop 2 searched through

    def all(self) -> dict[str, tuple[PaperRecord, str]]:
        return {
            **{k: (r, "hop2") for k, r in self.hop2.items()},
            **{k: (r, "hop1") for k, r in self.hop1.items()},
        }


def can_pick(rec: PaperRecord, skip: Skip, *, key: str | None = None, survey: bool | None = None) -> bool:
    """The one record rule for an expansion: not the seed, not on the parent path, not read, and not a survey
    or thesis (by the record rules, or the survey check's verdict when the build has one)."""
    from paperpath.pathbuilder.surveys import is_survey, is_thesis

    if skip.why(rec, key) is not None:
        return False
    return not (is_survey(rec) if survey is None else survey) and not is_thesis(rec)


# ---- what is skipped ------------------------------------------------------------------------------------
_PAPER_COLS = ("id", "title", "s2_id", "openalex_id", "doi", "arxiv_id")


def _match(c: sqlite3.Connection, ids: Iterable[int]) -> Match:
    ids = list(dict.fromkeys(ids))
    m = Match()
    if not ids:
        return m
    for r in c.execute(
        f"SELECT {', '.join(_PAPER_COLS)} FROM papers WHERE id IN ({','.join('?' * len(ids))})", ids
    ):
        row = dict(zip(_PAPER_COLS, r, strict=True))
        m.ids |= row_ids(row)
        if row["title"]:
            m.titles.add(title_norm(row["title"]))
    return m


def read_papers(c: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every paper the learner has read: on any path (archived ones too) or finished in the library. Most
    recently read first, at most 500 (an expansion's `known_ids`)."""
    from paperpath.services.carry import known_papers

    every = [r[0] for r in c.execute("SELECT id FROM paths")]
    return known_papers(c, every, library=True)[:READ_MAX]


def skip_sets(
    c: sqlite3.Connection, parent_id: str | None, seed_id: int | None, *, keep: Iterable[int] = ()
) -> Skip:
    """What an expansion of `parent_id` from `seed_id` skips, derived (never stored): the seed, the parent's
    papers, the papers read anywhere (minus `keep`: read papers the learner added back by hand). The build
    and the preflight both call this, so they skip the same papers."""
    kept = set(keep)
    parent = c.execute("SELECT title FROM paths WHERE id = ?", (parent_id,)).fetchone() if parent_id else None
    on_parent = (
        [r[0] for r in c.execute("SELECT paper_id FROM path_nodes WHERE path_id = ?", (parent_id,))]
        if parent
        else []
    )
    return Skip(
        seed=_match(c, [seed_id] if seed_id else []),
        parent=_match(c, [i for i in on_parent if i != seed_id]),
        read=_match(c, [k["paper_id"] for k in read_papers(c) if k["paper_id"] not in kept]),
        parent_title=parent[0] if parent else "",
        parent_gone=bool(parent_id) and parent is None,
    )


def seed_record(c: sqlite3.Connection, paper_id: int) -> PaperRecord | None:
    r = c.execute(
        "SELECT title, year, s2_id, openalex_id, doi, arxiv_id, abstract FROM papers WHERE id = ?",
        (paper_id,),
    ).fetchone()
    if r is None:
        return None
    return PaperRecord(
        title=r[0] or "", year=r[1], s2_id=r[2], openalex_id=r[3], doi=r[4], arxiv_id=r[5], abstract=r[6]
    )


def _clip(t: str, n: int) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def seed_short(seed_title: str, seed_abstract: str | None) -> str:
    """The seed's short name, as an expansion's title starts ("CPC"), at most 40 characters."""
    from paperpath.services.speed import short_name

    return _clip(short_name(seed_title, seed_abstract), 40)


def title_for(seed_title: str, seed_abstract: str | None, direction: str) -> str:
    """The expansion's title, "CPC → cross-embodiment transfer": the seed's short name and the direction (≤ 60)."""
    return f"{seed_short(seed_title, seed_abstract)} → {_clip(direction, 60)}"


# ---- the walk -------------------------------------------------------------------------------------------
async def lineage_hits(
    scholar: Scholar,
    seed: PaperRecord,
    direction: str,
    topic_id: str | None,
    skip: Skip,
    budget: Budget,
    *,
    deadline: float | None = None,
) -> LineageHits:
    """Walk the seed's citation lineage toward the direction: hop 1 (`cites:seed` + the match), the most-cited
    direct citers plus every hop-1 match as bridges, then hop 2 (`cites:bridges` + the match) in batches.
    Lean records only, never embedded. Every budget asks the same first pages, so a later walk reuses an
    earlier one's cached answers. `deadline` (seconds) ends the whole walk with TimeoutError."""
    if deadline is not None:
        return await asyncio.wait_for(
            lineage_hits(scholar, seed, direction, topic_id, skip, budget), timeout=deadline
        )
    match: dict[str, Any] = {"topic": topic_id} if topic_id else {"search": direction}
    out = LineageHits()
    seen: set[str] = set()

    def take(recs: list[PaperRecord], into: dict[str, PaperRecord]) -> None:
        for r in recs:
            k = r.openalex_id
            if not k or not r.title or k in seen or skip.why(r) == "seed":
                continue
            seen.add(k)
            into[k] = r
            why = skip.why(r)
            if why == "parent":
                out.on_parent += 1
            elif why == "read":
                out.read += 1
            elif can_pick(r, skip):
                out.new += 1

    def enough() -> bool:
        return budget.stop_at is not None and out.new >= budget.stop_at

    page = 1
    while True:  # hop 1
        got = await scholar.citing_where(
            [seed], fields="lean", limit=PAGE, page=page, ttl_s=LINEAGE_TTL_S, **match
        )
        take(got, out.hop1)
        if enough():
            out.complete = False
            return out
        if len(got) < PAGE:
            break
        if page >= budget.hop1_pages:
            out.complete = False
            break
        page += 1
    citers = await scholar.citing_where([seed], fields="id", limit=budget.bridges, ttl_s=LINEAGE_TTL_S)
    bridges = list(dict.fromkeys([*(r.openalex_id for r in citers if r.openalex_id), *out.hop1]))
    out.bridges = len(bridges)
    for i in range(0, len(bridges), HOP2_BATCH):  # hop 2
        batch = [PaperRecord(title="", openalex_id=b) for b in bridges[i : i + HOP2_BATCH]]
        got = await scholar.citing_where(batch, fields="lean", limit=PAGE, ttl_s=LINEAGE_TTL_S, **match)
        take(got, out.hop2)
        if enough():
            out.complete = False
            return out
        if len(got) >= PAGE:
            out.complete = False  # that batch had more than one page of matches
    return out


async def direction_centre(scholar: Scholar, direction: str, core_query: str) -> np.ndarray | None:
    """Relevance to the direction: the mean of the direction's and the topic step's query vectors."""
    vecs = [np.asarray(v, dtype=float) for v in await scholar.text_vectors([direction, core_query]) if v]
    return np.mean(vecs, axis=0) if vecs else None


async def expand_lineage(
    scholar: Scholar,
    pool: Pool,
    seed: PaperRecord,
    direction: str,
    topic_id: str | None,
    *,
    centre: np.ndarray | None,
) -> LineageHits:
    """Step 4 in expand mode: the build's walk, its hits re-fetched in full (embedded) and added with origin
    hop1/hop2, their keys in `pool.direction_hits`, then the cap by the direction. Nothing else is fetched."""
    from paperpath.pathbuilder.expand import cap
    from paperpath.pathbuilder.source import s2_keys

    hits = await lineage_hits(scholar, seed, direction, topic_id, pool.skip, BUILD)
    found = hits.all()
    # each hit's hop, by every id it goes by (an S2 build gets its records back under S2 ids)
    hop_of: dict[str, str] = {}
    for r, which in found.values():
        for x in (*rec_ids(r), r.title_norm):
            hop_of.setdefault(x, which)
    recs = [r for r, _ in found.values()]
    full = await scholar.fetch(s2_keys(recs) if scholar.name == "s2" else list(found))

    def hop(rec: PaperRecord) -> str | None:
        return next((hop_of[x] for x in (*rec_ids(rec), rec.title_norm) if x in hop_of), None)

    for rec in full:
        h = hop(rec)
        if h is None:
            continue
        cand = pool.add(rec, h)
        if cand is not None:
            pool.direction_hits.add(cand.key)
    cap(pool, centre=centre)
    pool.direction_hits &= set(pool.cands)
    pool.build_graph()
    return hits


__all__ = [
    "BUILD",
    "DEADLINE_S",
    "LINEAGE_MIN",
    "POST",
    "Budget",
    "LineageHits",
    "can_pick",
    "expand_lineage",
    "lineage_hits",
    "preview_budget",
    "read_papers",
    "skip_sets",
]
