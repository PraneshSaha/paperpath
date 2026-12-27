"""Volumes (docs/phases/M9c.md): named folders on this Mac that runs and notebook sessions attach, read-only or
read-write, and that keep immutable versions.

A volume is `~/.paperpath/volumes/<vol-id>/` holding `v<n>/` trees and their `v<n>.json` manifests. Versions are
APFS clones (`cp -c`), or full copies where clones aren't available; never hardlinks, so a run overwriting a file
in place can't change an older version (§R 5). A run works on its own clone in `work/<lease>/`: read-write, that
clone becomes the run-end version; read-only, it is dropped. Paths are only ever built from validated ids.
Nothing here deletes recursively except `_purge`, which removes one named entry of `volumes/.trash/`.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import errno
import fnmatch
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ID = re.compile(r"vol-[0-9a-f]{12}")
NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
LEASE = re.compile(r"(run|val|nbs)-[0-9a-f]{12}")
_TRASH_NAME = re.compile(
    r"vol-[0-9a-f]{12}(-v\d+|-work-(run|val|nbs)-[0-9a-f]{12}|-staging)?-\d{8}T\d{6}-[0-9a-f]{6}"
)
MAX_FILES = 100_000
MAX_FILE = 20 * 1024**3
QUOTA_BYTES = int(float(os.environ.get("PAPERPATH_VOLUME_QUOTA_GB", "40")) * 1024**3)
CHECKPOINTS = "*.pt|*.pth|*.ckpt|*.safetensors"
DISK_MARGIN = 1024**3


class VolumeError(Exception):
    def __init__(self, msg: str, status: int = 422) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- names and paths ---------------------------------------------------------------------------------
def check_id(vid: str) -> str:
    if not isinstance(vid, str) or not ID.fullmatch(vid):
        raise VolumeError("Bad volume id.", 404)
    return vid


def check_name(name: str) -> str:
    n = (name or "").strip()
    if not NAME.fullmatch(n):
        raise VolumeError(
            "A volume name is lowercase letters, digits and dashes, starts with a letter, at most 40 characters."
        )
    return n


def env_name(name: str) -> str:
    """The variable a run reads the volume's path from: `gridpool-ckpts` → `PP_VOL_GRIDPOOL_CKPTS`."""
    return "PP_VOL_" + check_name(name).upper().replace("-", "_")


def root(home: Path) -> Path:
    return home / "volumes"


def vdir(home: Path, vid: str) -> Path:
    return root(home) / check_id(vid)


def version_dir(home: Path, vid: str, n: int) -> Path:
    return vdir(home, vid) / f"v{int(n)}"


def manifest_path(home: Path, vid: str, n: int) -> Path:
    return vdir(home, vid) / f"v{int(n)}.json"


def work_dir(home: Path, vid: str, lease: str) -> Path:
    if not LEASE.fullmatch(lease):
        raise VolumeError("Bad run or session id.")
    return vdir(home, vid) / "work" / lease


def _staging(home: Path) -> Path:
    d = root(home) / ".staging" / secrets.token_hex(6)
    d.parent.mkdir(parents=True, exist_ok=True)
    return d


# ---- trees ---------------------------------------------------------------------------------------------
_CLONES: dict[str, bool] = {}


