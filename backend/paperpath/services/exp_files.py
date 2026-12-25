"""The experiment workspace's files (docs/phases/M9a.md §9.11): one folder at a time for the file pane, an
entry's facts, reading a text file, an image's bytes, for the experiment folder and for a volume's version.

Every path goes through one check (`_parts`): no `..`, no dot parts, no `__pycache__`, and the file must be
a regular file reached without a link (`check_inside`, then `lstat`). Text is strict UTF-8 without NULs;
anything else is "not text" (415) and the page shows its facts instead. A volume's tree is built from its
version's manifest (versions never change, so the index is cached by volume and version), never by walking.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from paperpath.services import experiments as ex
from paperpath.services import volumes as vols

PAGE = 200  # entries per folder page; the pane asks for the next page with `offset`
MAX_PARTS = 32
MAX_IMAGE = 20 * 1024 * 1024
TEXT = (
    *ex.EDITABLE, ".log", ".ini", ".xml", ".html", ".htm", ".svg", ".tsv", ".js", ".ts", ".tsx", ".jsx",
    ".css", ".c", ".h", ".cc", ".cpp", ".hpp", ".rs", ".go", ".java", ".r", ".jl", ".lua", ".rb", ".sql",
    ".tex", ".bib", ".rst", ".ipynb",
)  # fmt: skip
IMAGES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
READ_ONLY_DIRS = ("runs", "outputs", "sessions", "volumes")  # written by runs and kernels, not here
Err = Callable[..., Exception]  # ExperimentError or VolumeError: (message, status)


def _parts(rel: str, err: Err) -> tuple[str, ...]:
    """The parts of a relative path, refused when any part is empty, `.`, `..`, a dot-name or a cache."""
    if rel in ("", "."):
        return ()
    if "\x00" in rel or "\\" in rel or rel.startswith("/"):
        raise err("That path isn't allowed here.")
    parts = tuple(rel.split("/"))
    if len(parts) > MAX_PARTS:
        raise err("That path is too deep.")
    for p in parts:
        if not p or p in (".", "..") or p.startswith(".") or p == "__pycache__":
            raise err("That path isn't allowed here.")
    return parts


def kind_of(name: str) -> str:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in IMAGES:
        return "image"
    return "text" if suffix in TEXT else "other"


def read_text(p: Path, err: Err) -> str:
    """A regular file's text: at most 1 MB, strict UTF-8 and no NUL bytes; else 413 or 415."""
    st = os.lstat(p)
    if not stat.S_ISREG(st.st_mode):
        raise err("That isn't a file.", 404)
    if st.st_size > ex.MAX_FILE:
        raise err("Files over 1 MB aren't shown here.", 413)
    data = p.read_bytes()
    if b"\x00" in data:
        raise err("That file isn't text.", 415)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise err("That file isn't text.", 415) from None


def read_image(p: Path, err: Err) -> tuple[bytes, str]:
    st = os.lstat(p)
    media = IMAGES.get(p.suffix.lower())
    if not stat.S_ISREG(st.st_mode) or not media:
        raise err("That isn't an image shown here.", 415)
    if st.st_size > MAX_IMAGE:
        raise err("Images over 20 MB aren't shown here.", 413)
    return p.read_bytes(), media


# ---- the experiment folder -----------------------------------------------------------------------------
def _exp_path(home: Path, eid: str, rel: str) -> tuple[Path, Path, tuple[str, ...]]:
    root = ex.folder(home, eid)
    parts = _parts(rel, ex.ExperimentError)
    p = root.joinpath(*parts)
    if not os.path.lexists(p):
        raise ex.ExperimentError("That file doesn't exist.", 404)
    ex.check_inside(root, p)
    return root, p, parts


def _in_snapshot(parts: tuple[str, ...], size: int | None, is_dir: bool) -> bool:
    """Whether runs and remote kernels get this path in their copy of the folder (`experiments.snapshot`),
    so an experiment-relative path reaches it there too."""
    if not parts or parts[0] in ex.SKIP_DIRS or "__pycache__" in parts:
        return not parts  # the folder itself is the working folder everywhere
    if is_dir:
        return True
    return not (parts[-1].endswith(".ipynb") and (size or 0) > ex.MAX_SNAPSHOT_NOTEBOOK)


