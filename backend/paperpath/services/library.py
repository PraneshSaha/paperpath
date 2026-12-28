"""The library: files on disk, `paper_files` rows, and the papers they belong to (docs/phases/M1.md W2).

Storage rules:
* Imported files and downloads are COPIED to `<home>/library/<paper_id>/paper.pdf` (the paper id at
  import time; the directory name is only a location and never changes).
* Watched-folder files are REFERENCED in place and only ever opened read-only.
* Exports go to `<home>/library/<paper_id>/`, never next to your file.
* Deletes are single named files inside PAPERPATH_HOME, checked with `Settings.inside_home`. Never recursive.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from paperpath.config import Settings
from paperpath.ingest.records import PaperRecord, title_norm

log = logging.getLogger(__name__)

MAX_PDF_BYTES = 200 * 1024 * 1024


class LibraryError(ValueError):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def looks_like_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(1024).lstrip()[:5].startswith(b"%PDF")
    except OSError:
        return False


def paper_dir(settings: Settings, paper_id: int) -> Path:
    d = settings.home / "library" / str(int(paper_id))
    d.mkdir(parents=True, exist_ok=True)
    return d


def managed(settings: Settings, path: str | Path) -> bool:
    """Is this file one PaperPath owns (inside <home>/library or uploads), as opposed to your own file?"""
    p = Path(path)
    return settings.inside_home(p) and any(
        p.resolve().is_relative_to((settings.home / sub).resolve()) for sub in ("library", "uploads")
    )


def safe_unlink(settings: Settings, path: Path) -> bool:
    """Delete ONE file PaperPath owns. Refuses directories, symlinks, and anything outside the library."""
    if not managed(settings, path) or path.is_symlink() or not path.is_file():
        log.warning("refusing to delete %s (not a managed file)", path)
        return False
    path.unlink()
    return True


# ---- rows ------------------------------------------------------------------------------------------
@dataclass
class ImportResult:
    file_id: int
    paper_id: int
    duplicate: bool
    title: str


def find_by_sha(c: sqlite3.Connection, sha: str) -> tuple[int, int | None] | None:
    r = c.execute(
        "SELECT id, paper_id FROM paper_files WHERE sha256 = ? ORDER BY id LIMIT 1", (sha,)
    ).fetchone()
    return (int(r[0]), r[1]) if r else None


def placeholder_paper(c: sqlite3.Connection, title: str) -> int:
    t = now()
    cur = c.execute(
        "INSERT INTO papers(title, title_norm, created_at, updated_at, is_in_library, authors_json, fields_json) "
        "VALUES (?,?,?,?,1,'[]','[]')",
        (title, title_norm(title), t, t),
    )
    return int(cur.lastrowid or 0)


def add_file_row(
    c: sqlite3.Connection,
    *,
    paper_id: int,
    path: Path,
    source: str,
    sha: str,
    size: int,
    identify_status: str | None = None,
    arxiv_version: int | None = None,
) -> int:
    cur = c.execute(
        "INSERT INTO paper_files(paper_id, path, source, sha256, arxiv_version, size, parse_status, created_at, "
        "identify_status) VALUES (?,?,?,?,?,?,'queued',?,?)",
        (paper_id, str(path), source, sha, arxiv_version, size, now(), identify_status),
    )
    c.execute(
        "UPDATE papers SET is_in_library = 1, updated_at = ? WHERE id = ? AND is_in_library = 0",
        (now(), paper_id),
    )
    return int(cur.lastrowid or 0)


def file_row(c: sqlite3.Connection, file_id: int) -> dict[str, Any] | None:
    cur = c.execute("SELECT * FROM paper_files WHERE id = ?", (file_id,))
    r = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], r, strict=True)) if r else None


def pdf_sources(arxiv_id: str | None, oa_pdf_url: str | None) -> list[str]:
    """Where a paper's PDF can be downloaded from: arXiv first, then an open-access URL (not arXiv's again)."""
    from paperpath.ingest.arxiv import pdf_url

    return ([pdf_url(arxiv_id)] if arxiv_id else []) + (
        [oa_pdf_url] if oa_pdf_url and "arxiv.org" not in oa_pdf_url else []
    )


async def request_pdf(rt: Any, paper_id: int) -> str | None:
    """Add a known paper to the library and queue its PDF download (then parsing). Returns the job id, or
    None when nothing was queued: it already has a file, or no PDF source is known (then it is only marked in
    the library, for an upload). One step for the Library's Add, the reader's read_cited_paper and Find
    answers' Read now. Raises LookupError for an unknown paper."""
    from paperpath.jobs import queue

    with rt.db.read() as c:
        row = c.execute("SELECT arxiv_id, oa_pdf_url FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None:
            raise LookupError(paper_id)
        has_file = c.execute(
            "SELECT id FROM paper_files WHERE paper_id = ? AND parse_status <> 'missing'", (paper_id,)
        ).fetchone()
    if has_file:
        return None
    async with rt.db.write() as c:
        c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (paper_id,))
        if not pdf_sources(row[0], row[1]):
            jid = None
        else:
            jid = queue.enqueue(c, "paper_fetch", {"paper_id": paper_id})
    if jid is None:
        rt.bus.publish("library.changed", paper_id=paper_id)
        return None
    rt.bus.publish("job.status", job_id=jid, status="queued", kind="paper_fetch")
    rt.bus.publish("library.changed", paper_id=paper_id)
    rt.worker.notify()
    return str(jid)


