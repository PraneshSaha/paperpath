"""Find answers (docs/phases/M12.md): papers that may already answer a question.

Where it looks: the works citing the question's source and linked papers (its follow-ups, both the
published and the arXiv version of each), newest first and most cited, and a topic search on the
question's key terms when there's nothing to follow or too little. Always OpenAlex, with local vectors.

How it ranks: similarity on this computer narrows them to 25 (a few without an abstract kept on purpose),
then one AI call says which may answer, why, and quotes a sentence. A quote is kept only when it is a span
of the abstract the model saw, and what's shown is the abstract's own words. No provider, or a failed call:
ranked by similarity alone.

What it never does: say a paper answers the question (a finding does), link a paper to the question (Record
answer does), or run again by itself. Searches run as an asyncio task per question, never the job queue.

answers.changed {item_id, status, stage?}: started, each stage, done, failed, a candidate dismissed or read.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from paperpath.ingest.records import PaperRecord

log = logging.getLogger(__name__)

MAX_SEEDS = 3
PAGE = 200  # each of the two follow-up pages a seed gets (newest, most cited)
WIDER_N = 50
MIN_FOLLOW_UPS = 5  # fewer than this after filtering: the topic search runs too
KEEP_WITH_ABSTRACT, KEEP_WITHOUT = 20, 5
ABSTRACT_CHARS = 1200
WHY_WORDS = 30
QUOTE_WORDS, QUOTE_CHARS = 6, 300
TERMS_MAX, TERMS_CHARS = 8, 300
AGAIN_TTL_S = 86400  # Search again: OpenAlex answers at most a day old
LIKELY = ("may_answer", "related", "unlikely")
ORDER = {"may_answer": 0, "related": 1, None: 2, "unlikely": 3}


class AnswerError(Exception):
    def __init__(self, msg: str, status: int = 400) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- text rules (pure) --------------------------------------------------------------------------------
_FOLD = {"‘": "'", "’": "'", "‚": "'", "“": '"', "”": '"', "„": '"', "‐": "-", "‑": "-", "‒": "-", "–": "-",
         "—": "-", "―": "-", "−": "-"}  # fmt: skip


_HYPHEN_BREAK = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\n\s*(?=[^\W\d_])")


def fold(text: str) -> tuple[str, list[int]]:
    """`text` normalised for matching (NFKC, casefold, quotes and dashes folded, whitespace collapsed, a word
    hyphenated across a line break joined: "meth-\nod" → "method"), with the index in `text` of every
    character of the result."""
    out: list[str] = []
    idx: list[int] = []
    skip = {i for m in _HYPHEN_BREAK.finditer(text) for i in range(m.start(), m.end())}
    for i, ch in enumerate(text):
        if i in skip:
            continue
        for c in unicodedata.normalize("NFKC", ch).casefold():
            c = _FOLD.get(c, c)
            if c.isspace():
                if not out or out[-1] == " ":
                    continue
                c = " "
            out.append(c)
            idx.append(i)
    while out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), idx


def verified_span(quote: str, seen: str | None) -> str | None:
    """The span of `seen` (the abstract text the model was given) that `quote` matches after folding, or None:
    too short or long, a tag in it, or not in the abstract. The span is what's shown, never the model's string."""
    if not seen or not quote or "<" in quote or ">" in quote:
        return None
    q, _ = fold(quote.strip().strip("\"'“”"))
    if len(q.split()) < QUOTE_WORDS or len(q) > QUOTE_CHARS:
        return None
    hay, idx = fold(seen)
    at = hay.find(q)
    if at < 0:
        return None
    return seen[idx[at] : idx[at + len(q) - 1] + 1]


_STOP = set(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "for",
        "with",
        "from",
        "into",
        "onto",
        "over",
        "under",
        "about",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "do",
        "does",
        "did",
        "done",
        "have",
        "has",
        "had",
        "having",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "than",
        "then",
        "so",
        "if",
        "not",
        "no",
        "yes",
        "still",
        "also",
        "only",
        "just",
        "more",
        "most",
        "less",
        "least",
        "very",
        "much",
        "many",
        "some",
        "any",
        "each",
        "every",
        "other",
        "such",
        "own",
        "same",
        "our",
        "your",
        "their",
        "his",
        "her",
        "we",
        "you",
        "they",
        "i",
        "me",
        "my",
        "us",
        "them",
        "paper",
        "papers",
        "work",
        "works",
        "approach",
        "method",
        "methods",
        "results",
        "show",
        "shows",
        "using",
        "use",
        "used",
        "based",
        "via",
        "new",
        "does",
        "help",
        "really",
    ]
)


def key_terms(text: str) -> str:
    """The topic search's query: the question's distinctive words, stop words out, at most 8, OR-joined."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]+", text) if w.lower() not in _STOP and len(w) > 2]
    terms = list(dict.fromkeys(w.lower() for w in words))[:TERMS_MAX]
    q = " OR ".join(terms)
    while len(q) > TERMS_CHARS and terms:
        terms.pop()
        q = " OR ".join(terms)
    return q