def _exp_entry(parts: tuple[str, ...], st: os.stat_result, live: set[str]) -> dict[str, Any]:
    rel = "/".join(parts)
    read_only = bool(parts) and parts[0] in READ_ONLY_DIRS
    if stat.S_ISDIR(st.st_mode):
        return {"name": parts[-1] if parts else "", "path": rel, "kind": "dir", "read_only": read_only,
                "in_snapshot": _in_snapshot(parts, None, True)}  # fmt: skip
    kind = kind_of(rel)
    notebook = rel.endswith(".ipynb") and not read_only and len(parts) <= 3
    editable = False
    if not read_only and st.st_size <= ex.MAX_FILE:
        try:
            ex.safe_rel(rel)
            editable = True
        except ex.ExperimentError:
            pass
    return {
        "name": parts[-1],
        "path": rel,
        "kind": "notebook" if notebook else kind,
        "size": st.st_size,
        "editable": editable,
        "read_only": read_only,
        "renamable": not read_only and ex._renamable(rel),
        "kernel_live": rel in live,
        "in_snapshot": _in_snapshot(parts, st.st_size, False),
    }


def exp_entry(home: Path, eid: str, rel: str, live: set[str] | None = None) -> dict[str, Any]:
    _root, p, parts = _exp_path(home, eid, rel)
    st = os.lstat(p)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
        raise ex.ExperimentError("That isn't a file or a folder.", 404)
    return _exp_entry(parts, st, live or set())


def _page(entries: list[tuple[str, bool]], offset: int, limit: int) -> tuple[list[tuple[str, bool]], int]:
    entries.sort(key=lambda e: (not e[1], e[0].lower(), e[0]))  # folders first, then by name
    limit = max(1, min(limit, PAGE))
    return entries[offset : offset + limit], len(entries)


def exp_tree(
    home: Path, eid: str, rel: str = "", offset: int = 0, limit: int = PAGE, live: set[str] | None = None
) -> dict[str, Any]:
    """One folder of the experiment: folders first, at most `limit` entries from `offset`, and `more`."""
    root, p, parts = _exp_path(home, eid, rel)
    if not stat.S_ISDIR(os.lstat(p).st_mode):
        raise ex.ExperimentError("That isn't a folder.", 404)
    names: list[tuple[str, bool]] = []
    with os.scandir(p) as it:
        for d in it:
            if d.name.startswith(".") or d.name == "__pycache__" or d.is_symlink():
                continue
            if d.is_dir(follow_symlinks=False):
                names.append((d.name, True))
            elif d.is_file(follow_symlinks=False):
                names.append((d.name, False))
    page, total = _page(names, max(0, offset), limit)
    out = [_exp_entry((*parts, n), os.lstat(p / n), live or set()) for n, _d in page]
    return {"dir": "/".join(parts), "root": str(root), "entries": out, "total": total, "offset": offset,
            "more": max(0, total - offset - len(out))}  # fmt: skip


def exp_file(home: Path, eid: str, rel: str) -> Path:
    """A regular file in the experiment folder, checked (for reading text or an image)."""
    _root, p, parts = _exp_path(home, eid, rel)
    if not parts or not stat.S_ISREG(os.lstat(p).st_mode):
        raise ex.ExperimentError("That isn't a file.", 404)
    return p


# ---- a volume's version (from its manifest) --------------------------------------------------------------
@lru_cache(maxsize=16)
def _index(home: str, vid: str, n: int) -> dict[str, dict[str, Any]]:
    """Folder → {"dirs": {name: [files, bytes]}, "files": {name: size}} for one version (immutable)."""
    idx: dict[str, dict[str, Any]] = {"": {"dirs": {}, "files": {}}}
    for f in vols.read_manifest(Path(home), vid, n).get("files", []):
        parts = f["path"].split("/")
        for i in range(len(parts) - 1):
            parent = "/".join(parts[:i])
            here = "/".join(parts[: i + 1])
            idx.setdefault(here, {"dirs": {}, "files": {}})
            d = idx.setdefault(parent, {"dirs": {}, "files": {}})["dirs"].setdefault(parts[i], [0, 0])
            d[0] += 1
            d[1] += f["size"]
        idx.setdefault("/".join(parts[:-1]), {"dirs": {}, "files": {}})["files"][parts[-1]] = f["size"]
    return idx