def current_file(c: sqlite3.Connection, paper_id: int) -> dict[str, Any] | None:
    """The file the reader opens: the newest parsed (or parsing) copy, preferring higher arXiv versions."""
    cur = c.execute(
        "SELECT * FROM paper_files WHERE paper_id = ? "
        "ORDER BY (parse_status = 'missing'), coalesce(arxiv_version, 0) DESC, created_at DESC, id DESC LIMIT 1",
        (paper_id,),
    )
    r = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], r, strict=True)) if r else None


# ---- import ----------------------------------------------------------------------------------------
def stage_copy(settings: Settings, src: Path) -> Path:
    """Copy an incoming file into uploads/ first (so we can hash it once and move it into place)."""
    if not src.is_file():
        raise LibraryError(f"not a file: {src}")
    if src.stat().st_size > MAX_PDF_BYTES:
        raise LibraryError(f"{src.name} is larger than {MAX_PDF_BYTES // (1024 * 1024)} MB")
    if not looks_like_pdf(src):
        raise LibraryError(f"{src.name} isn't a PDF")
    up = settings.home / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    dst = up / f"incoming-{hashlib.sha1(f'{src}{now()}'.encode()).hexdigest()[:12]}.pdf"
    shutil.copyfile(src, dst)
    return dst


def adopt_staged(
    c: sqlite3.Connection, settings: Settings, staged: Path, *, display_name: str, source: str
) -> ImportResult:
    """Move a staged upload into the library as a new file (or report it as a duplicate)."""
    sha = sha256_file(staged)
    dup = find_by_sha(c, sha)
    if dup is not None:
        safe_unlink(settings, staged)
        fid, pid = dup
        title = c.execute("SELECT title FROM papers WHERE id = ?", (pid,)).fetchone() if pid else None
        if pid is not None:
            c.execute("UPDATE papers SET is_in_library = 1 WHERE id = ?", (pid,))
        return ImportResult(fid, int(pid or 0), True, title[0] if title else display_name)
    title = Path(display_name).stem.replace("_", " ")[:200] or "Untitled"
    pid = placeholder_paper(c, title)
    dest = paper_dir(settings, pid) / "paper.pdf"
    staged.replace(dest)
    fid = add_file_row(c, paper_id=pid, path=dest, source=source, sha=sha, size=dest.stat().st_size)
    return ImportResult(fid, pid, False, title)


