"""Volumes on an SSH host or a RunPod pod (docs/phases/M9c.md §c.3): a per-host cache of each volume (SSH), a
copy of it per run, syncs back while PaperPath is open and once at the end.

A pod is new for every run, so there's no cache there: each version goes straight into the run's copy
(`direct`), alongside the environment install, and the upload rate is kept for the next estimate.

On the host, under the runner folder:
- `volumes/<vol-id>/cache/`: the last version sent there (`volume_caches` says which); refreshed by
  `rsync -rt --delete` from the version on this Mac, so a second run with the same version sends nothing.
- `volwork/<run>/<vol-id>/`: the run's copy (read-write: a real copy; read-only: hard links where `cp -al`
  exists, made `a-w`). `PP_VOL_<NAME>` points at it; `runs/<run>/volumes/<name>` links to it.

Back to this Mac (read-write only): a helper lists the copy's regular files with the host's clock; files
quiet for `QUIET_S` (all of them at the end) are pulled with `rsync -rt --files-from` into the local staging
clone `volumes/<id>/work/<run>/`; the helper lists again and a file that changed meanwhile is dropped (pulled
next time). At the end the staging clone mirrors the host exactly (deletions too) and becomes the run-end
version. Every remote path is built from validated ids; every pulled path is checked to stay inside staging.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shlex
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from paperpath.runners import remote
from paperpath.services import volumes as vol

log = logging.getLogger(__name__)

SYNC_S = float(os.environ.get("PAPERPATH_VOLUME_SYNC_S", "600"))  # a pref with the UI step
QUIET_S = float(os.environ.get("PAPERPATH_VOLUME_QUIET_S", "60"))
SUPPORTED = ("ssh", "runpod")  # Modal gets volumes in its own step
FINAL_TRIES = 3

LIST_PY = r"""
import json, os, stat, sys, time
root = sys.argv[1]
out = []
for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
    for n in fns:
        p = os.path.join(dp, n)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out.append([os.path.relpath(p, root), st.st_size, st.st_mtime_ns])
print(json.dumps({"now_ns": time.time_ns(), "files": out}))
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def safe_rel(rel: Any) -> str | None:
    """A listed path we'll accept: relative, no `..`, no control characters (a hostile listing is dropped)."""
    if not isinstance(rel, str) or not rel or len(rel) > 1000 or any(ch in rel for ch in "\n\r\0\\"):
        return None
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts) or rel.startswith("./"):
        return None
    return p.as_posix()


def inside(root: Path, rel: str) -> Path:
    t = (root / rel).resolve()
    if not t.is_relative_to(root.resolve()):
        raise vol.VolumeError(f"{rel} isn't inside the volume.", 500)
    return t


def _work(t: remote.Target, lease: str, vid: str) -> str:
    vol.check_id(vid)
    if not vol.LEASE.fullmatch(lease):
        raise vol.VolumeError("Bad run id.")
    return f"{remote.qbase(t)}/volwork/{lease}/{vid}"


def rsync_pull(t: remote.Target, src_rel: str, dst: Path, files_from: Path) -> list[str]:
    """`rsync -rt` (never -a: no links, owners or devices from the host) of listed files only, resumable."""
    a = t.rsync_argv(t.remote(src_rel), str(dst) + "/")
    i = a.index("-a")
    a[i : i + 1] = ["-rt", f"--files-from={files_from}", "--partial-dir=.pp-partial"]
    return a


def rsync_push(t: remote.Target, src: Path, dst_rel: str) -> list[str]:
    """A version to the host's cache: `-rt --delete` (versions hold only folders and regular files). Versions
    are read-only here, so what arrives is too: `_writable` follows (macOS's rsync has no dependable --chmod)."""
    a = t.rsync_argv(str(src) + "/", t.remote(dst_rel), delete=True)
    a[a.index("-a")] = "-rt"
    return a