def _version(c: sqlite3.Connection, vid: str, n: int | None) -> tuple[dict[str, Any], int]:
    v = vols._row(c, vid)
    have = vols.latest(c, vid)
    if have is None:
        raise vols.VolumeError(f"{v['name']} has no version yet.", 404)
    if n is None:
        return v, have
    if not c.execute("SELECT 1 FROM volume_versions WHERE volume_id = ? AND n = ?", (vid, n)).fetchone():
        raise vols.VolumeError(f"{v['name']} has no v{n} any more.", 404)
    return v, n


def _vol_entry(parts: tuple[str, ...], size: int | None, files: int | None = None) -> dict[str, Any]:
    rel = "/".join(parts)
    if size is None:
        return {"name": parts[-1] if parts else "", "path": rel, "kind": "dir", "read_only": True,
                "in_snapshot": False, "files": files}  # fmt: skip
    return {"name": parts[-1], "path": rel, "kind": kind_of(rel), "size": size, "editable": False,
            "read_only": True, "renamable": False, "kernel_live": False, "in_snapshot": False}  # fmt: skip


def _vol_head(v: dict[str, Any], home: Path, vid: str, n: int) -> dict[str, Any]:
    return {"volume_id": vid, "name": v["name"], "env_name": v["env_name"], "n": n,
            "root": str(vols.version_dir(home, vid, n))}  # fmt: skip


def vol_tree(
    c: sqlite3.Connection, home: Path, vid: str, rel: str = "", offset: int = 0, limit: int = PAGE,
    n: int | None = None,
) -> dict[str, Any]:  # fmt: skip
    v, n = _version(c, vid, n)
    parts = _parts(rel, vols.VolumeError)
    idx = _index(str(home), vid, n)
    here = idx.get("/".join(parts))
    if here is None:
        raise vols.VolumeError("That folder isn't in this version.", 404)
    names = [(d, True) for d in here["dirs"]] + [(f, False) for f in here["files"]]
    page, total = _page(names, max(0, offset), limit)
    out = [
        _vol_entry((*parts, name), None, here["dirs"][name][0])
        if is_dir
        else _vol_entry((*parts, name), here["files"][name])
        for name, is_dir in page
    ]
    return {**_vol_head(v, home, vid, n), "dir": "/".join(parts), "entries": out, "total": total,
            "offset": offset, "more": max(0, total - offset - len(out))}  # fmt: skip


def vol_entry(c: sqlite3.Connection, home: Path, vid: str, rel: str, n: int | None = None) -> dict[str, Any]:
    v, n = _version(c, vid, n)
    parts = _parts(rel, vols.VolumeError)
    idx = _index(str(home), vid, n)
    if "/".join(parts) in idx:
        parent = idx.get("/".join(parts[:-1]), {"dirs": {}})
        files = parent["dirs"].get(parts[-1], [0])[0] if parts else None
        e = _vol_entry(parts, None, files)
    else:
        size = idx.get("/".join(parts[:-1]), {"files": {}})["files"].get(parts[-1]) if parts else None
        if size is None:
            raise vols.VolumeError("That file isn't in this version.", 404)
        e = _vol_entry(parts, size)
    return {**_vol_head(v, home, vid, n), "entry": e}


def vol_file(c: sqlite3.Connection, home: Path, vid: str, rel: str, n: int | None = None) -> Path:
    """A file of a version, checked against its manifest and reached without a link."""
    _v, n = _version(c, vid, n)
    parts = _parts(rel, vols.VolumeError)
    if not parts:
        raise vols.VolumeError("That isn't a file.", 404)
    if parts[-1] not in _index(str(home), vid, n).get("/".join(parts[:-1]), {"files": {}})["files"]:
        raise vols.VolumeError("That file isn't in this version.", 404)
    root = vols.version_dir(home, vid, n)
    p = root.joinpath(*parts)
    ex.check_inside(root, p, vols.VolumeError)
    if not os.path.lexists(p) or not stat.S_ISREG(os.lstat(p).st_mode):
        raise vols.VolumeError("That file is missing from the version's folder.", 404)
    return p
