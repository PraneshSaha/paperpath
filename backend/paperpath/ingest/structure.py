"""Write a parsed file's structure (sections, bibliography entries, chunks) in one transaction.

Idempotent: a file's previous rows are replaced, so a re-parse or a resumed job never duplicates.
The chunk ids of a file are one contiguous range (`paper_files.chunk_lo/hi`), which lets per-paper
FTS queries filter by rowid range inside FTS5.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from paperpath.ingest import bib_link, chunk, sections
from paperpath.ingest.pdf_text import Extracted


@dataclass
class Parsed:
    secs: list[sections.Section]
    refs: sections.Section | None
    entries: list[bib_link.Entry]
    chunks: list[chunk.Chunk]


def analyse(ex: Extracted) -> Parsed:
    secs = sections.detect(ex)
    refs = next((s for s in secs if s.is_references), None)
    entries = bib_link.parse_entries(ex, refs) if refs is not None else []
    return Parsed(secs, refs, entries, chunk.make_chunks(ex, secs))


def section_id(file_id: int, idx: int) -> str:
    return f"{file_id}:s{idx}"


def entry_id(file_id: int, idx: int) -> str:
    return f"{file_id}:b{idx}"


def write(c: sqlite3.Connection, file_id: int, parsed: Parsed) -> dict[str, int]:
    c.execute("DELETE FROM chunks WHERE paper_file_id = ?", (file_id,))  # triggers clean FTS and vectors
    c.execute("DELETE FROM sections WHERE paper_file_id = ?", (file_id,))
    # keep resolutions a previous parse found, keyed by marker/raw text
    prev = {
        r[0]: (r[1], r[2])
        for r in c.execute(
            "SELECT raw_text, resolved_paper_id, confidence FROM bib_entries WHERE paper_file_id = ?",
            (file_id,),
        )
    }
    c.execute("DELETE FROM bib_entries WHERE paper_file_id = ?", (file_id,))
    c.executemany(
        "INSERT INTO sections(id, paper_file_id, idx, title, level, page_start, page_end, char_start, char_end) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (
                section_id(file_id, s.idx),
                file_id,
                s.idx,
                s.title,
                s.level,
                s.page_start,
                s.page_end,
                s.char_start,
                s.char_end,
            )
            for s in parsed.secs
        ],
    )
    c.executemany(
        "INSERT INTO bib_entries(id, paper_file_id, marker, raw_text, resolved_paper_id, dest_page, dest_rect_json, "
        "confidence) VALUES (?,?,?,?,?,?,?,?)",
        [
            (
                entry_id(file_id, e.idx),
                file_id,
                e.marker,
                e.raw,
                prev.get(e.raw, (None, None))[0],
                e.page,
                json.dumps(e.rects),
                prev.get(e.raw, (None, None))[1],
            )
            for e in parsed.entries
        ],
    )
    base = int(c.execute("SELECT coalesce(max(id), 0) FROM chunks").fetchone()[0]) + 1
    sec_ids = {s.idx: section_id(file_id, s.idx) for s in parsed.secs}
    c.executemany(
        "INSERT INTO chunks(id, paper_file_id, section_id, page, text, char_start, char_end) VALUES (?,?,?,?,?,?,?)",
        [
            (
                base + k,
                file_id,
                sec_ids.get(ch.section_idx) if ch.section_idx is not None else None,
                ch.page,
                ch.text,
                ch.char_start,
                ch.char_end,
            )
            for k, ch in enumerate(parsed.chunks)
        ],
    )
    lo, hi = (base, base + len(parsed.chunks) - 1) if parsed.chunks else (None, None)
    c.execute("UPDATE paper_files SET chunk_lo = ?, chunk_hi = ? WHERE id = ?", (lo, hi, file_id))
    return {"sections": len(parsed.secs), "bib_entries": len(parsed.entries), "chunks": len(parsed.chunks)}