def add_in_place(c: sqlite3.Connection, path: Path, *, source: str = "watched") -> ImportResult | None:
    """A watched-folder file: referenced where it is. None if it's ignored or already known by path."""
    if c.execute("SELECT 1 FROM paper_files WHERE path = ?", (str(path),)).fetchone():
        return None
    sha = sha256_file(path)
    ignored = json.loads(
        (
            c.execute("SELECT value_json FROM settings WHERE key = 'library_ignored_sha256'").fetchone()
            or ["[]"]
        )[0]
    )
    if sha in ignored:
        return None
    dup = find_by_sha(c, sha)
    if dup is not None:  # same bytes already in the library: link this path to the same paper
        fid0, pid = dup
        if pid is not None:
            fid = add_file_row(
                c, paper_id=int(pid), path=path, source=source, sha=sha, size=path.stat().st_size
            )
            c.execute(
                "UPDATE paper_files SET parse_status = (SELECT parse_status FROM paper_files WHERE id = ?) WHERE id = ?",
                (fid0, fid),
            )
            return ImportResult(fid, int(pid), True, path.stem)
    title = path.stem.replace("_", " ")[:200] or "Untitled"
    pid = placeholder_paper(c, title)
    fid = add_file_row(c, paper_id=pid, path=path, source=source, sha=sha, size=path.stat().st_size)
    return ImportResult(fid, pid, False, title)


# ---- identity ---------------------------------------------------------------------------------------
def apply_identity(
    c: sqlite3.Connection,
    file_id: int,
    rec: PaperRecord | None,
    status: str,
    candidates: list[dict[str, Any]],
) -> int:
    """Attach a file to the paper `rec` describes, merging the import's placeholder paper into it.

    Returns the file's paper id afterwards. Annotations, reading progress and threads move with the
    file's placeholder paper, so nothing you did before identification is lost.
    """
    from paperpath.ingest import resolver

    f = file_row(c, file_id)
    if f is None:
        raise LibraryError("no such file")
    old_pid = f["paper_id"]
    c.execute(
        "UPDATE paper_files SET identify_status = ?, identify_candidates_json = ? WHERE id = ?",
        (status, json.dumps(candidates), file_id),
    )
    if rec is None:
        return int(old_pid)
    target = resolver.find(c, rec)
    if target is None or target == old_pid:
        # refresh the placeholder in place: real title, ids and metadata
        pid = int(old_pid)
        _overwrite_metadata(c, pid, rec)
        return pid
    merge_papers(c, src=int(old_pid), dst=int(target))
    resolver.upsert(c, rec)
    c.execute("UPDATE papers SET is_in_library = 1, updated_at = ? WHERE id = ?", (now(), target))
    return int(target)


def _overwrite_metadata(c: sqlite3.Connection, pid: int, rec: PaperRecord) -> None:
    """The placeholder only knew a file name: take the record's title and fill everything else."""
    from paperpath.ingest import resolver

    for col in resolver.ID_COLS:  # ids another row already owns stay there (UNIQUE)
        v = getattr(rec, col)
        if v and not c.execute(f"SELECT 1 FROM papers WHERE {col} = ? AND id <> ?", (v, pid)).fetchone():
            c.execute(f"UPDATE papers SET {col} = ? WHERE id = ?", (v, pid))
    c.execute(
        "UPDATE papers SET title = ?, title_norm = ?, year = coalesce(?, year), abstract = coalesce(?, abstract), "
        "venue = coalesce(?, venue), authors_json = ?, citation_count = coalesce(?, citation_count), "
        "tldr = coalesce(?, tldr), oa_pdf_url = coalesce(?, oa_pdf_url), metadata_fetched_at = ?, updated_at = ? "
        "WHERE id = ?",
        (
            rec.title,
            title_norm(rec.title),
            rec.year,
            rec.abstract,
            rec.venue,
            json.dumps(rec.authors),
            rec.citation_count,
            rec.tldr,
            rec.oa_pdf_url,
            now(),
            now(),
            pid,
        ),
    )


# Tables whose rows belong to a paper and move when two paper rows turn out to be one work.
_PAPER_FK = (
    ("paper_files", "paper_id"),
    ("annotations", "paper_id"),
    ("threads", "paper_id"),
    ("bib_entries", "resolved_paper_id"),
)
_PAPER_REFS = (
    ("research_items", "source_paper_id"),
    ("findings", "paper_id"),
    ("answer_candidates", "paper_id"),
    ("answer_candidates", "cites_paper_id"),
    ("paths", "seed_paper_id"),  # the paper a path expands from (M18)
)