class VolumeSync:
    """One per driver: the cache lock per (runner, volume) and the sync steps for detached runs."""

    def __init__(self, drv: Any) -> None:
        self.drv = drv
        self.locks: dict[tuple[str, str], asyncio.Lock] = {}
        self.last: dict[str, float] = {}

    @property
    def db(self) -> Any:
        return self.drv.rt.db

    @property
    def home(self) -> Path:
        return Path(self.drv.home)

    def attachments(self, lease: str) -> list[dict[str, Any]]:
        with self.db.read() as c:
            return [a for a in vol.lease_attachments(c, lease) if a["state"] != "released"]

    # -- to the host --------------------------------------------------------------------------------
    async def attach(
        self, t: remote.Target, lease: str, runner_id: str, *, direct: bool = False
    ) -> dict[str, str]:
        """Send each attached version to the host's cache (if it isn't there), make the run's copies, and
        return the variables for run.json (paths relative to the run folder, which the wrapper resolves).
        `direct` (a pod): no cache; each version goes straight into the run's copy, once."""
        atts = self.attachments(lease)
        if not atts:
            return {}
        sizes = [x["bytes"] for x in self._sizes(atts)]
        need = sum(sizes)
        copies = 1 if direct else 2
        info = await remote.probe(t)
        free = int(info.get("free_kb") or 0) * 1024
        if free and need * copies + vol.DISK_MARGIN > free:
            raise vol.VolumeError(
                f"{t.host} has {free / 1024**3:.1f} GB free; the attached volumes need about {need * copies / 1024**3:.1f} GB.",
                409,
            )
        env: dict[str, str] = {}
        links: list[str] = []
        sent, t0 = 0, time.monotonic()
        for a, size in zip(atts, sizes, strict=True):
            vid, n = a["volume_id"], a["version_in"]
            if direct:  # a pod: straight into the run's copy
                self.drv.line(lease, f"Sending {a['name']} v{n} to {t.host}…")
                work = _work(t, lease, vid)
                await self._send(t, a, f"volwork/{lease}/{vid}/", work)
                if a["mode"] == "ro":
                    await self._read_only(t, a, work)
                else:
                    await self._writable(t, a, work)
                sent += size
            else:
                async with self.locks.setdefault((runner_id, vid), asyncio.Lock()):
                    await self._cached(t, lease, runner_id, a)
                    await self._copy(t, lease, a)
            if a["mode"] == "rw":  # the local staging clone the syncs pull into
                w = vol.work_dir(self.home, vid, lease)
                if not w.exists():
                    await asyncio.to_thread(vol.clone_tree, self.home, vol.version_dir(self.home, vid, n), w)
            rel = f"{{run}}/../../volwork/{lease}/{vid}"
            env[a["env_name"]] = rel
            if a.get("resume_from") is not None:
                env["PP_RESUME_FROM"] = rel + (f"/{a['resume_from']}" if a["resume_from"] else "")
            links.append(f"ln -sfn ../../../volwork/{lease}/{vid} {shlex.quote(a['name'])}")
        d = f"{remote.qbase(t)}/runs/{lease}/volumes"
        await remote.sh(t, f"mkdir -p {d} && cd {d} && " + " && ".join(links), timeout_s=30)
        if direct and sent >= 32 * 1024**2:  # enough to time: the rate the next estimate uses
            await self._measured(runner_id, sent / max(1e-3, time.monotonic() - t0))
        return env

    async def _send(self, t: remote.Target, a: dict[str, Any], dst_rel: str, dst_q: str) -> None:
        await remote.sh(t, f"mkdir -p {dst_q}", timeout_s=30)
        o = await remote.call(
            rsync_push(t, vol.version_dir(self.home, a["volume_id"], a["version_in"]), dst_rel),
            timeout_s=6 * 3600,
        )
        if o.returncode:
            raise remote.RemoteError(f"Sending {a['name']} to {t.host} failed: {o.stderr.strip()[-300:]}")

    async def _cached(self, t: remote.Target, lease: str, runner_id: str, a: dict[str, Any]) -> None:
        """The host's cache holds this version (sent only if it doesn't)."""
        vid, n = a["volume_id"], a["version_in"]
        with self.db.read() as c:
            r = c.execute(
                "SELECT version FROM volume_caches WHERE volume_id = ? AND runner_id = ?", (vid, runner_id)
            ).fetchone()
        if r and r[0] == n:
            self.drv.line(lease, f"{a['name']} v{n} is on {t.host} already.")
            return
        self.drv.line(lease, f"Sending {a['name']} v{n} to {t.host} (only what changed)…")
        cache = f"{remote.qbase(t)}/volumes/{vol.check_id(vid)}/cache"
        await self._send(t, a, f"volumes/{vid}/cache/", cache)
        # its folders take the next version; files stay as sent (read-only hardlink copies share them)
        await self._writable(t, a, cache, dirs_only=True)
        async with self.db.write() as c:
            c.execute(
                "INSERT INTO volume_caches(volume_id, runner_id, version, synced_at) VALUES (?,?,?,?) "
                "ON CONFLICT(volume_id, runner_id) DO UPDATE SET version = excluded.version, synced_at = excluded.synced_at",
                (vid, runner_id, n, _now()),
            )

    async def _measured(self, runner_id: str, bps: float) -> None:
        """Keep the runner's upload rate (a running average) for the next estimate (§R 17)."""
        async with self.db.write() as c:
            r = c.execute("SELECT config_json FROM runners WHERE id = ?", (runner_id,)).fetchone()
            if r is None:
                return
            cfg = json.loads(r[0] or "{}")
            old = float(cfg.get("upload_bps") or 0)
            cfg["upload_bps"] = round(bps if not old else 0.5 * old + 0.5 * bps)
            c.execute("UPDATE runners SET config_json = ? WHERE id = ?", (json.dumps(cfg), runner_id))

    async def _read_only(self, t: remote.Target, a: dict[str, Any], dst: str) -> None:
        o = await remote.sh(
            t,
            f"find {dst} -type f -exec chmod a-w {{}} + && find {dst} -type d -exec chmod a-w {{}} +",
            timeout_s=3600,
        )
        if o.returncode:
            raise remote.RemoteError(
                f"Making {a['name']} read-only on {t.host} failed: {(o.stderr or o.stdout).strip()[-300:]}"
            )

    def _sizes(self, atts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        q = "SELECT bytes FROM volume_versions WHERE volume_id = ? AND n = ?"
        with self.db.read() as c:
            rows = [c.execute(q, (a["volume_id"], a["version_in"])).fetchone() for a in atts]
        return [{"bytes": r[0] if r else 0} for r in rows]

    async def _copy(self, t: remote.Target, lease: str, a: dict[str, Any]) -> None:
        vid = a["volume_id"]
        src, dst = f"{remote.qbase(t)}/volumes/{vid}/cache", _work(t, lease, vid)
        ro = a["mode"] == "ro"
        gnu = "cp -al" if ro else "cp -a --reflink=auto"
        cmd = (
            f"mkdir -p {remote.qbase(t)}/volwork/{lease} && if test ! -e {dst}; then "
            f"if cp --version >/dev/null 2>&1; then {gnu} {src} {dst}; else cp -Rp {src} {dst}; fi; fi"
        )
        o = await remote.sh(t, cmd, timeout_s=3600)
        if o.returncode:
            raise remote.RemoteError(
                f"Copying {a['name']} on {t.host} failed: {(o.stderr or o.stdout).strip()[-300:]}"
            )
        if ro:
            await self._read_only(t, a, dst)
        else:
            await self._writable(t, a, dst)

    async def _writable(
        self, t: remote.Target, a: dict[str, Any], dst: str, *, dirs_only: bool = False
    ) -> None:
        """u+w on a read-write copy (all of it) or on the cache's folders: versions arrive read-only."""
        kind = "-type d " if dirs_only else ""
        o = await remote.sh(t, f"find {dst} {kind}-exec chmod u+w {{}} +", timeout_s=3600)
        if o.returncode:
            raise remote.RemoteError(
                f"Making {a['name']} writable on {t.host} failed: {(o.stderr or o.stdout).strip()[-300:]}"
            )

    # -- back -----------------------------------------------------------------------------------------
    async def _list(self, t: remote.Target, python: str, path: str) -> dict[str, Any]:
        o = await remote.sh(t, f"{python} - {path}", input_=LIST_PY.encode(), timeout_s=300)
        if o.returncode:
            raise remote.RemoteError(
                f"Listing the volume on {t.host} failed: {(o.stderr or o.stdout).strip()[-300:]}"
            )
        out: dict[str, Any] = json.loads(o.stdout.strip().splitlines()[-1])
        return out

    async def pull(
        self, t: remote.Target, python: str, lease: str, a: dict[str, Any], *, final: bool
    ) -> dict[str, Any]:
        """Bring a read-write copy's settled files into staging. Returns what was pulled and dropped."""
        vid = a["volume_id"]
        staging = vol.work_dir(self.home, vid, lease)
        if not staging.exists():
            await asyncio.to_thread(
                vol.clone_tree, self.home, vol.version_dir(self.home, vid, a["version_in"]), staging
            )
        path = _work(t, lease, vid)
        first = await self._list(t, python, path)
        quiet_ns = 0 if final else int(QUIET_S * 1e9)
        listed: dict[str, tuple[int, int]] = {}
        bad = 0
        for rel, size, mtime in first["files"]:
            r = safe_rel(rel)
            if r is None:
                bad += 1
                continue
            listed[r] = (int(size), int(mtime))
        pick = [r for r, (_s, m) in listed.items() if first["now_ns"] - m >= quiet_ns]
        if pick:
            with tempfile.NamedTemporaryFile("w", suffix=".list", delete=False) as f:
                f.write("\n".join(pick) + "\n")
                flist = Path(f.name)
            try:
                o = await remote.call(
                    rsync_pull(t, f"volwork/{lease}/{vid}/", staging, flist), timeout_s=6 * 3600
                )
            finally:
                flist.unlink()
            if o.returncode:
                raise remote.RemoteError(
                    f"Bringing {a['name']} back from {t.host} failed: {o.stderr.strip()[-300:]}"
                )
        second = await self._list(t, python, path)
        now = {safe_rel(r): (int(s), int(m)) for r, s, m in second["files"] if safe_rel(r)}
        dropped = [r for r in pick if now.get(r) != listed[r]]
        for r in dropped:  # it changed while being copied: next time
            with contextlib.suppress(FileNotFoundError):
                inside(staging, r).unlink()
        if final:  # the version is exactly what's on the host: deletions too
            keep = set(now)
            for dirpath, _dirs, files in os.walk(staging, topdown=False):
                for name in files:
                    p = Path(dirpath) / name
                    rel = p.relative_to(staging).as_posix()
                    if rel not in keep and not rel.startswith(".pp-partial/"):
                        p.unlink()
                if Path(dirpath) != staging and not any(Path(dirpath).iterdir()):
                    Path(dirpath).rmdir()
            partial = staging / ".pp-partial"
            if partial.is_dir():
                vol.scrub(partial)
                for p in sorted(partial.rglob("*"), reverse=True):
                    if p.is_dir():
                        p.rmdir()
                    else:
                        p.unlink()
                partial.rmdir()
        await asyncio.to_thread(vol.scrub, staging)
        return {"pulled": len(pick) - len(dropped), "dropped": dropped, "bad": bad, "files": len(now)}

    async def sync_now(self, t: remote.Target, python: str, lease: str) -> None:
        """An interval sync of every read-write attachment; never fails the run, says what went wrong."""
        for a in self.attachments(lease):
            if a["mode"] != "rw":
                continue
            try:
                r = await self.pull(t, python, lease, a, final=False)
                msg = f"Synced {a['name']}: {r['files']} files on {t.host}" + (
                    f", {len(r['dropped'])} still being written" if r["dropped"] else ""
                )
                async with self.db.write() as c:
                    c.execute("UPDATE volume_attachments SET last_sync_at = ?, message = ? WHERE id = ?",
                              (_now(), msg, a["id"]))  # fmt: skip
                self.drv.line(lease, msg + ".")
            except (remote.RemoteError, vol.VolumeError, OSError, ValueError) as e:
                self.drv.line(lease, f"Couldn't sync {a['name']} ({e}); trying again later.")

    async def due(self, t: remote.Target, python: str, lease: str, loop_time: float) -> None:
        if loop_time - self.last.get(lease, loop_time) >= SYNC_S:
            self.last[lease] = loop_time
            await self.sync_now(t, python, lease)
        self.last.setdefault(lease, loop_time)

    async def final(self, t: remote.Target, python: str, lease: str, *, until: float | None = None,
                    host_goes: bool = False) -> dict[str, str]:  # fmt: skip
        """At the end of the run: each read-write copy becomes the run-end version; read-only copies are
        dropped; the host's copies are removed once they're safe here. Tries FINAL_TRIES times, and on until
        `until` (epoch seconds: a pod's reserve) while there's time. A copy that can't come back ends
        `partial` (what the interval syncs brought is kept as a version) or `failed`; `host_goes`: the copy
        on the host is lost with it (a pod), which the run says. → {volume name: sync state}."""
        self.last.pop(lease, None)
        atts = self.attachments(lease)
        states: dict[str, str] = {}
        if not atts:
            return states
        all_safe = True
        for a in atts:
            if a["mode"] != "rw":
                async with self.db.write() as c:
                    c.execute("UPDATE volume_attachments SET state = 'released', sync_state = 'synced', last_sync_at = ? "
                              "WHERE id = ?", (_now(), a["id"]))  # fmt: skip
                states[a["name"]] = "synced"
                continue
            async with self.db.write() as c:
                c.execute("UPDATE volume_attachments SET state = 'syncing' WHERE id = ?", (a["id"],))
            err: Exception | None = None
            i = 0
            while True:
                try:
                    r = await self.pull(t, python, lease, a, final=True)
                    staging = vol.work_dir(self.home, a["volume_id"], lease)
                    man = await asyncio.to_thread(
                        vol.manifest, staging, vol.read_manifest(self.home, a["volume_id"], a["version_in"])
                    )
                    col = "session_id" if lease.startswith("nbs-") else "run_id"
                    async with self.db.write() as c:
                        n = vol.commit_version(c, self.home, a["volume_id"], staging, man, **{col: lease})
                        c.execute(
                            "UPDATE volume_attachments SET version_out = ?, state = 'released', sync_state = 'synced', "
                            "last_sync_at = ?, message = ? WHERE id = ?",
                            (n, _now(), f"{r['files']} files from {t.host}", a["id"]),
                        )
                        vol.prune(c, self.home, a["volume_id"])
                    self.drv.line(lease, f"Kept {a['name']} as v{n} ({r['files']} files from {t.host}).")
                    states[a["name"]] = "synced"
                    err = None
                    break
                except (remote.RemoteError, vol.VolumeError, OSError, ValueError) as e:
                    err = e
                    i += 1
                    wait = min(30.0, 2.0 * i)
                    if i >= FINAL_TRIES and (until is None or time.time() + wait + 60 > until):
                        break
                    if i >= FINAL_TRIES:
                        self.drv.line(
                            lease,
                            f"Couldn't bring {a['name']} back yet ({e}); trying again while the pod is held.",
                        )
                    await asyncio.sleep(wait)
            if err is not None:
                all_safe = False
                states[a["name"]] = await self._not_back(t, lease, a, err, host_goes)
        if all_safe:
            await self._cleanup(t, lease)
        return states

    async def _not_back(
        self, t: remote.Target, lease: str, a: dict[str, Any], err: Exception, host_goes: bool
    ) -> str:
        """The final sync failed. What the interval syncs brought (whole, settled files) becomes a version
        marked partial; else nothing changed. Either way the run says what was lost."""
        staging = vol.work_dir(self.home, a["volume_id"], lease)
        where = (f"It was on {t.host}, which is now released, so the rest is lost" if host_goes
                 else f"The rest is still on {t.host} in volwork/{lease}/{a['volume_id']}")  # fmt: skip
        if a.get("last_sync_at") and staging.exists():
            man = await asyncio.to_thread(
                vol.manifest, staging, vol.read_manifest(self.home, a["volume_id"], a["version_in"])
            )
            col = "session_id" if lease.startswith("nbs-") else "run_id"
            async with self.db.write() as c:
                n = vol.commit_version(c, self.home, a["volume_id"], staging, man,
                                       note=f"partial: as of the sync at {a['last_sync_at']}", **{col: lease})  # fmt: skip
                msg = (f"Couldn't bring {a['name']} back at the end ({err}). Kept what the last sync brought "
                       f"({a['last_sync_at']}) as v{n}; files written after it are missing. {where}.")  # fmt: skip
                c.execute("UPDATE volume_attachments SET version_out = ?, state = 'released', sync_state = 'partial', "
                          "message = ? WHERE id = ?", (n, msg, a["id"]))  # fmt: skip
                vol.prune(c, self.home, a["volume_id"])
            self.drv.line(lease, msg)
            return "partial"
        with self.db.read() as c:
            made = c.execute("SELECT created_at FROM volume_versions WHERE volume_id = ? AND n = ?",
                             (a["volume_id"], a["version_in"])).fetchone()  # fmt: skip
        msg = (f"Couldn't bring {a['name']} back ({err}). Nothing this run wrote to it came home; the newest "
               f"version here is still v{a['version_in']} ({made[0] if made else 'unknown date'}). {where}.")  # fmt: skip
        async with self.db.write() as c:
            c.execute("UPDATE volume_attachments SET state = 'released', sync_state = 'failed', message = ? WHERE id = ?",
                      (msg, a["id"]))  # fmt: skip
        if staging.exists():
            await asyncio.to_thread(vol.discard, self.home, staging, f"{a['volume_id']}-work-{lease}")
        self.drv.line(lease, msg)
        return "failed"

    async def _cleanup(self, t: remote.Target, lease: str) -> None:
        """Remove the run's copies on the host: a validated literal path, moved aside, then deleted."""
        if not vol.LEASE.fullmatch(lease):
            return
        b = remote.qbase(t)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        d, trash = f"{b}/volwork/{lease}", f"{b}/volwork/.trash-{lease}-{stamp}"
        with contextlib.suppress(remote.RemoteError):
            await remote.sh(
                t,
                f"if test -d {d}; then chmod -R u+w {d} && mv {d} {trash} && rm -rf {trash}; fi",
                timeout_s=600,
            )

    async def leftover(self, lease: str) -> None:
        """A run that ended before its copies were made or synced: nothing came back; v<in> is unchanged."""
        for a in self.attachments(lease):
            async with self.db.write() as c:
                c.execute(
                    "UPDATE volume_attachments SET state = 'released', sync_state = ?, message = ? WHERE id = ?",
                    (None if a["mode"] == "rw" else "synced",
                     "The run ended before the volume came back; nothing changed." if a["mode"] == "rw" else None, a["id"]),
                )  # fmt: skip
            w = vol.work_dir(self.home, a["volume_id"], lease)
            if w.exists():
                await asyncio.to_thread(vol.discard, self.home, w, f"{a['volume_id']}-work-{lease}")


def python_for(t: remote.Target, env_hash: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{16}", env_hash):
        raise vol.VolumeError("Bad environment id.")
    return f"{remote.qbase(t)}/envs/{env_hash}/bin/python"
