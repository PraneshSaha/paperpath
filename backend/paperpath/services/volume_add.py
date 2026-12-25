"""Adding files from this Mac to a volume (docs/phases/M9c.md §c.12): picked files and folders, or files
dropped in the page, become the volume's next version (the last version plus what was added).

One add per volume at a time (`volumes.ADDS`, registered in the same write that checks for a writer); while
it runs, read-write attaches and Remove are refused. The new tree is staged in `volumes/.staging/<hex>`:
a clone of the latest version, then each file copied in one by one (an APFS clone where it can be), so
Stop takes effect between files and leaves the volume as it was. Names are held to the rule the remote
sync keeps (`volume_sync.safe_rel`), so a later read-write run elsewhere can't drop them; a refused name
is reported, never silently lost. Zips are unzipped member by member with what's written counted (never
`extractall`): no absolute names, `..`, symlinks; size and file caps.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ctypes.util
import logging
import os
import re
import shutil
import stat
import threading
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path, PurePosixPath
from typing import Any

from paperpath.services import volume_sync as vs
from paperpath.services import volumes as vol

log = logging.getLogger(__name__)

INTO_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
SKIP_NAMES = {".DS_Store"}
SKIP_DIRS = {"__MACOSX"}
CHUNK = 8 << 20
SHOWN_REFUSED = 20


class Stopped(Exception):
    pass


# ---- names ---------------------------------------------------------------------------------------------
def check_into(into: str | None) -> str:
    """The folder inside the volume the files go in ("" = the top): relative, ≤ 3 deep, plain names."""
    s = (into or "").strip()
    if s.startswith("/"):
        raise vol.VolumeError("“Put them in” is a folder inside the volume, not a path on this Mac.")
    s = s.rstrip("/")
    if not s:
        return ""
    parts = s.split("/")
    if len(parts) > 3 or any(p in (".", "..") or not INTO_PART.fullmatch(p) for p in parts):
        raise vol.VolumeError(
            "“Put them in” is a folder name inside the volume: letters, digits, _ . - and at most three levels."
        )
    if parts[0] == ".pp-partial":
        raise vol.VolumeError("That folder name is PaperPath's own.")
    return "/".join(parts)


def name_ok(rel: str) -> bool:
    """A path inside the volume that every sync keeps (and not PaperPath's own `.pp-partial`)."""
    return vs.safe_rel(rel) == rel and rel.split("/", 1)[0] != ".pp-partial"


def skipped_name(rel: str) -> bool:
    parts = rel.split("/")
    return parts[-1] in SKIP_NAMES or any(p in SKIP_DIRS for p in parts[:-1])


def _join(*parts: str) -> str:
    return "/".join(p for p in parts if p)


# ---- sources on this Mac ---------------------------------------------------------------------------------
def _privacy(p: Path) -> vol.VolumeError:
    return vol.VolumeError(
        f"macOS didn't let PaperPath read {p}. Allow it in System Settings → Privacy & Security → Files and "
        "Folders (or Full Disk Access) for the app running PaperPath, then pick it again.",
        403,
    )


def source(home: Path, raw: str) -> Path:
    """A picked path, resolved (a picked symlink becomes what it points at). Refused: relative paths,
    missing ones, anything inside PaperPath's own folder, and things that aren't files or folders."""
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise vol.VolumeError(f"{raw} isn't a full path.")
    try:
        r = p.resolve(strict=True)
    except FileNotFoundError:
        raise vol.VolumeError(f"{raw} isn't there any more.", 404) from None
    except PermissionError:
        raise _privacy(p) from None
    if r.is_relative_to(home.resolve()):
        raise vol.VolumeError("Files already inside PaperPath's folder can't be added from there.", 422)
    if not (r.is_file() or r.is_dir()):
        raise vol.VolumeError(f"{raw} isn't a file or a folder.")
    return r


def _zip_members(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    return [m for m in z.infolist() if not m.is_dir() and not skipped_name(m.filename)]


def _zip_base(members: list[zipfile.ZipInfo], stem: str) -> str:
    """A zip whose members all sit in one top folder unzips as that folder; otherwise into `<stem>/`."""
    tops = {m.filename.split("/", 1)[0] for m in members}
    single = len(tops) == 1 and all("/" in m.filename for m in members)
    return "" if single else stem


def describe(home: Path, raw: str) -> dict[str, Any]:
    """What a picked file or folder holds (the drawer's list and summary): files, bytes, names that would be
    refused, and for a zip what unzipping gives."""
    p = source(home, raw)
    shown = str(p)
    with contextlib.suppress(ValueError):
        shown = "~/" + p.relative_to(Path.home()).as_posix()
    item: dict[str, Any] = {"name": p.name, "path": str(p), "display": shown, "folder": p.is_dir(),
                            "files": 0, "bytes": 0, "refused": [], "zip": None}  # fmt: skip
    refused: list[str] = []
    if p.is_dir():
        try:
            for rel, size in _walk(p):
                item["files"] += 1
                item["bytes"] += size
                if item["files"] > vol.MAX_FILES:
                    raise vol.VolumeError(
                        f"{shown} has more than {vol.MAX_FILES:,} files, the most a volume holds."
                    )
                if not name_ok(_join(p.name, rel)):
                    refused.append(_join(p.name, rel))
        except PermissionError:
            raise _privacy(p) from None
    else:
        try:
            item["files"], item["bytes"] = 1, p.stat().st_size
        except PermissionError:
            raise _privacy(p) from None
        if not name_ok(p.name):
            refused.append(p.name)
        if p.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(p) as z:
                    ms = _zip_members(z)
                    base = _zip_base(ms, p.stem)
                    top = base or (ms[0].filename.split("/", 1)[0] if ms else p.stem)
                    item["zip"] = {"files": len(ms), "bytes": sum(m.file_size for m in ms), "folder": top,
                                   "encrypted": any(m.flag_bits & 0x1 for m in ms)}  # fmt: skip
            except (zipfile.BadZipFile, OSError):
                item["zip"] = None
    item["refused"] = refused[:SHOWN_REFUSED]
    item["refused_count"] = len(refused)
    return item


def _walk(top: Path) -> list[tuple[str, int]]:
    """Regular files under `top` (symlinks and specials skipped, `.DS_Store` and `__MACOSX/` too)."""
    out: list[tuple[str, int]] = []
    for dirpath, dirnames, filenames in os.walk(top, followlinks=False, onerror=_raise):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink()
        )
        for name in sorted(filenames):
            if name in SKIP_NAMES:
                continue
            fp = Path(dirpath) / name
            st = os.lstat(fp)
            if stat.S_ISREG(st.st_mode):
                out.append((fp.relative_to(top).as_posix(), st.st_size))
    return out


def _raise(e: OSError) -> None:
    raise e


# ---- uploads (files dropped in the page) -----------------------------------------------------------------
UPLOADS: dict[str, dict[str, Any]] = {}  # upload id (its staging folder's name) → {vid, dir, files, bytes}


def new_upload(home: Path, vid: str) -> str:
    d = vol._staging(home)
    d.mkdir()
    UPLOADS[d.name] = {"vid": vid, "dir": d, "files": 0, "bytes": 0}
    return d.name


def _upload(vid: str, uid: str) -> dict[str, Any]:
    u = UPLOADS.get(uid) if re.fullmatch(r"[0-9a-f]{12}", uid or "") else None
    if not u or u["vid"] != vid:
        raise vol.VolumeError("That upload has ended: drop the files again.", 404)
    return u


async def write_upload(
    home: Path, vid: str, uid: str, rel: str, body: AsyncIterator[bytes], length: int | None
) -> int:
    """One dropped file, streamed into the upload's folder with the caps checked as it comes in."""
    u = _upload(vid, uid)
    if not name_ok(rel) or skipped_name(rel):
        raise vol.VolumeError(f"“{rel}” can't be kept in a volume (a name the syncs would drop).")
    if u["files"] + 1 > vol.MAX_FILES:
        raise vol.VolumeError(f"A volume holds at most {vol.MAX_FILES:,} files.")
    if length is not None:
        if length > vol.MAX_FILE:
            raise vol.VolumeError(
                f"{rel} is over {vol.MAX_FILE // 1024**3} GB, the most a volume file can be."
            )
        vol._room_for(home, length)
    dst = vs.inside(u["dir"], rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".pp-up")
    n = 0
    try:
        with tmp.open("wb") as f:
            async for chunk in body:
                n += len(chunk)
                if n > vol.MAX_FILE:
                    raise vol.VolumeError(
                        f"{rel} is over {vol.MAX_FILE // 1024**3} GB, the most a volume file can be."
                    )
                if n % (256 << 20) < len(chunk):  # about every 256 MB
                    vol._room_for(home, 0)
                f.write(chunk)
        os.replace(tmp, dst)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
    u["files"] += 1
    u["bytes"] += n
    return n


def drop_upload(home: Path, uid: str) -> None:
    u = UPLOADS.pop(uid, None)
    if u:
        vol.discard_staging(home, u["dir"])


# ---- copying ---------------------------------------------------------------------------------------------
_libc: Any = None


def _clone_file(src: Path, dst: Path) -> bool:
    """An APFS clone of one file (instant, no extra space); False where clones don't work (another disk)."""
    global _libc
    if not hasattr(os, "uname") or os.uname().sysname != "Darwin":
        return False
    if _libc is None:
        _libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    return _libc.clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0  # type: ignore[no-any-return]


class _Job:
    """One add's progress and its Stop, shared between the worker thread and the route."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        self.stop = threading.Event()
        self.added: set[str] = set()
        self.refused: list[str] = []
        self.files = 0

    def check(self) -> None:
        if self.stop.is_set():
            raise Stopped

    def tick(self, n: int) -> None:
        self.state["done"] = min(self.state["total"], self.state["done"] + n)


def _place(tree: Path, rel: str, job: _Job) -> Path | None:
    """Where `rel` goes in the staged tree, or None (refused, reported) — an existing file is replaced."""
    job.check()
    if not name_ok(rel):
        job.refused.append(rel)
        return None
    dst = vs.inside(tree, rel)
    if dst.is_dir() and not dst.is_symlink():
        job.refused.append(f"{rel} (a folder of that name is there)")
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    job.files += 1
    if job.files > vol.MAX_FILES:
        raise vol.VolumeError(f"A volume holds at most {vol.MAX_FILES:,} files.")
    return dst


def _copy(src: Path, dst: Path, job: _Job) -> None:
    size = src.stat().st_size
    if size > vol.MAX_FILE:
        raise vol.VolumeError(
            f"{src.name} is over {vol.MAX_FILE // 1024**3} GB, the most a volume file can be."
        )
    if not _clone_file(src, dst):
        with src.open("rb") as r, dst.open("wb") as w:
            while chunk := r.read(CHUNK):
                job.check()
                w.write(chunk)
                job.tick(len(chunk))
    else:
        job.tick(size)
    dst.chmod(stat.S_IMODE(dst.stat().st_mode) | stat.S_IWUSR | stat.S_IRUSR)


def _unzip(home: Path, zpath: Path, into: str, tree: Path, job: _Job) -> None:
    """Member by member, counting bytes written: no absolute names, `..`, symlinks; size, file and disk caps."""
    try:
        z = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise vol.VolumeError(f"{zpath.name} isn't a zip file that can be read.") from None
    with z:
        members = _zip_members(z)
        if any(m.flag_bits & 0x1 for m in members):
            raise vol.VolumeError(
                f"{zpath.name} is password-protected: unzip it yourself, then add the folder."
            )
        base = _join(into, _zip_base(members, PurePosixPath(zpath.name).stem))
        budget = shutil.disk_usage(vol.root(home)).free - vol.DISK_MARGIN
        for m in members:
            if stat.S_ISLNK(m.external_attr >> 16):
                job.refused.append(f"{m.filename} (a link inside the zip)")
                continue
            rel = _join(base, m.filename)
            dst = _place(tree, rel, job)
            if dst is None:
                continue
            tmp = dst.with_name(dst.name + ".pp-unzip")
            n = 0
            try:
                with z.open(m) as r, tmp.open("wb") as w:
                    while chunk := r.read(1 << 20):
                        job.check()
                        n += len(chunk)
                        budget -= len(chunk)
                        if n > vol.MAX_FILE:
                            raise vol.VolumeError(
                                f"{m.filename} unzips to over {vol.MAX_FILE // 1024**3} GB."
                            )
                        if budget < 0:
                            raise vol.VolumeError(
                                f"Unzipping {zpath.name} would fill the disk; nothing was added.", 409
                            )
                        w.write(chunk)
                        job.tick(len(chunk))
                os.replace(tmp, dst)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    tmp.unlink()
            job.added.add(rel)


def stage(home: Path, vid: str, latest: int | None, sources: list[Path], uploads: list[Path], into: str,
          unzip: bool, job: _Job) -> Path:  # fmt: skip
    """The next version's tree in staging: the latest version, plus each source copied in."""
    tree = vol._staging(home)
    try:
        if latest is not None:
            vol.clone_tree(home, vol.version_dir(home, vid, latest), tree)
        else:
            tree.mkdir(parents=True)
        for src in sources:
            if src.is_dir():
                for rel, _size in _walk(src):
                    r = _join(into, src.name, rel)
                    dst = _place(tree, r, job)
                    if dst is not None:
                        _copy(src / rel, dst, job)
                        job.added.add(r)
            elif unzip and src.suffix.lower() == ".zip":
                _unzip(home, src, into, tree, job)
            else:
                r = _join(into, src.name)
                dst = _place(tree, r, job)
                if dst is not None:
                    _copy(src, dst, job)
                    job.added.add(r)
        for up in uploads:  # dropped files: moved in, not copied (same disk)
            for rel, size in _walk(up):
                if unzip and rel.lower().endswith(".zip"):
                    parent = str(PurePosixPath(rel).parent)
                    _unzip(home, up / rel, _join(into, "" if parent == "." else parent), tree, job)
                    continue
                r = _join(into, rel)
                dst = _place(tree, r, job)
                if dst is not None:
                    os.replace(up / rel, dst)
                    job.tick(size)
                    job.added.add(r)
        vol.scrub(tree)
        return tree
    except BaseException:
        with contextlib.suppress(Exception):
            vol.discard_staging(home, tree)
        raise


# ---- the add -----------------------------------------------------------------------------------------------
JOBS: dict[str, _Job] = {}  # str(vdir) → the running add


def _estimate(sources: list[Path], uploads: list[Path], unzip: bool) -> int:
    total = 0
    for s in sources:
        if s.is_dir():
            total += sum(size for _r, size in _walk(s))
        elif unzip and s.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(s) as z:
                    total += sum(m.file_size for m in _zip_members(z))
            except zipfile.BadZipFile:
                total += s.stat().st_size
        else:
            total += s.stat().st_size
    for u in uploads:
        total += sum(size for _r, size in _walk(u))
    return total


async def start(
    rt: Any, vid: str, *, paths: list[str], uploads: list[str], into: str | None, unzip: bool
) -> dict[str, Any]:
    """Check everything, register the add in the same write that checks for a writer, then run it in the
    background. Returns its state."""
    home = Path(rt.settings.home)
    vol.check_id(vid)
    where = check_into(into)
    srcs = [await asyncio.to_thread(source, home, p) for p in paths]
    ups = [_upload(vid, u)["dir"] for u in uploads]
    if not srcs and not ups:
        raise vol.VolumeError("Pick or drop something to add.")
    est = await asyncio.to_thread(_estimate, srcs, ups, unzip)
    if not ups:  # dropped files are moved, not copied
        await asyncio.to_thread(vol._room_for, home, est)
    key = str(vol.vdir(home, vid))
    async with rt.db.write() as c:
        v = vol._row(c, vid)
        if w := vol.writer_of(c, vid):
            raise vol.VolumeError(f"{v['name']} is being written by {w}: add files once it ends.", 409)
        if vol.adding(home, vid):
            raise vol.VolumeError(f"Files are being added to {v['name']} already.", 409)
        n = vol.latest(c, vid)
        state: dict[str, Any] = {"state": "running", "phase": "copying", "done": 0, "total": max(1, est * 2),
                                 "from": n, "n": None, "message": None, "refused": [], "refused_count": 0,
                                 "dropped": [], "at": vol._now()}  # fmt: skip
        vol.ADDS[key] = state
    job = JOBS[key] = _Job(state)
    rt.parts.setdefault("volume_adds", {})[vid] = asyncio.create_task(
        _run(rt, vid, key, job, srcs, ups, uploads, where, unzip)
    )
    _publish(rt, vid, state)
    return state


def stop(home: Path, vid: str) -> dict[str, Any] | None:
    job = JOBS.get(str(vol.vdir(home, vid)))
    if job:
        job.stop.set()
    return vol.add_state(home, vid)


def _publish(rt: Any, vid: str, state: dict[str, Any]) -> None:
    rt.bus.publish(
        "volumes.add",
        volume_id=vid,
        **{k: state[k] for k in ("state", "phase", "done", "total", "n", "message")},
    )


async def _run(rt: Any, vid: str, key: str, job: _Job, srcs: list[Path], ups: list[Path], uploads: list[str],
               into: str, unzip: bool) -> None:  # fmt: skip
    home = Path(rt.settings.home)
    st = job.state

    async def ticker() -> None:
        last = -1
        while True:
            await asyncio.sleep(0.5)
            if st["done"] != last:
                last = st["done"]
                _publish(rt, vid, st)

    tk = asyncio.create_task(ticker())
    tree: Path | None = None
    try:
        tree = await asyncio.to_thread(stage, home, vid, st["from"], srcs, ups, into, unzip, job)
        st["phase"] = "checking"
        prev = vol.read_manifest(home, vid, st["from"]) if st["from"] is not None else None
        if prev:  # replaced files must be hashed again even when size and mtime match (clones keep mtimes)
            prev = {**prev, "files": [f for f in prev["files"] if f["path"] not in job.added]}
        man = await asyncio.to_thread(vol.manifest, tree, prev, job.tick)
        job.check()
        st["phase"] = "saving"
        async with rt.db.write() as c:
            v = vol._row(c, vid)
            if w := vol.writer_of(c, vid):  # can't happen (attach refuses meanwhile); never two writers
                raise vol.VolumeError(f"{v['name']} started being written by {w}; nothing was added.", 409)
            n = vol.commit_version(c, home, vid, tree, man, note="Added from this Mac")
            tree = None
            st["dropped"] = vol.prune(c, home, vid)
        st.update(state="done", n=n, done=st["total"])
    except Stopped:
        st.update(state="stopped", message="Stopped. Nothing was added; the volume is unchanged.")
    except (vol.VolumeError, OSError) as e:
        log.warning("volumes: adding to %s failed", vid, exc_info=True)
        st.update(state="failed", message=f"Nothing was added: {e}")
    except Exception as e:  # never leave the volume marked busy
        log.exception("volumes: adding to %s failed", vid)
        st.update(state="failed", message=f"Nothing was added: {e}")
    finally:
        tk.cancel()
        if tree is not None and tree.exists():
            with contextlib.suppress(Exception):
                await asyncio.to_thread(vol.discard_staging, home, tree)
        for u in uploads:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(drop_upload, home, u)
        st["refused"], st["refused_count"] = job.refused[:SHOWN_REFUSED], len(job.refused)
        JOBS.pop(key, None)
        rt.parts.get("volume_adds", {}).pop(vid, None)
        _publish(rt, vid, st)
        rt.bus.publish("volumes.changed", volume_id=vid)
