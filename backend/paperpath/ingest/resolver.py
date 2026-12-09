"""Merge PaperRecords into `papers`: match on S2 → arXiv → DOI → OpenAlex ids, then title_norm + year (±1).

Merging fills gaps and never overwrites a known id with a different one, so two sources disagreeing
about an id cannot silently re-point a paper. Caller owns the write transaction.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from paperpath.ingest.records import PaperRecord

ID_COLS = ("s2_id", "arxiv_id", "doi", "openalex_id")
FILL_COLS = (
    "abstract",
    "venue",
    "citation_count",
    "influential_citation_count",
    "tldr",
    "oa_pdf_url",
    "year",
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def find(c: sqlite3.Connection, r: PaperRecord) -> int | None:
    for col in ID_COLS:
        v = getattr(r, col)
        if v and (row := c.execute(f"SELECT id FROM papers WHERE {col} = ?", (v,)).fetchone()):
            return int(row[0])
    if r.title_norm and r.year:
        row = c.execute(
            "SELECT id FROM papers WHERE title_norm = ? AND year BETWEEN ? AND ? ORDER BY abs(year - ?) LIMIT 1",
            (r.title_norm, r.year - 1, r.year + 1, r.year),
        ).fetchone()
        if row:
            return int(row[0])
    return None


def upsert(c: sqlite3.Connection, r: PaperRecord) -> int:
    if not r.title:
        raise ValueError("paper record without a title")
    pid = find(c, r)
    now = _now()
    if pid is None:
        cur = c.execute(
            "INSERT INTO papers(s2_id, arxiv_id, doi, openalex_id, title, abstract, year, venue, authors_json, "
            "citation_count, influential_citation_count, tldr, oa_pdf_url, fields_json, metadata_fetched_at, "
            "created_at, updated_at, title_norm) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                r.s2_id,
                r.arxiv_id,
                r.doi,
                r.openalex_id,
                r.title,
                r.abstract,
                r.year,
                r.venue,
                json.dumps(r.authors),
                r.citation_count,
                r.influential_citation_count,
                r.tldr,
                r.oa_pdf_url,
                json.dumps(r.fields),
                now,
                now,
                now,
                r.title_norm,
            ),
        )
        return int(cur.lastrowid or 0)
    row = c.execute(
        f"SELECT {', '.join(ID_COLS + FILL_COLS)}, authors_json FROM papers WHERE id = ?", (pid,)
    ).fetchone()
    cur_vals = dict(zip((*ID_COLS, *FILL_COLS, "authors_json"), row, strict=True))
    sets: dict[str, object] = {}
    for col in ID_COLS:
        v = getattr(r, col)
        # another paper may already own this id (two rows for one work); leave it, don't violate UNIQUE
        if (
            v
            and not cur_vals[col]
            and not c.execute(f"SELECT 1 FROM papers WHERE {col} = ?", (v,)).fetchone()
        ):
            sets[col] = v
    for col in FILL_COLS:
        v = getattr(r, col)
        if v is not None and cur_vals[col] is None:
            sets[col] = v
    for col in ("citation_count", "influential_citation_count"):  # counts: keep the larger (fresher) one
        v = getattr(r, col)
        if v is not None and cur_vals[col] is not None and v > cur_vals[col]:
            sets[col] = v
    if r.authors and cur_vals["authors_json"] in (None, "[]"):
        sets["authors_json"] = json.dumps(r.authors)
    if sets:
        sets["updated_at"] = now
        sets["metadata_fetched_at"] = now
        c.execute(
            f"UPDATE papers SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), pid)
        )
    return pid


def add_citation(
    c: sqlite3.Connection, citing_id: int, cited_id: int, *, influential: bool | None = None
) -> None:
    if citing_id == cited_id:
        return
    c.execute(
        "INSERT INTO citations(citing_id, cited_id, is_influential) VALUES (?,?,?) "
        "ON CONFLICT(citing_id, cited_id) DO NOTHING",
        (citing_id, cited_id, None if influential is None else int(influential)),
    )