def merge_papers(c: sqlite3.Connection, *, src: int, dst: int) -> None:
    """Move everything that points at paper `src` to `dst`, then delete `src` (an import placeholder)."""
    if src == dst:
        return
    for table, col in _PAPER_FK:
        c.execute(f"UPDATE {table} SET {col} = ? WHERE {col} = ?", (dst, src))
    # questions and their answers (M12 §12.3): links (one per question and paper), sources, findings' and
    # Find answers' papers
    c.execute(
        "INSERT OR IGNORE INTO research_item_papers(item_id, paper_id) SELECT item_id, ? FROM research_item_papers "
        "WHERE paper_id = ?",
        (dst, src),
    )
    c.execute("DELETE FROM research_item_papers WHERE paper_id = ?", (src,))
    for table, col in _PAPER_REFS:
        c.execute(f"UPDATE {table} SET {col} = ? WHERE {col} = ?", (dst, src))
    # reading progress: keep whichever row has more reading in it (read slots, counted before they move)
    from paperpath.services import focus

    read = focus.reading_s(c, [src, dst])
    a = c.execute("SELECT 1 FROM reading_progress WHERE paper_id = ?", (src,)).fetchone()
    b = c.execute("SELECT 1 FROM reading_progress WHERE paper_id = ?", (dst,)).fetchone()
    if a and (not b or read.get(src, 0) > read.get(dst, 0)):
        c.execute("DELETE FROM reading_progress WHERE paper_id = ?", (dst,))
        c.execute("UPDATE reading_progress SET paper_id = ? WHERE paper_id = ?", (dst, src))
    # focus time (M15): a slot is the key, so moving them can't clash; the stored partial verdicts follow
    c.execute("UPDATE focus_slots SET paper_id = ? WHERE paper_id = ?", (dst, src))
    c.execute(
        "INSERT OR IGNORE INTO pass_time(paper_id, pass_no, partial) SELECT ?, pass_no, partial FROM pass_time "
        "WHERE paper_id = ?",
        (dst, src),
    )
    c.execute("DELETE FROM pass_time WHERE paper_id = ?", (src,))
    # M16: experiment links keep their purpose (a link the kept paper already has wins), suggestions move,
    # and the kept paper's Reproduce goal wins
    c.execute("UPDATE OR IGNORE experiment_papers SET paper_id = ? WHERE paper_id = ?", (dst, src))
    c.execute("DELETE FROM experiment_papers WHERE paper_id = ?", (src,))
    c.execute("UPDATE OR IGNORE mechanism_suggestions SET paper_id = ? WHERE paper_id = ?", (dst, src))
    c.execute(
        "INSERT OR IGNORE INTO reproduce_goals(paper_id, status, note, started_at, done_at) "
        "SELECT ?, status, note, started_at, done_at FROM reproduce_goals WHERE paper_id = ?",
        (dst, src),
    )
    c.execute("DELETE FROM papers WHERE id = ?", (src,))
    from paperpath.services import steps

    steps.reopen_unmet(c, [dst])  # progress may have moved onto a primary paper (M10a)
    focus.reattribute(c, [dst])


# ---- removal ----------------------------------------------------------------------------------------
def remove_from_library(c: sqlite3.Connection, settings: Settings, paper_id: int) -> list[str]:
    """Un-library a paper: managed copies are deleted, your own files are left alone (and ignored by
    the watcher from now on). The paper row, its annotations and reading progress stay, so adding it
    back brings them back. Returns the files that were deleted."""
    deleted: list[str] = []
    rows = c.execute(
        "SELECT id, path, sha256, source FROM paper_files WHERE paper_id = ?", (paper_id,)
    ).fetchall()
    ignored = set(
        json.loads(
            (
                c.execute("SELECT value_json FROM settings WHERE key = 'library_ignored_sha256'").fetchone()
                or ["[]"]
            )[0]
        )
    )
    for _fid, path, sha, source in rows:
        p = Path(path)
        if managed(settings, p):
            if safe_unlink(settings, p):
                deleted.append(str(p))
            for extra in p.parent.glob("*.annotated.pdf"):
                if safe_unlink(settings, extra):
                    deleted.append(str(extra))
        if source == "watched":
            ignored.add(sha)
    c.execute("DELETE FROM paper_files WHERE paper_id = ?", (paper_id,))
    c.execute("UPDATE papers SET is_in_library = 0, updated_at = ? WHERE id = ?", (now(), paper_id))
    c.execute(
        "INSERT INTO settings(key, value_json, updated_at) VALUES ('library_ignored_sha256', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (json.dumps(sorted(ignored)), now()),
    )
    return deleted