def plain(text: str, words: int = WHY_WORDS) -> str:
    """A model's short reason as plain text: no markup, at most `words` words."""
    t = " ".join(re.sub(r"[<>`*_#]", "", text or "").split())
    w = t.split()
    return " ".join(w[:words]) + ("…" if len(w) > words else "")


def apply_screen(checks: list[Any], listed: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """The model's checks applied to the numbered list: unknown or repeated numbers dropped; a quote kept only
    when verified; "may answer" without a verified quote, or for a paper without an abstract, becomes
    "related"; the reason made plain and short."""
    out: dict[int, dict[str, Any]] = {}
    for ch in checks:
        n = int(getattr(ch, "paper", 0) or 0)
        if not 1 <= n <= len(listed) or n in out:
            continue
        seen = listed[n - 1].get("seen")
        likely = getattr(ch, "likely", None)
        if likely not in LIKELY:
            continue
        ev = verified_span(str(getattr(ch, "evidence", "") or ""), seen)
        if likely == "may_answer" and (not seen or ev is None):
            likely = "related"
        out[n] = {"likely": likely, "why": plain(str(getattr(ch, "why", "") or "")) or None, "evidence": ev}
    return out


# ---- records ------------------------------------------------------------------------------------------
def record_of(rec: Any, origin: str, cites: int | None) -> dict[str, Any]:
    """What a candidate keeps: display fields and ids only (no vectors, no references)."""
    return {
        "title": rec.title,
        "authors": [a for a in rec.authors if a][:3],
        "n_authors": len([a for a in rec.authors if a]),
        "year": rec.year,
        "venue": rec.venue,
        "citations": rec.citation_count,
        "doi": rec.doi,
        "arxiv_id": rec.arxiv_id,
        "openalex_id": rec.openalex_id,
        "oa_pdf_url": rec.oa_pdf_url,
        "abstract": rec.abstract,
        "publication_date": rec.publication_date,
        "origin": origin,
        "cites": cites,
    }


def _ids(r: dict[str, Any]) -> list[str]:
    return [f"{k}:{str(r[k]).lower()}" for k in ("openalex_id", "doi", "arxiv_id") if r.get(k)]


def _tn(title: str | None) -> str:
    from paperpath.ingest.records import title_norm

    return title_norm(title or "")


def _better(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Is version `a` the one to keep over `b`? An abstract first, then a PDF, then citations."""

    def score(r: dict[str, Any]) -> tuple[int, int, int]:
        return (
            bool(r.get("abstract")),
            bool(r.get("arxiv_id") or r.get("oa_pdf_url")),
            r.get("citations") or 0,
        )

    return score(a) > score(b)


def dedupe(recs: list[dict[str, Any]], *, out_ids: set[str], out_titles: set[str]) -> list[dict[str, Any]]:
    """One candidate per work: same OpenAlex id, DOI or arXiv id, or the same title within a year, keeping
    the better version (a follow-up's "cites" kept). Works in `out_ids` / `out_titles` are left out."""
    kept: list[dict[str, Any]] = []
    by_id: dict[str, int] = {}
    by_title: dict[str, list[int]] = {}
    for r in recs:
        ids, tn = _ids(r), _tn(r["title"])
        if not r.get("title") or (set(ids) & out_ids) or (tn and tn in out_titles):
            continue
        hit = next((by_id[i] for i in ids if i in by_id), None)
        if hit is None and tn:
            hit = next(
                (j for j in by_title.get(tn, []) if abs((kept[j]["year"] or 0) - (r["year"] or 0)) <= 1), None
            )
        if hit is None:
            kept.append(r)
            hit = len(kept) - 1
            by_title.setdefault(tn, []).append(hit)
        else:
            old = kept[hit]
            if _better(r, old):
                r = {**r, "origin": "follow_up" if "follow_up" in (r["origin"], old["origin"]) else r["origin"],
                     "cites": r.get("cites") or old.get("cites")}  # fmt: skip
                kept[hit] = r
            elif r["origin"] == "follow_up" and old["origin"] != "follow_up":
                kept[hit] = {**old, "origin": "follow_up", "cites": r.get("cites")}
        for i in ids + _ids(kept[hit]):
            by_id[i] = hit
    return kept


def shortlist(recs: list[dict[str, Any]], sims: list[float]) -> list[tuple[dict[str, Any], float]]:
    """The 20 most similar with an abstract, plus up to 5 without one (so those aren't all cut)."""
    pairs = sorted(zip(recs, sims, strict=True), key=lambda t: -t[1])
    withs = [p for p in pairs if p[0].get("abstract")][:KEEP_WITH_ABSTRACT]
    without = [p for p in pairs if not p[0].get("abstract")][:KEEP_WITHOUT]
    return sorted(withs + without, key=lambda t: -t[1])


# ---- reading the database ---------------------------------------------------------------------------
def _question(c: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    r = c.execute(
        "SELECT kind, text, source_quote, source_paper_id FROM research_items WHERE id = ?", (item_id,)
    ).fetchone()
    if r is None:
        raise AnswerError("That question doesn't exist.", 404)
    if r[0] != "question":
        raise AnswerError("Find answers works on questions, not experiment ideas.")
    return {"text": r[1], "quote": r[2], "source": r[3]}


def seed_rows(c: sqlite3.Connection, item_id: str, source: int | None) -> list[dict[str, Any]]:
    """The papers to follow: the source, then linked papers that aren't one of this question's candidates
    (a paper opened from the list is never a seed). At most 3."""
    linked = [
        r[0]
        for r in c.execute(
            "SELECT x.paper_id FROM research_item_papers x JOIN papers p ON p.id = x.paper_id WHERE x.item_id = ? "
            "AND x.paper_id NOT IN (SELECT paper_id FROM answer_candidates WHERE item_id = ? AND paper_id IS NOT NULL) "
            "ORDER BY p.year, p.id",
            (item_id, item_id),
        )
    ]
    ids = list(dict.fromkeys([*([source] if source else []), *linked]))[:MAX_SEEDS]
    out = []
    for pid in ids:
        r = c.execute(
            "SELECT id, title, year, doi, arxiv_id, openalex_id FROM papers WHERE id = ?", (pid,)
        ).fetchone()
        if r:
            out.append(
                dict(zip(("paper_id", "title", "year", "doi", "arxiv_id", "openalex_id"), r, strict=True))
            )
    return out


def excluded(c: sqlite3.Connection, item_id: str, seeds: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """Ids and titles never shown: the seeds and the papers this question's findings cite."""
    rows = [*seeds]
    for r in c.execute(
        "SELECT p.title, p.doi, p.arxiv_id, p.openalex_id FROM findings f JOIN papers p ON p.id = f.paper_id "
        "WHERE f.item_id = ?",
        (item_id,),
    ):
        rows.append({"title": r[0], "doi": r[1], "arxiv_id": r[2], "openalex_id": r[3]})
    ids: set[str] = set()
    titles: set[str] = set()
    for r in rows:
        ids.update(_ids(r))
        ids.update(f"openalex_id:{w.lower()}" for w in r.get("work_ids", []))
        if tn := _tn(r.get("title")):
            titles.add(tn)
    return ids, titles


def in_library(c: sqlite3.Connection, recs: list[dict[str, Any]]) -> set[int]:
    """Which candidates are already in the library (by OpenAlex id, DOI or arXiv id), in one lookup each."""
    found: set[int] = set()
    for col in ("openalex_id", "doi", "arxiv_id"):
        vals = {str(r[col]): i for i, r in enumerate(recs) if r.get(col)}
        for i in range(0, len(vals), 500):
            part = list(vals)[i : i + 500]
            for (v,) in c.execute(
                f"SELECT {col} FROM papers WHERE is_in_library = 1 AND {col} IN ({','.join('?' * len(part))})",  # col is ours
                part,
            ):
                found.add(vals[v])
    return found


def _search_row(c: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
    cur = c.execute("SELECT * FROM answer_searches WHERE item_id = ?", (item_id,))
    r = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], r, strict=True)) if r else None


def summary(c: sqlite3.Connection, item_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Per question with a search: {status, count, likely, ok_at} for the board's card. The count leaves out
    dismissed papers and those the AI found unlikely (they're behind "Show N unlikely")."""
    if not item_ids:
        return {}
    marks = ",".join("?" * len(item_ids))
    out = {
        r[0]: {"status": r[1], "count": 0, "likely": 0, "ok_at": r[2]}
        for r in c.execute(
            f"SELECT item_id, status, ok_at FROM answer_searches WHERE item_id IN ({marks})", item_ids
        )
    }
    for iid, n, likely in c.execute(
        f"SELECT item_id, count(*), sum(likely = 'may_answer') FROM answer_candidates WHERE item_id IN ({marks}) "
        "AND dismissed_at IS NULL AND likely IS NOT 'unlikely' GROUP BY item_id",
        item_ids,
    ):
        if iid in out:
            out[iid].update(count=n, likely=likely or 0)
    return out


def get(c: sqlite3.Connection, item_id: str, *, include_dismissed: bool = False) -> dict[str, Any]:
    q = _question(c, item_id)
    s = _search_row(c, item_id)
    cur = c.execute(
        "SELECT a.*, p.is_in_library, cp.title FROM answer_candidates a LEFT JOIN papers p ON p.id = a.paper_id "
        "LEFT JOIN papers cp ON cp.id = a.cites_paper_id WHERE a.item_id = ?",
        (item_id,),
    )
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    recs = [json.loads(r["record_json"]) for r in rows]
    lib = in_library(c, recs)
    cands = []
    for i, (r, rec) in enumerate(zip(rows, recs, strict=True)):
        if r["dismissed_at"] and not include_dismissed:
            continue
        cands.append(
            {
                "id": r["id"],
                "title": rec["title"],
                "authors": rec["authors"],
                "n_authors": rec.get("n_authors", len(rec["authors"])),
                "year": rec["year"],
                "venue": rec["venue"],
                "citations": rec["citations"],
                "doi": rec["doi"],
                "has_abstract": bool(rec.get("abstract")),
                "origin": r["origin"],
                "cites": {"paper_id": r["cites_paper_id"], "title": r["title"]}
                if r["cites_paper_id"]
                else None,
                "similarity": r["similarity"],
                "likely": r["likely"],
                "why": r["why"],
                "evidence": r["evidence"],
                "screened": bool(r["screened"]),
                "paper_id": r["paper_id"],
                "in_library": bool(r["is_in_library"]) if r["paper_id"] else i in lib,
                "pdf": bool(rec.get("arxiv_id") or rec.get("oa_pdf_url")),
                "dismissed": bool(r["dismissed_at"]),
            }
        )
    cands.sort(key=lambda x: (x["dismissed"], ORDER.get(x["likely"], 2), -(x["similarity"] or 0)))
    return {
        "question": {"id": item_id, "text": q["text"]},
        "search": None
        if s is None
        else {
            "status": s["status"],
            "stage": s["stage"],
            "attempt_at": s["attempt_at"],
            "ok_at": s["ok_at"],
            "ranked": s["ranked"],
            "wider": bool(s["wider"]),
            "seeds": json.loads(s["seeds_json"] or "[]"),
            "error": s["error"],
        },
        "candidates": cands,
        "dismissed": sum(1 for r in rows if r["dismissed_at"]),
    }


def dismiss(c: sqlite3.Connection, cid: str, dismissed: bool) -> str:
    r = c.execute("SELECT item_id FROM answer_candidates WHERE id = ?", (cid,)).fetchone()
    if r is None:
        raise AnswerError("That paper isn't in the list any more.", 404)
    c.execute(
        "UPDATE answer_candidates SET dismissed_at = ? WHERE id = ?", (_now() if dismissed else None, cid)
    )
    return str(r[0])


def sweep_interrupted(c: sqlite3.Connection) -> int:
    """Boot: a search can't still be running after a restart."""
    return c.execute(
        "UPDATE answer_searches SET status = 'failed', stage = NULL, "
        "error = 'PaperPath closed while it was searching. Search again.' WHERE status = 'running'"
    ).rowcount


# ---- starting -----------------------------------------------------------------------------------------
def begin(c: sqlite3.Connection, item_id: str, mode: str) -> str:
    """Claim the question's one search, in the caller's write transaction (so two requests give one search
    and a 409). mode: search | wider | rank. Returns the attempt's timestamp."""
    _question(c, item_id)
    s = _search_row(c, item_id)
    if s and s["status"] == "running":
        raise AnswerError("It's already looking for answers to this question.", 409)
    if mode != "search" and not (s and s["ok_at"]):
        raise AnswerError("Find answers first.", 409)
    if (
        mode == "rank"
        and not c.execute(
            "SELECT 1 FROM answer_candidates WHERE item_id = ? AND screened = 0 AND dismissed_at IS NULL",
            (item_id,),
        ).fetchone()
    ):
        raise AnswerError("Every paper in the list is already ranked.", 409)
    at = datetime.now(UTC).isoformat(timespec="microseconds")
    stage = "Ranking again" if mode == "rank" else "Starting"
    c.execute(
        "INSERT INTO answer_searches(item_id, status, stage, attempt_at) VALUES (?, 'running', ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET status = 'running', stage = excluded.stage, "
        "attempt_at = excluded.attempt_at, error = NULL",
        (item_id, stage, at),
    )
    return at


# ---- the search itself ---------------------------------------------------------------------------------
@dataclass
class Found:
    seeds: list[dict[str, Any]] = field(default_factory=list)
    recs: list[dict[str, Any]] = field(default_factory=list)
    wider: bool = False


class Search:
    """One run for one question. `stage()` reports progress; everything it writes waits for `save()`."""

    def __init__(self, rt: Any, item_id: str, mode: str, at: str, scholar: Any, embedder: Any) -> None:
        self.rt, self.item_id, self.mode, self.at = rt, item_id, mode, at
        self.scholar, self.embedder = scholar, embedder
        self.http = scholar.http

    async def stage(self, text: str) -> None:
        async with self.rt.db.write() as c:
            c.execute(
                "UPDATE answer_searches SET stage = ? WHERE item_id = ? AND attempt_at = ?",
                (text, self.item_id, self.at),
            )
        self.rt.bus.publish("answers.changed", item_id=self.item_id, status="running", stage=text)

    async def _works(self, params: dict[str, Any], ttl: int | None) -> list[Any]:
        from paperpath.ingest.openalex import BASE, SELECT, to_record

        kw = {"ttl_s": ttl} if ttl else {}
        data = await self.http.get_json(
            f"{BASE}/works", {**params, "select": SELECT + ",publication_date,best_oa_location"}, **kw
        )
        out = []
        for w in data.get("results") or []:
            if w.get("title"):
                rec = to_record(w)
                rec.publication_date = w.get("publication_date") or None
                out.append(rec)
        return out

    async def _seed_ids(self, s: dict[str, Any], ttl: int | None) -> list[str]:
        """Both versions' OpenAlex ids (published DOI, arXiv DOI), else a title match; none: not found."""
        oa = self.scholar.oa
        ids = [s["openalex_id"]] if s.get("openalex_id") else []
        for ident in ([f"doi:{s['doi']}"] if s.get("doi") else []) + (
            [f"doi:10.48550/arxiv.{s['arxiv_id']}"] if s.get("arxiv_id") else []
        ):
            w = await oa.work(ident)
            if w and w.openalex_id:
                ids.append(w.openalex_id)
        if not ids and s.get("title"):
            m = await self.scholar.match(s["title"])
            if m and m.openalex_id:
                ids.append(m.openalex_id)
        ids = list(dict.fromkeys(ids))
        if ids and not s.get("openalex_id"):  # remember it, unless another row owns that id
            async with self.rt.db.write() as c:
                c.execute(
                    "UPDATE papers SET openalex_id = ? WHERE id = ? AND openalex_id IS NULL AND NOT EXISTS "
                    "(SELECT 1 FROM papers WHERE openalex_id = ?)",
                    (ids[0], s["paper_id"], ids[0]),
                )
        return ids

    async def gather(self, q: dict[str, Any], have: list[dict[str, Any]]) -> Found:
        """Seeds → their follow-ups → (when needed) the topic search; deduped, the excluded left out."""
        ttl = AGAIN_TTL_S if self.mode == "search" and self._searched_before else None
        with self.rt.db.read() as c:
            seeds = seed_rows(c, self.item_id, q["source"])
            out_ids, out_titles = excluded(c, self.item_id, seeds)
        found = Found()
        recs: list[dict[str, Any]] = []
        if self.mode == "search":
            for s in seeds:
                await self.stage(f"Looking up {short(s['title'])}")
                ids = await self._seed_ids(s, ttl)
                s["work_ids"] = ids
                out_ids.update(f"openalex_id:{w.lower()}" for w in ids)
                found.seeds.append({"paper_id": s["paper_id"], "title": s["title"], "found": bool(ids)})
                if not ids:
                    continue
                got = []
                works = [PaperRecord(title="", openalex_id=i) for i in ids]
                for sort in ("publication_date:desc", "cited_by_count:desc"):  # the one citing query (M18)
                    page = await self.scholar.citing_where(
                        works, sort=sort, fields="meta", limit=PAGE, ttl_s=ttl
                    )
                    got += [r for r in page if r.title]
                await self.stage(f"Follow-ups of {short(s['title'])}: {len({r.openalex_id for r in got})}")
                recs += [record_of(r, "follow_up", s["paper_id"]) for r in got]
        # what's already in the list (Search more widely adds to it) and what was dismissed stay out
        for h in have:
            out_ids.update(_ids(h))
            if tn := _tn(h.get("title")):
                out_titles.add(tn)
        kept = dedupe(recs, out_ids=out_ids, out_titles=out_titles)
        if self.mode == "wider" or not any(x["found"] for x in found.seeds) or len(kept) < MIN_FOLLOW_UPS:
            terms = key_terms(q["text"])
            if terms:
                await self.stage("Searching by topic")
                wide = await self._works({"search": terms, "per-page": WIDER_N}, ttl)
                kept = dedupe(
                    kept + [record_of(r, "wider", None) for r in wide], out_ids=out_ids, out_titles=out_titles
                )
            found.wider = True
        found.recs = kept
        return found

    _searched_before = False

    async def similar(
        self, q: dict[str, Any], recs: list[dict[str, Any]]
    ) -> list[tuple[dict[str, Any], float]]:
        if not recs:
            return []
        cache = getattr(self.embedder, "cache_dir", None)
        if cache is not None and not (cache.exists() and any(cache.iterdir())):
            await self.stage("Getting the similarity model, once (about 130 MB)")
        else:
            await self.stage(f"Comparing {len(recs)} papers with your question")
        import numpy as np

        texts = [f"{q['text']} {q['quote'] or ''}".strip()] + [
            f"{r['title']}. {r.get('abstract') or ''}"[:2000] for r in recs
        ]
        vecs = np.asarray(await asyncio.to_thread(self.embedder.embed, texts), dtype=float)
        norms = np.linalg.norm(vecs, axis=1)
        norms[norms == 0] = 1.0
        sims = (vecs[1:] @ vecs[0]) / (norms[1:] * norms[0])
        return shortlist(recs, [float(x) for x in sims])

    async def screen(
        self, q: dict[str, Any], recs: list[dict[str, Any]]
    ) -> tuple[str, dict[int, dict[str, Any]], str | None]:
        """(ranked, checks by position, agent run id): ai, similarity (no provider) or ai_failed."""
        from paperpath.agents.deps import BaseDeps, Input, data_text
        from paperpath.llm.registry import ProviderError
        from paperpath.services import agent_runs

        if not recs:
            return "ai", {}, None
        await self.stage(f"Reading {len(recs)} abstracts")
        listed = []
        for i, r in enumerate(recs, 1):
            seen = data_text(r.get("abstract"), ABSTRACT_CHARS) if r.get("abstract") else None
            listed.append(
                {
                    "n": i,
                    "title": data_text(r["title"], 300),
                    "year": r.get("year") or "n.d.",
                    "venue": data_text(r.get("venue") or "venue unknown", 120),
                    "abstract": seen or "(no abstract)",
                    "seen": seen,
                }
            )
        deps = BaseDeps(
            input=Input.model_validate(
                {
                    "question": data_text(q["text"], 2000),
                    "quote": data_text(q["quote"], 1000) if q["quote"] else "",
                    "papers": [{k: v for k, v in x.items() if k != "seen"} for x in listed],
                }
            ),
            services=self.rt,
        )
        deps.learner.name = "the learner"
        try:
            async with agent_runs.slots(self.rt):
                fr = await self.rt.factory.run("answer_screen", deps)
        except asyncio.CancelledError:
            raise
        except ProviderError:
            return "similarity", {}, None
        except Exception:
            log.warning("answer screen failed", exc_info=True)
            return "ai_failed", {}, None
        return "ai", apply_screen(list(getattr(fr.output, "checks", []) or []), listed), fr.run_id


def short(title: str | None, n: int = 48) -> str:
    t = " ".join((title or "the paper").split())
    head = t.split(":")[0].strip()
    t = head if 8 <= len(head) < len(t) else t
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _have(c: sqlite3.Connection, item_id: str, mode: str) -> list[dict[str, Any]]:
    """Candidates a new search must not add again: dismissed ones always, all of them for wider."""
    where = "" if mode == "wider" else " AND (dismissed_at IS NOT NULL OR paper_id IS NOT NULL)"
    return [json.loads(r[0]) for r in c.execute(
        f"SELECT record_json FROM answer_candidates WHERE item_id = ?{where}", (item_id,))]  # fmt: skip


def _key(rec: dict[str, Any]) -> str:
    return str(rec.get("openalex_id") or rec.get("doi") or rec.get("arxiv_id") or f"t:{_tn(rec['title'])}")


async def run(rt: Any, item_id: str, mode: str, at: str) -> None:
    """The task: gather, rank, save, and always leave the search row finished (done or failed)."""
    from paperpath.ingest.http import HttpError, unreachable_message
    from paperpath.jobs.handlers import answer_sources

    http = None
    try:
        with rt.db.read() as c:
            q = _question(c, item_id)
            prev = _search_row(c, item_id)
            have = _have(c, item_id, mode)
        http, scholar, embedder = answer_sources(rt)
        s = Search(rt, item_id, mode, at, scholar, embedder)
        s._searched_before = bool(prev and prev["ok_at"])
        if mode == "rank":
            with rt.db.read() as c:
                todo = [
                    (r[0], json.loads(r[1]))
                    for r in c.execute(
                        "SELECT id, record_json FROM answer_candidates WHERE item_id = ? AND screened = 0 "
                        "AND dismissed_at IS NULL ORDER BY similarity DESC",
                        (item_id,),
                    )
                ]
            ranked, checks, run_id = await s.screen(q, [r for _, r in todo])
            async with rt.db.write() as c:
                if ranked == "ai":
                    for i, (cid, _) in enumerate(todo, 1):
                        ch = checks.get(i, {})
                        c.execute(
                            "UPDATE answer_candidates SET likely = ?, why = ?, evidence = ?, screened = 1 WHERE id = ?",
                            (ch.get("likely"), ch.get("why"), ch.get("evidence"), cid),
                        )
                c.execute(
                    "UPDATE answer_searches SET status = 'done', stage = NULL, ranked = ?, agent_run_id = "
                    "coalesce(?, agent_run_id), error = NULL WHERE item_id = ? AND attempt_at = ?",
                    (ranked, run_id, item_id, at),
                )
            rt.bus.publish("answers.changed", item_id=item_id, status="done")
            return
        found = await s.gather(q, have)
        short_list = await s.similar(q, found.recs)
        recs = [r for r, _ in short_list]
        if mode == "wider":  # earlier unranked ones get their turn with the new ones
            with rt.db.read() as c:
                again = [
                    (r[0], json.loads(r[1]))
                    for r in c.execute(
                        "SELECT id, record_json FROM answer_candidates WHERE item_id = ? AND screened = 0 "
                        "AND dismissed_at IS NULL",
                        (item_id,),
                    )
                ]
        else:
            again = []
        ranked, checks, run_id = await s.screen(q, recs + [r for _, r in again])
        await save(rt, item_id, mode, at, found, short_list, again, ranked, checks, run_id)
        rt.bus.publish("answers.changed", item_id=item_id, status="done")
    except asyncio.CancelledError:
        await _fail(rt, item_id, at, "Stopped.")
        raise
    except AnswerError as e:
        await _fail(rt, item_id, at, str(e))
    except (HttpError, OSError) as e:
        await _fail(rt, item_id, at, unreachable_message("OpenAlex", e))
    except Exception:
        log.exception("find answers failed for %s", item_id)
        await _fail(rt, item_id, at, "Something went wrong while looking for answers. Try again.")
    finally:
        if http is not None:
            await http.aclose()
        await _fail(rt, item_id, at, "It stopped before finishing. Try again.")  # no-op unless still running


async def _fail(rt: Any, item_id: str, at: str, error: str) -> None:
    """Mark this attempt failed if it's still running (the last list and its time stay as they were)."""
    try:
        async with rt.db.write() as c:
            n = c.execute(
                "UPDATE answer_searches SET status = 'failed', stage = NULL, error = ? "
                "WHERE item_id = ? AND attempt_at = ? AND status = 'running'",
                (error, item_id, at),
            ).rowcount
    except Exception:  # the database is closing: boot's sweep will do it
        log.warning("couldn't record a failed search for %s", item_id, exc_info=True)
        return
    if n:
        rt.bus.publish("answers.changed", item_id=item_id, status="failed")


async def save(
    rt: Any,
    item_id: str,
    mode: str,
    at: str,
    found: Found,
    short_list: list[tuple[dict[str, Any], float]],
    again: list[tuple[str, dict[str, Any]]],
    ranked: str,
    checks: dict[int, dict[str, Any]],
    run_id: str | None,
) -> None:
    """One transaction: a new search replaces the list (dismissed and read ones stay); wider adds to it."""
    now = _now()
    async with rt.db.write() as c:
        if c.execute("SELECT 1 FROM research_items WHERE id = ?", (item_id,)).fetchone() is None:
            return  # the question was deleted while it searched
        if mode == "search":
            c.execute(
                "DELETE FROM answer_candidates WHERE item_id = ? AND dismissed_at IS NULL AND paper_id IS NULL",
                (item_id,),
            )
        taken = {
            r[0] for r in c.execute("SELECT work_key FROM answer_candidates WHERE item_id = ?", (item_id,))
        }
        for i, (rec, sim) in enumerate(short_list, 1):
            k = _key(rec)
            if k in taken:
                continue
            taken.add(k)
            ch = checks.get(i, {})
            c.execute(
                "INSERT INTO answer_candidates(id, item_id, work_key, record_json, origin, cites_paper_id, similarity, "
                "likely, why, evidence, screened, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"ac-{uuid.uuid4().hex[:12]}", item_id, k, json.dumps(rec), rec["origin"], rec.get("cites"), sim,
                 ch.get("likely"), ch.get("why"), ch.get("evidence"), int(ranked == "ai"), now),
            )  # fmt: skip
        if ranked == "ai":
            for j, (cid, _) in enumerate(again, len(short_list) + 1):
                ch = checks.get(j, {})
                c.execute(
                    "UPDATE answer_candidates SET likely = ?, why = ?, evidence = ?, screened = 1 WHERE id = ?",
                    (ch.get("likely"), ch.get("why"), ch.get("evidence"), cid),
                )
        seeds = json.dumps(found.seeds) if mode == "search" else None
        c.execute(
            "UPDATE answer_searches SET status = 'done', stage = NULL, error = NULL, ok_at = ?, ranked = ?, "
            "wider = CASE WHEN ? THEN 1 WHEN ? = 'search' THEN 0 ELSE wider END, "
            "seeds_json = coalesce(?, seeds_json), agent_run_id = coalesce(?, agent_run_id) "
            "WHERE item_id = ? AND attempt_at = ?",
            (now, ranked, int(found.wider), mode, seeds, run_id, item_id, at),
        )


# ---- the per-runtime task registry ---------------------------------------------------------------------
def tasks(rt: Any) -> dict[str, asyncio.Task[None]]:
    t: dict[str, asyncio.Task[None]] = rt.parts.setdefault("answer_tasks", {})
    return t


async def launch(rt: Any, item_id: str, mode: str) -> None:
    """Claim the search (409 while one runs) and start its task."""
    async with rt.db.write() as c:
        at = begin(c, item_id, mode)
    rt.bus.publish("answers.changed", item_id=item_id, status="running")
    task = asyncio.create_task(run(rt, item_id, mode, at), name=f"answers-{item_id}")
    tasks(rt)[item_id] = task
    task.add_done_callback(lambda t: tasks(rt).pop(item_id, None) if tasks(rt).get(item_id) is t else None)


async def cancel(rt: Any, item_id: str) -> None:
    t = tasks(rt).get(item_id)
    if t is not None and not t.done():
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await t


async def stop_all(rt: Any) -> None:
    for iid in list(tasks(rt)):
        await cancel(rt, iid)


async def read_now(rt: Any, cid: str) -> dict[str, Any]:
    """Add the candidate to the library (and fetch its PDF when there's a source) and remember it was read.
    It is not linked to the question: Record answer does that."""
    from paperpath.ingest import resolver
    from paperpath.services import library

    with rt.db.read() as c:
        r = c.execute(
            "SELECT item_id, record_json, paper_id FROM answer_candidates WHERE id = ?", (cid,)
        ).fetchone()
    if r is None:
        raise AnswerError("That paper isn't in the list any more.", 404)
    rec = json.loads(r[1])
    async with rt.db.write() as c:
        pid = r[2]
        if pid is None or c.execute("SELECT 1 FROM papers WHERE id = ?", (pid,)).fetchone() is None:
            pid = resolver.upsert(
                c,
                PaperRecord(
                    title=rec["title"],
                    year=rec.get("year"),
                    doi=rec.get("doi"),
                    arxiv_id=rec.get("arxiv_id"),
                    openalex_id=rec.get("openalex_id"),
                    abstract=rec.get("abstract"),
                    venue=rec.get("venue"),
                    authors=rec.get("authors") or [],
                    citation_count=rec.get("citations"),
                    oa_pdf_url=rec.get("oa_pdf_url"),
                    publication_date=rec.get("publication_date"),
                    source="openalex",
                ),
            )
        c.execute("UPDATE answer_candidates SET paper_id = ?, dismissed_at = NULL WHERE id = ?", (pid, cid))
    job = await library.request_pdf(rt, pid)
    rt.bus.publish("answers.changed", item_id=r[0], status="read")
    return {"paper_id": pid, "job_id": job, "item_id": r[0]}