def can_clone(home: Path) -> bool:
    """Whether `cp -c` makes copy-on-write clones on the volumes' disk (APFS), probed once per process."""
    key = str(root(home))
    if key not in _CLONES:
        r = root(home)
        r.mkdir(parents=True, exist_ok=True)
        a, b = r / f".probe-{secrets.token_hex(4)}", r / f".probe-{secrets.token_hex(4)}"
        try:
            a.write_bytes(b"x")
            ok = subprocess.run(["cp", "-c", str(a), str(b)], capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        finally:
            for p in (a, b):
                with contextlib.suppress(OSError):
                    p.unlink()
        _CLONES[key] = ok
    return _CLONES[key]


def scrub(tree: Path) -> None:
    """Leave only directories and regular files: symlinks, sockets and devices are removed (one by one)."""
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        for name in list(dirnames):
            p = Path(dirpath) / name
            if p.is_symlink():
                p.unlink()
                dirnames.remove(name)
        for name in filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                p.unlink()


def tree_bytes(tree: Path) -> int:
    total = 0
    for dirpath, _d, filenames in os.walk(tree, followlinks=False):
        for name in filenames:
            with contextlib.suppress(OSError):
                st = os.lstat(Path(dirpath) / name)
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
    return total


def _room_for(home: Path, nbytes: int) -> None:
    """Stop with a sentence before a full copy would fill the disk (§R 8)."""
    free = shutil.disk_usage(root(home)).free
    if nbytes + DISK_MARGIN > free:
        raise VolumeError(
            f"Not enough free disk for this copy ({nbytes / 1024**3:.1f} GB needed, {free / 1024**3:.1f} GB free).",
            409,
        )


CHUNK = 8 << 20
CLONE_NOFOLLOW = 0x0001  # clonefile(2): clone a link as a link (then refused below), never its target
_libc: Any = None


def _clonefile(src: Path, dst: Path) -> bool:
    """An APFS clone of one file (instant, no extra space); False where clones don't work (another disk,
    not macOS)."""
    global _libc
    if not hasattr(os, "uname") or os.uname().sysname != "Darwin":
        return False
    if _libc is None:
        _libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    return _libc.clonefile(os.fsencode(src), os.fsencode(dst), CLONE_NOFOLLOW) == 0  # type: ignore[no-any-return]


def clone_file(src: Path, dst: Path, on_chunk: Callable[[int], None] | None = None) -> int:
    """`dst` (new) as a copy of the regular file `src`, never following a link: a clone where the disk
    allows, else a chunked copy opened with O_NOFOLLOW whose size and mtime must not move while it's read
    (retried once, then 409). `on_chunk(n)` hears every n bytes done (a clone is one call) and may raise to
    stop. Mode gains u+rw, mtime is kept. Returns the size copied. The one file copy (volume adds, forks)."""
    for attempt in (0, 1):
        if _clonefile(src, dst):
            st = os.lstat(dst)
            if not stat.S_ISREG(st.st_mode):
                dst.unlink()
                raise VolumeError(f"{src.name} isn't a regular file, so it isn't copied.", 409)
            if on_chunk:
                on_chunk(st.st_size)
            break
        if _copy_nofollow(src, dst, on_chunk):
            break
        dst.unlink(missing_ok=True)
        if attempt:
            raise VolumeError(f"{src.name} changed while it was copied: try again.", 409)
    st = os.lstat(dst)
    if not stat.S_ISREG(st.st_mode):
        dst.unlink()
        raise VolumeError(f"{src.name} isn't a regular file, so it isn't copied.", 409)
    dst.chmod(stat.S_IMODE(st.st_mode) | stat.S_IWUSR | stat.S_IRUSR)
    return st.st_size


def _copy_nofollow(src: Path, dst: Path, on_chunk: Callable[[int], None] | None) -> bool:
    """One chunked copy; False when the source moved (size or mtime) while it was read."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        if e.errno == errno.ELOOP:  # a link
            raise VolumeError(f"{src.name} is a link, so it isn't copied.", 409) from None
        raise
    with os.fdopen(fd, "rb") as r:
        before = os.fstat(r.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise VolumeError(f"{src.name} isn't a regular file, so it isn't copied.", 409)
        wfd = os.open(
            dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, stat.S_IMODE(before.st_mode) | 0o600
        )
        with os.fdopen(wfd, "wb") as w:
            while chunk := r.read(CHUNK):
                w.write(chunk)
                if on_chunk:
                    on_chunk(len(chunk))
        after = os.stat(src, follow_symlinks=False)
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        return False
    os.utime(dst, ns=(before.st_atime_ns, before.st_mtime_ns), follow_symlinks=False)
    return True


def clone_tree(home: Path, src: Path, dst: Path) -> None:
    """`dst` (new) as a copy of `src`: an APFS clone (instant, shares blocks until either side writes), else a
    full copy. Symlinks never survive."""
    if dst.exists():
        raise VolumeError("The copy's folder exists already.", 409)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir() and can_clone(home):
        r = subprocess.run(
            ["cp", "-c", "-R", "-p", str(src), str(dst)], capture_output=True, text=True, timeout=3600
        )
        if r.returncode != 0:
            raise VolumeError(f"Copying the volume failed: {r.stderr.strip()[:300]}", 500)
    elif src.is_dir():
        _room_for(home, tree_bytes(src))
        shutil.copytree(src, dst, symlinks=True)
    else:
        dst.mkdir()
    writable(dst)
    scrub(dst)


def writable(tree: Path) -> None:
    """Add u+w to every folder and regular file: a clone of a (read-only) version is meant to be written."""
    for dirpath, _dirnames, filenames in os.walk(tree, followlinks=False):
        d = Path(dirpath)
        d.chmod(stat.S_IMODE(os.lstat(d).st_mode) | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRUSR)
        for name in filenames:
            p = d / name
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode):
                p.chmod(stat.S_IMODE(st.st_mode) | stat.S_IWUSR | stat.S_IRUSR)


def set_read_only(tree: Path, on: bool) -> None:
    """A read-only attachment's clone: nothing in it can be changed or added (§c.3); undone before it's dropped."""
    for dirpath, _dirnames, filenames in os.walk(tree, followlinks=False):
        for name in filenames:
            p = Path(dirpath) / name
            p.chmod(0o444 if on else 0o644)
        Path(dirpath).chmod(0o555 if on else 0o755)


def manifest(
    tree: Path, prev: dict[str, Any] | None = None, tick: Callable[[int], None] | None = None
) -> dict[str, Any]:
    """Regular files with size, mtime_ns and sha256; a file is re-hashed only when its size or mtime changed
    against `prev`. Caps: 100 000 files, 20 GB per file. `tick(bytes)` after each file hashed."""
    known = {f["path"]: f for f in (prev or {}).get("files", [])}
    files: list[dict[str, Any]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size > MAX_FILE:
                raise VolumeError(
                    f"{p.relative_to(tree)} is over {MAX_FILE // 1024**3} GB, the most a volume file can be."
                )
            rel = p.relative_to(tree).as_posix()
            old = known.get(rel)
            if old and old["size"] == st.st_size and old["mtime_ns"] == st.st_mtime_ns:
                digest = old["sha256"]
            else:
                h = hashlib.sha256()
                with p.open("rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                digest = h.hexdigest()
                if tick:
                    tick(st.st_size)
            files.append({"path": rel, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": digest})
            total += st.st_size
            if len(files) > MAX_FILES:
                raise VolumeError(f"A volume holds at most {MAX_FILES:,} files.")
    return {"files": files, "count": len(files), "bytes": total}


def read_manifest(home: Path, vid: str, n: int) -> dict[str, Any]:
    p = manifest_path(home, vid, n)
    return json.loads(p.read_text()) if p.is_file() else {"files": [], "count": 0, "bytes": 0}


def _trash(home: Path, path: Path, label: str) -> Path:
    """Move one named folder or file aside into `volumes/.trash/` (§c.8); `_purge` then removes that entry."""
    t = root(home) / ".trash"
    t.mkdir(parents=True, exist_ok=True)
    dst = t / f"{label}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(3)}"
    os.replace(path, dst)
    return dst


def _purge(home: Path, entry: Path) -> None:
    """Remove one entry of `volumes/.trash/`, checked by name and place before anything is deleted."""
    t = (root(home) / ".trash").resolve()
    if entry.parent.resolve() != t or not _TRASH_NAME.fullmatch(entry.name) or entry.is_symlink():
        raise VolumeError(f"Refusing to delete {entry}: not a volumes trash entry.", 500)
    log.info("volumes: deleting %s", entry)
    if entry.is_dir():
        set_read_only(entry, False)
        shutil.rmtree(entry)
    else:
        entry.unlink()


def discard_staging(home: Path, path: Path) -> None:
    """Drop an unused staging tree (`volumes/.staging/<hex>`), checked by place and name first."""
    if path.parent.resolve() != (root(home) / ".staging").resolve() or not re.fullmatch(
        r"[0-9a-f]{12}", path.name
    ):
        raise VolumeError(f"Refusing to delete {path}: not a volumes staging folder.", 500)
    if path.exists():
        _purge(home, _trash(home, path, "vol-000000000000-staging"))


def discard(home: Path, path: Path, label: str) -> None:
    if path.exists():
        if path.is_dir() and not path.is_symlink():
            set_read_only(
                path, False
            )  # a read-only clone can't be moved to another folder until it's writable
        _purge(home, _trash(home, path, label))


# ---- versions ------------------------------------------------------------------------------------------
def latest(c: sqlite3.Connection, vid: str) -> int | None:
    r = c.execute("SELECT MAX(n) FROM volume_versions WHERE volume_id = ?", (vid,)).fetchone()
    return int(r[0]) if r and r[0] is not None else None


def commit_version(c: sqlite3.Connection, home: Path, vid: str, tree: Path, man: dict[str, Any], *,
                   run_id: str | None = None, session_id: str | None = None, note: str | None = None) -> int:  # fmt: skip
    """`tree` (scrubbed, its manifest made outside the transaction) becomes the next version: a rename."""
    n = (latest(c, vid) or 0) + 1
    d = version_dir(home, vid, n)
    d.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tree, d)
    set_read_only(d, True)  # a version never changes (Finder, a stray script); clones of it are made writable
    manifest_path(home, vid, n).write_text(json.dumps(man))
    c.execute(
        "INSERT INTO volume_versions(volume_id, n, files, bytes, run_id, session_id, note, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (vid, n, man["count"], man["bytes"], run_id, session_id, note, _now()),
    )
    return n


def pinned(c: sqlite3.Connection, vid: str) -> set[int]:
    """Versions never pruned: pinned ones and every version a live attachment started from."""
    out = {
        r[0] for r in c.execute("SELECT n FROM volume_versions WHERE volume_id = ? AND pinned = 1", (vid,))
    }
    out |= {r[0] for r in c.execute(
        "SELECT version_in FROM volume_attachments WHERE volume_id = ? AND state != 'released'", (vid,))}  # fmt: skip
    return out


def prune(c: sqlite3.Connection, home: Path, vid: str) -> list[int]:
    """Drop versions beyond the newest `keep_versions`, except pinned ones. Returns the dropped numbers."""
    keep = c.execute("SELECT keep_versions FROM volumes WHERE id = ?", (vid,)).fetchone()
    if not keep:
        return []
    ns = [
        r[0] for r in c.execute("SELECT n FROM volume_versions WHERE volume_id = ? ORDER BY n DESC", (vid,))
    ]
    hold = set(ns[: int(keep[0])]) | pinned(c, vid)
    dropped = [n for n in ns if n not in hold]
    for n in dropped:
        c.execute("DELETE FROM volume_versions WHERE volume_id = ? AND n = ?", (vid, n))
        discard(home, version_dir(home, vid, n), f"{vid}-v{n}")
        with contextlib.suppress(FileNotFoundError):
            manifest_path(home, vid, n).unlink()
    return dropped


# ---- adding files (§c.12): one add per volume at a time, in this process -------------------------------
ADDS: dict[str, dict[str, Any]] = {}  # str(vdir) → the add's state: running, or the last one's outcome


def add_state(home: Path, vid: str) -> dict[str, Any] | None:
    return ADDS.get(str(vdir(home, vid)))


def adding(home: Path, vid: str) -> bool:
    st = add_state(home, vid)
    return bool(st and st["state"] == "running")


def writer_of(c: sqlite3.Connection, vid: str) -> str | None:
    r = c.execute(
        "SELECT COALESCE(run_id, session_id) FROM volume_attachments WHERE volume_id = ? AND mode = 'rw' AND state != 'released'",
        (vid,),
    ).fetchone()
    return r[0] if r else None


# ---- volumes -------------------------------------------------------------------------------------------
def _row(c: sqlite3.Connection, vid: str) -> dict[str, Any]:
    r = c.execute(
        "SELECT id, name, env_name, keep_versions, checkpoint_glob, created_at, archived_at FROM volumes WHERE id = ?",
        (check_id(vid),),
    ).fetchone()
    if not r or r[6]:
        raise VolumeError("No such volume.", 404)
    return dict(
        zip(
            ("id", "name", "env_name", "keep_versions", "checkpoint_glob", "created_at", "archived_at"),
            r,
            strict=True,
        )
    )


def prepare_tree(home: Path, src: Path | None) -> tuple[Path, dict[str, Any]]:
    """A staging copy of `src` (or an empty folder) and its manifest, made outside any transaction."""
    st = _staging(home)
    if src is not None and src.is_dir():
        clone_tree(home, src, st)
    else:
        st.mkdir(parents=True)
    return st, manifest(st)


def create(c: sqlite3.Connection, home: Path, name: str, staged: tuple[Path, dict[str, Any]], *,
           run_id: str | None = None, note: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A new volume whose first version is the staged tree (empty, or a run's outputs)."""
    n = check_name(name)
    env = env_name(n)
    if c.execute(
        "SELECT 1 FROM volumes WHERE archived_at IS NULL AND (name = ? OR env_name = ?)", (n, env)
    ).fetchone():
        raise VolumeError(f"A volume named {n} exists already.", 409)
    vid = "vol-" + secrets.token_hex(6)
    c.execute("INSERT INTO volumes(id, name, env_name, created_at) VALUES (?,?,?,?)", (vid, n, env, _now()))
    tree, man = staged
    commit_version(c, home, vid, tree, man, run_id=run_id, note=note)
    return view(c, home, vid)


def outputs_source(c: sqlite3.Connection, home: Path, rid: str) -> Path:
    """Where a run's outputs are on this Mac: the run folder (a local run's, in full) or the copy kept with
    the experiment (at most 200 MB of a remote run's)."""
    from paperpath.services import experiments as ex

    r = c.execute("SELECT experiment_id, status FROM impl_runs WHERE id = ?", (rid,)).fetchone()
    if not r or not r[0]:
        raise VolumeError("No such experiment run.", 404)
    if r[1] in ("queued", "provisioning", "running"):
        raise VolumeError("The run is still going: keep its outputs once it ends.", 409)
    for p in (ex.run_dir_for(home, rid) / "outputs", ex.folder(home, r[0]) / "runs" / rid / "outputs"):
        if p.is_dir() and not p.is_symlink():
            return p
    raise VolumeError("This run has no outputs on this Mac.", 404)


def _top(man: dict[str, Any]) -> list[dict[str, Any]]:
    tops: dict[str, dict[str, Any]] = {}
    for f in man.get("files", []):
        head, _, rest = f["path"].partition("/")
        t = tops.setdefault(head, {"name": head + ("/" if rest else ""), "files": 0, "bytes": 0})
        t["files"] += 1
        t["bytes"] += f["size"]
    return sorted(tops.values(), key=lambda t: -t["bytes"])[:50]


def view(c: sqlite3.Connection, home: Path, vid: str) -> dict[str, Any]:
    v = _row(c, vid)
    versions = [
        dict(
            zip(
                ("n", "files", "bytes", "state", "run_id", "session_id", "note", "pinned", "created_at"),
                r,
                strict=True,
            )
        )
        for r in c.execute(
            "SELECT n, files, bytes, state, run_id, session_id, note, pinned, created_at FROM volume_versions "
            "WHERE volume_id = ? ORDER BY n DESC",
            (vid,),
        )
    ]
    for x in versions:
        x["pinned"] = bool(x["pinned"])
    hold = pinned(c, vid)
    for x in versions:
        x["held"] = x["n"] in hold
    last = versions[0] if versions else None
    used = c.execute(
        "SELECT run_id, session_id, mode, state, created_at FROM volume_attachments WHERE volume_id = ? "
        "ORDER BY created_at DESC LIMIT 1",
        (vid,),
    ).fetchone()
    writer = writer_of(c, vid)
    return {
        **v,
        "latest": last["n"] if last else None,
        "files": last["files"] if last else 0,
        "bytes": last["bytes"] if last else 0,
        "versions": versions,
        "top": _top(read_manifest(home, vid, last["n"])) if last else [],
        "last_used": dict(zip(("run_id", "session_id", "mode", "state", "at"), used, strict=True))
        if used
        else None,
        "writer": writer,
        "adding": add_state(home, vid),
        "checkpoint": find_checkpoint(read_manifest(home, vid, last["n"]), v["checkpoint_glob"])
        if last
        else None,
    }


def listing(c: sqlite3.Connection, home: Path) -> dict[str, Any]:
    vols = [
        view(c, home, r[0])
        for r in c.execute("SELECT id FROM volumes WHERE archived_at IS NULL ORDER BY name")
    ]
    total = sum(v["bytes"] for v in vols)
    return {"volumes": vols, "bytes": total, "quota": QUOTA_BYTES, "clones": can_clone(home)}


def update(c: sqlite3.Connection, home: Path, vid: str, body: dict[str, Any]) -> None:
    _row(c, vid)
    if "keep_versions" in body:
        k = int(body["keep_versions"])
        if not 1 <= k <= 50:
            raise VolumeError("Keep between 1 and 50 versions.")
        c.execute("UPDATE volumes SET keep_versions = ? WHERE id = ?", (k, vid))
    if "checkpoint_glob" in body:
        g = (body["checkpoint_glob"] or "").strip()
        if len(g) > 200 or "/" in g:
            raise VolumeError("The checkpoint pattern is file names like *.pt|*.ckpt (no folders).")
        c.execute("UPDATE volumes SET checkpoint_glob = ? WHERE id = ?", (g or None, vid))
    if "pin" in body:
        c.execute("UPDATE volume_versions SET pinned = ? WHERE volume_id = ? AND n = ?",
                  (1 if body["pin"].get("on") else 0, vid, int(body["pin"]["n"])))  # fmt: skip
    prune(c, home, vid)


def remove(c: sqlite3.Connection, home: Path, vid: str) -> None:
    """Delete a volume and its files. Refused while a run or notebook has it attached."""
    v = _row(c, vid)
    if adding(home, vid):
        raise VolumeError(f"Files are being added to {v['name']}: stop that or wait for it first.", 409)
    if c.execute(
        "SELECT 1 FROM volume_attachments WHERE volume_id = ? AND state != 'released'", (vid,)
    ).fetchone():
        raise VolumeError(f"{v['name']} is attached to a live run or notebook: stop it first.", 409)
    c.execute("DELETE FROM experiment_volumes WHERE volume_id = ?", (vid,))
    c.execute("DELETE FROM volume_versions WHERE volume_id = ?", (vid,))
    c.execute("UPDATE volumes SET archived_at = ? WHERE id = ?", (_now(), vid))
    discard(home, vdir(home, vid), vid)


# ---- checkpoints (Continue from, §c.5) -----------------------------------------------------------------
def find_checkpoint(man: dict[str, Any], pattern: str | None = None) -> str | None:
    """The newest complete checkpoint in a version: a file matching the pattern, or a `checkpoint-*/` folder
    with a `.complete` file; nothing inside a `checkpoint-*/` folder that lacks one (torn), no `*.tmp`."""
    pats = [p for p in (pattern or CHECKPOINTS).split("|") if p]
    files = man.get("files", [])
    complete = {
        f["path"].rsplit("/", 1)[0]: f["mtime_ns"]
        for f in files
        if f["path"].endswith("/.complete") and fnmatch.fnmatch(f["path"].rsplit("/", 2)[-2], "checkpoint-*")
    }
    cands: list[tuple[int, str]] = [(t, d) for d, t in complete.items()]
    for f in files:
        parts = f["path"].split("/")
        if any(fnmatch.fnmatch(p, "checkpoint-*") for p in parts[:-1]) or parts[-1].endswith(".tmp"):
            continue
        if any(fnmatch.fnmatch(parts[-1], p) for p in pats):
            cands.append((f["mtime_ns"], f["path"]))
    return max(cands)[1] if cands else None


# ---- attachments ---------------------------------------------------------------------------------------
def experiment_volumes(c: sqlite3.Connection, eid: str) -> list[dict[str, Any]]:
    out = []
    for r in c.execute(
        "SELECT ev.volume_id, ev.mode, v.name, v.env_name FROM experiment_volumes ev JOIN volumes v ON v.id = ev.volume_id "
        "WHERE ev.experiment_id = ? AND v.archived_at IS NULL ORDER BY v.name",
        (eid,),
    ).fetchall():
        last = c.execute(
            "SELECT n, files, bytes FROM volume_versions WHERE volume_id = ? ORDER BY n DESC LIMIT 1", (r[0],)
        ).fetchone()
        out.append({"volume_id": r[0], "mode": r[1], "name": r[2], "env_name": r[3],
                    "latest": last[0] if last else None, "files": last[1] if last else 0,
                    "bytes": last[2] if last else 0, "writer": writer_of(c, r[0])})  # fmt: skip
    return out


def set_experiment_volumes(c: sqlite3.Connection, eid: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """The volumes an experiment's runs attach by default. Warns (never refuses) over the quota (§R 8)."""
    seen: set[str] = set()
    for it in items:
        vid = check_id(str(it.get("volume_id")))
        if it.get("mode") not in ("ro", "rw"):
            raise VolumeError("Attach a volume read-only (ro) or read-write (rw).")
        if vid in seen:
            raise VolumeError("A volume is attached once.")
        seen.add(vid)
        _row(c, vid)
    c.execute("DELETE FROM experiment_volumes WHERE experiment_id = ?", (eid,))
    for it in items:
        c.execute("INSERT INTO experiment_volumes(experiment_id, volume_id, mode) VALUES (?,?,?)",
                  (eid, it["volume_id"], it["mode"]))  # fmt: skip
    total = c.execute(
        "SELECT COALESCE(SUM(bytes), 0) FROM volume_versions vv JOIN volumes v ON v.id = vv.volume_id "
        "WHERE v.archived_at IS NULL AND vv.n = (SELECT MAX(n) FROM volume_versions WHERE volume_id = v.id)"
    ).fetchone()[0]
    warning = (
        f"Volumes hold {total / 1024**3:.1f} GB, over the {QUOTA_BYTES / 1024**3:.0f} GB you set aside."
        if total > QUOTA_BYTES
        else None
    )
    return {"volumes": experiment_volumes(c, eid), "warning": warning}


def attach(c: sqlite3.Connection, home: Path, *, run_id: str | None = None, session_id: str | None = None,
           eid: str, continue_from: dict[str, Any] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """In the transaction that inserts the run or session: one attachment per default volume of the
    experiment (and the Continue-from volume, read-write at its version). One writer per volume."""
    want = {v["volume_id"]: v["mode"] for v in experiment_volumes(c, eid)}
    pin: dict[str, int] = {}
    resume: dict[str, str] = {}
    if continue_from:
        vid = check_id(str(continue_from.get("volume_id")))
        v = _row(c, vid)
        n = int(continue_from.get("version") or latest(c, vid) or 0)
        if not c.execute("SELECT 1 FROM volume_versions WHERE volume_id = ? AND n = ?", (vid, n)).fetchone():
            raise VolumeError(f"{v['name']} has no version {n}.", 404)
        want[vid], pin[vid] = "rw", n
        resume[vid] = find_checkpoint(read_manifest(home, vid, n), v["checkpoint_glob"]) or ""
    out = []
    for vid, mode in want.items():
        v = _row(c, vid)
        if mode == "rw" and adding(home, vid):
            raise VolumeError(
                f"Files are being added to {v['name']}. Attach it read-only, or wait for that to finish.", 409
            )
        at = pin.get(vid) or latest(c, vid)
        if at is None:
            raise VolumeError(f"{v['name']} has no version yet.", 409)
        aid = "va-" + secrets.token_hex(6)
        try:
            c.execute(
                "INSERT INTO volume_attachments(id, run_id, session_id, volume_id, mount_name, mode, version_in, resume_from, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (aid, run_id, session_id, vid, v["name"], mode, at, resume.get(vid), _now()),
            )
        except sqlite3.IntegrityError:
            raise VolumeError(
                f"{v['name']} is being written by another run or notebook. Attach it read-only, or wait for that one to end.",
                409,
            ) from None
        out.append({"id": aid, "volume_id": vid, "name": v["name"], "env_name": v["env_name"], "mode": mode,
                    "version_in": at, "resume_from": resume.get(vid)})  # fmt: skip
    return out


_ATT = ("id", "volume_id", "name", "env_name", "mode", "version_in", "version_out", "resume_from", "state",
        "sync_state", "last_sync_at", "message")  # fmt: skip


def lease_attachments(c: sqlite3.Connection, lease: str) -> list[dict[str, Any]]:
    col = "session_id" if lease.startswith("nbs-") else "run_id"
    rows = c.execute(
        "SELECT a.id, a.volume_id, a.mount_name, v.env_name, a.mode, a.version_in, a.version_out, a.resume_from, a.state, "
        f"a.sync_state, a.last_sync_at, a.message FROM volume_attachments a JOIN volumes v ON v.id = a.volume_id WHERE a.{col} = ? "
        "ORDER BY a.mount_name",
        (lease,),
    )
    return [dict(zip(_ATT, r, strict=True)) for r in rows]


def prepare_local(home: Path, lease: str, atts: list[dict[str, Any]]) -> dict[str, str]:
    """Each attachment's clone for a run or kernel on this Mac, and the variables that point at them: the
    managed folder itself is never written (§c.3)."""
    env: dict[str, str] = {}
    for a in atts:
        w = work_dir(home, a["volume_id"], lease)
        if not w.exists():
            clone_tree(home, version_dir(home, a["volume_id"], a["version_in"]), w)
            if a["mode"] == "ro":
                set_read_only(w, True)
        env[a["env_name"]] = str(w)
        if a.get("resume_from") is not None:
            env["PP_RESUME_FROM"] = str(w / a["resume_from"]) if a["resume_from"] else str(w)
    return env


async def release_local(db: Any, home: Path, lease: str, *, note: str | None = None) -> list[dict[str, Any]]:
    """At the end of a run or kernel on this Mac: a read-write clone becomes the run-end version (then old
    versions are pruned); a read-only one is dropped. A failure keeps the clone and says where it is."""
    import asyncio

    with db.read() as c:
        atts = [a for a in lease_attachments(c, lease) if a["state"] != "released"]
    col = "session_id" if lease.startswith("nbs-") else "run_id"
    for a in atts:
        vid, w = a["volume_id"], work_dir(home, a["volume_id"], lease)
        try:
            if a["mode"] == "rw" and w.is_dir():
                await asyncio.to_thread(scrub, w)
                man = await asyncio.to_thread(manifest, w, read_manifest(home, vid, a["version_in"]))
                async with db.write() as c:
                    n = commit_version(c, home, vid, w, man, **{col: lease}, note=note)
                    c.execute(
                        "UPDATE volume_attachments SET version_out = ?, state = 'released', sync_state = ?, last_sync_at = ?, "
                        "message = ? WHERE id = ?",
                        (n, "partial" if note else "synced", _now(), note, a["id"]),
                    )
                    prune(c, home, vid)
            else:
                if w.exists():
                    await asyncio.to_thread(discard, home, w, f"{vid}-work-{lease}")
                ended_early = a["mode"] == "rw"  # its clone was never made: the run wrote nothing to it
                async with db.write() as c:
                    c.execute(
                        "UPDATE volume_attachments SET state = 'released', sync_state = ?, last_sync_at = ?, message = ? WHERE id = ?",
                        (None if ended_early else "synced", _now(),
                         "The run ended before the volume was ready; nothing changed." if ended_early else None, a["id"]),
                    )  # fmt: skip
        except Exception as e:  # keep the clone: nothing the run wrote is thrown away
            log.warning("volumes: releasing %s for %s failed", vid, lease, exc_info=True)
            async with db.write() as c:
                c.execute(
                    "UPDATE volume_attachments SET state = 'released', sync_state = 'failed', message = ? WHERE id = ?",
                    (
                        f"Couldn't keep {a['name']} as a new version ({e}); what the run wrote is in {w}.",
                        a["id"],
                    ),
                )
    with db.read() as c:
        return lease_attachments(c, lease)


async def release_stale(db: Any, home: Path) -> int:
    """After boot: attachments of runs and sessions that ended while PaperPath was closed (or crashed).
    Whatever a read-write one wrote is kept as a version marked partial (§c.6 lease lifecycle)."""
    with db.read() as c:
        rows = c.execute(
            "SELECT DISTINCT COALESCE(a.run_id, a.session_id) FROM volume_attachments a "
            "LEFT JOIN impl_runs r ON r.id = a.run_id LEFT JOIN notebook_sessions s ON s.id = a.session_id "
            "WHERE a.state != 'released' AND ((r.runner_id = 'local' AND r.status NOT IN ('queued','provisioning','running')) "
            "OR (s.runner_id = 'local' AND s.status = 'ended'))"
        ).fetchall()
    n = 0
    for (lease,) in rows:
        await release_local(
            db, home, lease, note="PaperPath closed during the run; what it had written is kept."
        )
        n += 1
    return n


def reveal(c: sqlite3.Connection, home: Path, vid: str, n: int | None = None) -> None:
    """Show a version's folder (the newest when `n` is missing) in Finder (read-only: a version never changes)."""
    from paperpath.services import desktop

    v = _row(c, vid)
    if n is None:
        n = latest(c, vid)
    elif not c.execute("SELECT 1 FROM volume_versions WHERE volume_id = ? AND n = ?", (vid, n)).fetchone():
        raise VolumeError(f"{v['name']} has no v{n} any more.", 404)
    if n is None:
        raise VolumeError(f"{v['name']} has no version yet.", 409)
    try:
        desktop.open_in_finder(version_dir(home, vid, n))
    except desktop.DesktopError as e:
        raise VolumeError(str(e), e.status) from None


def sweep(home: Path) -> int:
    """At boot: staging trees and trash entries left by a crash or a restart mid-add (nothing else writes
    there while PaperPath is closed). Each is checked by name and place before it's removed."""
    n = 0
    st = root(home) / ".staging"
    if st.is_dir():
        for p in sorted(st.iterdir()):
            if re.fullmatch(r"[0-9a-f]{12}", p.name) and not p.is_symlink():
                try:
                    if p.is_dir():
                        set_read_only(p, False)
                    discard_staging(home, p)
                    n += 1
                except (OSError, VolumeError):
                    log.warning("volumes: couldn't clear staging %s", p, exc_info=True)
    tr = root(home) / ".trash"
    if tr.is_dir():
        for p in sorted(tr.iterdir()):
            if _TRASH_NAME.fullmatch(p.name):
                try:
                    _purge(home, p)
                    n += 1
                except (OSError, VolumeError):
                    log.warning("volumes: couldn't clear trash %s", p, exc_info=True)
    return n


async def boot(db: Any, home: Path) -> None:
    """After boot: clear leftovers, then turn clones of runs that ended while PaperPath was closed into versions."""
    import asyncio

    await asyncio.to_thread(sweep, home)
    await release_stale(db, home)
