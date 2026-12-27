"""Forking an experiment from earlier ones (docs/phases/M17.md).

A fork **copies** the files ticked in each parent into the new experiment's own folder (an APFS clone where
the disk allows), each with its provenance: the source experiment and path, and the SHA-256, size and mtime of
the bytes the child got. Parents are fixed at creation, so the graph has no cycle.

The order of work keeps the write lock short:
1. `gather` (a read connection) and `build` (a worker thread) make the plan: the files each parent gives,
   the clashes, the merged requirements, the volumes, and a `digest` the client sends back on create.
2. `resolve` applies the learner's choices (take, rename, leave out; a pin per conflict; volume modes).
3. `stage` (a worker thread, notebook locks held on the loop) copies and hashes everything into a staging
   tree under `volumes/.staging/`. All reads and hashing happen here.
4. `record` (inside the write) re-checks the parents, re-reads and merges their requirements, inserts the rows
   and moves the staging tree into place with one `os.rename`, its last step.
Nothing here deletes recursively: a staging tree goes through `volumes.discard_staging` (`_purge`), and a
folder that can't be kept after the rename is moved aside to `<id>.trash-<stamp>`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from paperpath.services import exp_files as xf
from paperpath.services import experiments as ex
from paperpath.services import notebooks as nbs
from paperpath.services import volumes as vol

MAX_PARENTS = 4
MAX_FILES = 5_000
MAX_BYTES = 2 * 1024**3
MAX_RULES = 500
HASH_MAX = 64 * 1024**2  # larger files compare size and mtime only for "changed since fork"
CHANGED = "Files changed since you picked them: check again."


class ForkError(ex.ExperimentError):
    """A fork refused. `changed`: the plan no longer holds (409 with a fresh plan); `removed`: parents gone."""

    def __init__(
        self, msg: str, status: int = 422, *, changed: bool = False, removed: list[str] | None = None
    ) -> None:
        super().__init__(msg, status)
        self.changed = changed
        self.removed = removed or []
        self.plan: dict[str, Any] | None = None

    @property
    def detail(self) -> dict[str, Any] | None:
        if self.plan is None and not self.removed:
            return None
        return {"message": str(self), "plan": self.plan, "removed": self.removed}


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def key(path: str) -> str:
    """The disk is case-insensitive: clashes and rename checks compare NFC-normalised, casefolded paths."""
    return unicodedata.normalize("NFC", path).casefold()


def _vol(e: vol.VolumeError) -> ForkError:
    return ForkError(str(e), e.status)


# ---- hashing (one cache for clash hashing and the "changed" check) -----------------------------------------
_hashes: dict[tuple[str, str, int, int], str] = {}
_hash_lock = threading.Lock()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def cached_hash(eid: str, rel: str, p: Path, size: int, mtime_ns: int) -> str:
    k = (eid, rel, size, mtime_ns)
    with _hash_lock:
        if k in _hashes:
            return _hashes[k]
    h = sha256_file(p)
    with _hash_lock:
        if len(_hashes) > 20_000:
            _hashes.clear()
        _hashes[k] = h
    return h


# ---- the request and the plan -------------------------------------------------------------------------
@dataclass
class Src:
    """One file a parent gives: its path there, facts at plan time, and how it's copied."""

    eid: str
    rel: str
    size: int
    mtime_ns: int
    kind: str  # "file" | "nb" (read, cleaned, written) | "bytes" (a notebook cloned byte for byte)
    why: str | None = None
    sha: str | None = None


@dataclass
class Parent:
    id: str
    title: str
    status: str
    hypothesis: str
    command: str
    timeout_s: int
    papers: list[dict[str, Any]]
    volumes: list[dict[str, Any]]
    include: list[str]
    exclude: list[str]
    short: str = ""
    srcs: list[Src] = field(default_factory=list)
    reqs: str | None = None
    total: int = 0  # files that could be ticked ("N of M files")


@dataclass
class Plan:
    parents: list[Parent]
    clear_outputs: bool
    clashes: list[dict[str, Any]]
    requirements: dict[str, Any]
    volumes: list[dict[str, Any]]
    digest: str = ""
    warnings: list[str] = field(default_factory=list)

    def srcs(self) -> list[Src]:
        return [s for p in self.parents for s in p.srcs]

    def view(self) -> dict[str, Any]:
        files = self.srcs()
        nb = [s for s in files if s.rel.lower().endswith(".ipynb")]
        total = sum(s.size for s in files)
        first = self.parents[0]
        titles = [p.title for p in self.parents]
        title = f"{titles[0]} (fork)" if len(titles) == 1 else " + ".join(titles)
        return {
            "digest": self.digest,
            "parents": [
                {
                    "id": p.id,
                    "title": p.title,
                    "status": p.status,
                    "short": p.short,
                    "files": len(p.srcs),
                    "total": p.total,
                    "bytes": sum(s.size for s in p.srcs),
                    "requirements": p.reqs is not None,
                }
                for p in self.parents
            ],
            "clashes": self.clashes,
            "requirements": {k: v for k, v in self.requirements.items() if k != "texts"},
            "volumes": {
                "items": self.volumes,
                "conflicts": [v["volume_id"] for v in self.volumes if v["conflict"]],
            },
            "notebooks": {
                "count": len(nb),
                "bytes": sum(s.size for s in nb),
                "byte_cloned": [
                    {"experiment_id": s.eid, "path": s.rel, "why": s.why} for s in nb if s.kind == "bytes"
                ],
            },
            "totals": {"files": len(files), "bytes": total, "over_snapshot": total > ex.MAX_SNAPSHOT},
            "prefill": {
                "title": title[:200],
                "hypothesis": first.hypothesis,
                "papers": list({x["id"]: x for p in self.parents for x in p.papers}.values()),
                "command": first.command,
                "timeout_s": first.timeout_s,
            },
            "warnings": self.warnings,
        }


def _short(title: str, others: list[str], eid: str) -> str:
    """A short label for a parent (rename prefill, "from" tags): its first word of four or more letters
    that the other parents' titles don't share; else the id's last four characters."""

    def words(t: str) -> list[str]:
        return [w.lower() for w in re.findall(r"[A-Za-z0-9]+", t)]

    taken = {w for o in others for w in words(o)}
    for w in words(title):
        if len(w) >= 4 and w not in taken:
            return w[:20]
    return eid[-4:]


def gather(c: sqlite3.Connection, parents: list[dict[str, Any]]) -> list[Parent]:
    """The parents' rows, papers and volumes (read connection). 422 for duplicates or more than four; 409
    when one was removed."""
    ids = [str(p["experiment_id"]) for p in parents]
    if not ids:
        raise ForkError("Pick an experiment to fork from.")
    if len(ids) > MAX_PARENTS:
        raise ForkError(f"Fork from at most {MAX_PARENTS} experiments.")
    if len(set(ids)) != len(ids):
        raise ForkError("Each experiment is a parent once.")
    out: list[Parent] = []
    removed: list[str] = []
    for p in parents:
        eid = str(p["experiment_id"])
        ex.folder(Path("/"), eid)  # the id's shape (404 otherwise)
        r = c.execute(
            "SELECT id, title, status, hypothesis, command, timeout_s, deleted_at FROM experiments WHERE id = ?",
            (eid,),
        ).fetchone()
        if r is None:
            raise ForkError("That experiment doesn't exist.", 404)
        if r[6]:
            removed.append(eid)
            continue
        papers = [
            {"id": int(x[0]), "title": x[1], "year": x[2]}
            for x in c.execute(
                "SELECT p.id, p.title, p.year FROM experiment_papers x JOIN papers p ON p.id = x.paper_id "
                "WHERE x.experiment_id = ? ORDER BY p.year, p.title",
                (eid,),
            )
        ]
        out.append(
            Parent(
                id=eid,
                title=r[1],
                status=r[2],
                hypothesis=r[3] or "",
                command=r[4],
                timeout_s=int(r[5]),
                papers=papers,
                volumes=vol.experiment_volumes(c, eid),
                include=list(p.get("include") or []),
                exclude=list(p.get("exclude") or []),
            )
        )
    if removed:
        raise ForkError("That experiment was removed.", 409, removed=removed)
    for q in out:
        q.short = _short(q.title, [o.title for o in out if o is not q], q.id)
    return out


# ---- which files a parent gives -----------------------------------------------------------------------
def _rules(include: list[str], exclude: list[str]) -> dict[str, bool]:
    if len(include) > MAX_RULES or len(exclude) > MAX_RULES:
        raise ForkError(f"Pick at most {MAX_RULES} entries per parent.")
    rules: dict[str, bool] = {}
    for path in include:
        rules["/".join(xf._parts(path, ForkError))] = True
    for path in exclude:
        k = "/".join(xf._parts(path, ForkError))
        if rules.get(k) is True:
            raise ForkError(f"“{path}” is both picked and left out.")
        rules[k] = False
    if rules.get("requirements.txt") is True:
        raise ForkError("requirements.txt is merged from the parents, not picked.")
    return rules


def _decide(rel: str, rules: dict[str, bool]) -> bool:
    """The deepest include/exclude entry that is this file or one of its folders decides."""
    parts = rel.split("/")
    for i in range(len(parts), -1, -1):
        k = "/".join(parts[:i])
        if k in rules:
            return rules[k]
    return False


def _nb_kind(rel: str, p: Path, size: int, clear: bool) -> tuple[str, str | None]:
    if size > nbs.MAX_NOTEBOOK:
        return "bytes", f"over {nbs.MAX_NOTEBOOK // 1024**2} MB"
    try:
        ex.safe_rel(rel, (".ipynb",))
    except ex.ExperimentError:
        return "bytes", "too deep or an unusual name"
    if clear:
        try:
            nbs.parse(_read_nofollow(p, nbs.MAX_NOTEBOOK))
        except (ex.ExperimentError, OSError):
            return "bytes", "can't be read as a notebook"
    return "nb", None


def expand(home: Path, p: Parent, clear: bool) -> list[Src]:
    """The files this parent gives, from its include/exclude entries. Links, dot-names, caches and the
    folders runs write (`runs/`, `outputs/`, `sessions/`, `volumes/`) are never given; a path through a
    linked folder is refused."""
    rules = _rules(p.include, p.exclude)
    root = ex.folder(home, p.id)
    found: dict[str, Path] = {}
    for path, on in rules.items():
        if not on:
            continue
        parts = tuple(path.split("/")) if path else ()
        if parts and parts[0] in xf.READ_ONLY_DIRS:
            continue
        f = root.joinpath(*parts)
        if not os.path.lexists(f) or (parts and f.is_symlink()):
            continue  # gone (the digest shows it), or a link: never copied
        ex.check_inside(root, f, ForkError)
        st = os.lstat(f)
        if stat.S_ISDIR(st.st_mode):
            for q in ex.walk(root, parts):
                found[q.relative_to(root).as_posix()] = q
        elif stat.S_ISREG(st.st_mode):
            found[path] = f
    out: list[Src] = []
    for rel in sorted(found):
        if rel == "requirements.txt" or not _decide(rel, rules):
            continue
        try:
            st = os.lstat(found[rel])
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        kind, why = "file", None
        if rel.lower().endswith(".ipynb"):
            kind, why = _nb_kind(rel, found[rel], st.st_size, clear)
        out.append(Src(p.id, rel, st.st_size, st.st_mtime_ns, kind, why))
    return out


def tickable(home: Path, eid: str) -> int:
    """How many files the parent's tick tree offers: everything but the run-written folders and the root
    requirements.txt (merged, never ticked)."""
    root = ex.folder(home, eid)
    n = 0
    for q in ex.walk(root):
        rel = q.relative_to(root)
        if rel.parts[0] not in xf.READ_ONLY_DIRS and rel.as_posix() != "requirements.txt":
            n += 1
    return n


def _read_nofollow(p: Path, cap: int) -> bytes:
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ForkError(f"{p.name} isn't a regular file.", 409, changed=True)
        if st.st_size > cap:
            raise nbs.NotebookError("Too big.", 413)
        return f.read()


# ---- requirements ---------------------------------------------------------------------------------------
def read_requirements(home: Path, eid: str) -> str | None:
    """A parent's requirements.txt through the checked reader (a link counts as missing)."""
    try:
        return xf.read_text(xf.exp_file(home, eid, "requirements.txt"), ex.ExperimentError)
    except (ex.ExperimentError, OSError):
        return None


def merge_requirements(sources: list[tuple[str, str | None]]) -> dict[str, Any]:
    """The child's requirements from its parents' (id, text) in order (§17.1.5). One parent: its file
    verbatim. Several: lines `is_req` accepts merge by canonical name (within one parent the last line for a
    name wins; across parents, lines that say the same thing are one, different ones are a conflict to
    choose); lines that install but `is_req` rejects (markers, `name @ url`) and lines never installed
    (options, URLs, paths) are kept once each, as written; comments are dropped. None at all: the default."""
    from paperpath.runners import _pp_pkgs as pkgs

    present = [(eid, t) for eid, t in sources if t is not None]
    names: dict[str, list[dict[str, Any]]] = {}  # canon → distinct lines with who gave them
    installed: list[dict[str, Any]] = []
    never: list[dict[str, Any]] = []

    def add(bucket: list[dict[str, Any]], line: str, eid: str) -> None:
        for b in bucket:
            if b["line"] == line:
                if eid not in b["from"]:
                    b["from"].append(eid)
                return
        bucket.append({"line": line, "from": [eid]})

    for eid, text in present:
        rows = (text or "").splitlines()
        idx = ex.req_index(rows)
        last: dict[str, str] = {}
        for row in rows:
            s = ex.req_line(row)
            if s and pkgs.is_req(s):
                last[pkgs.canon(pkgs.name_of(s))] = " ".join(s.split())
        for n in sorted(idx, key=idx.__getitem__):
            opts = names.setdefault(n, [])
            line = last[n]
            hit = next((o for o in opts if pkgs.same(o["line"], line)), None)
            if hit is None:
                opts.append({"line": line, "from": [eid]})
            elif eid not in hit["from"]:
                hit["from"].append(eid)
        for row in rows:
            s = row.strip()
            if not s or s.startswith("#"):
                continue
            if ex.dropped_line(s):
                add(never, s, eid)
            elif not pkgs.is_req(ex.req_line(s)):
                add(installed, s, eid)
    lines = [
        {"name": n, "line": o[0]["line"], "from": o[0]["from"]} if len(o) == 1 else {"name": n, "line": None, "from": []}
        for n, o in names.items()
    ]  # fmt: skip
    conflicts = [{"name": n, "options": o} for n, o in names.items() if len(o) > 1]
    verbatim = None
    if len(sources) == 1:
        verbatim = present[0][1] if present else ex.REQUIREMENTS
    elif not present:
        verbatim = ex.REQUIREMENTS
    return {"lines": lines, "conflicts": conflicts, "installed": installed, "never_installed": never,
            "verbatim": verbatim}  # fmt: skip


def requirements_text(merged: dict[str, Any], choices: dict[str, str]) -> str:
    """The child's requirements.txt: verbatim for one parent, else the merge with a chosen line per
    conflict (each must pass `is_req` and name that package)."""
    from paperpath.runners import _pp_pkgs as pkgs

    want = {c["name"] for c in merged["conflicts"]}
    extra = set(choices) - want
    if extra:
        raise ForkError("There's no conflicting pin for that package.")
    if merged["verbatim"] is not None:
        return str(merged["verbatim"])
    out: list[str] = []
    for ln in merged["lines"]:
        if ln["line"] is not None:
            out.append(ln["line"])
            continue
        pick = " ".join(str(choices.get(ln["name"]) or "").split())
        if not pick:
            raise ForkError(f"Choose a line for {ln['name']} first.")
        if not pkgs.is_req(pick) or pkgs.canon(pkgs.name_of(pick)) != ln["name"]:
            raise ForkError(f"The line for {ln['name']} must be a plain requirement for {ln['name']}.")
        out.append(pick)
    out += [x["line"] for x in merged["installed"]] + [x["line"] for x in merged["never_installed"]]
    text = "\n".join(out) + "\n"
    if len(text.encode()) > ex.MAX_FILE:
        raise ForkError("The merged requirements.txt would be over 1 MB.", 413)
    return text


def _req_key(merged: dict[str, Any]) -> str:
    return json.dumps([merged["conflicts"], merged["verbatim"], merged["lines"]], sort_keys=True)


# ---- clashes ----------------------------------------------------------------------------------------------
def _suggest(rel: str, short: str) -> str | None:
    """The "keep both" prefill: `<stem>-<short>.ext`, or `<short>-<name>` for a name without a suffix;
    None when that fails the rename rules."""
    pp = PurePosixPath(rel)
    name = f"{pp.stem}-{short}{pp.suffix}" if pp.suffix else f"{short}-{pp.name}"
    try:
        return ex.rename_target(rel, name) and name
    except ex.ExperimentError:
        return None


def _clashes(parents: list[Parent]) -> list[dict[str, Any]]:
    by_key: dict[str, list[Src]] = {}
    folders: dict[str, list[str]] = {}
    for p in parents:
        for s in p.srcs:
            by_key.setdefault(key(s.rel), []).append(s)
            parts = key(s.rel).split("/")
            for i in range(1, len(parts)):
                f = folders.setdefault("/".join(parts[:i]), [])
                if p.id not in f:
                    f.append(p.id)
    short = {p.id: p.short for p in parents}
    out: list[dict[str, Any]] = []
    for k, ss in by_key.items():
        owners = [s.eid for s in ss]
        folder_from = [e for e in folders.get(k, []) if e not in owners]
        if len(ss) < 2 and not folder_from:
            continue
        renamable = [ex._renamable(s.rel) for s in ss]
        out.append({
            "path": ss[0].rel, "key": k, "main": k == "main.py", "folder_from": folder_from,
            "options": [{"experiment_id": s.eid, "path": s.rel, "size": s.size, "sha256": s.sha,
                         "renamable": r, "suggest": _suggest(s.rel, short[s.eid]) if r else None}
                        for s, r in zip(ss, renamable, strict=True)],
            "identical": not folder_from and len({s.sha for s in ss}) == 1 and ss[0].sha is not None,
            "renamable": any(renamable),
        })  # fmt: skip
    out.sort(key=lambda c: c["key"])
    return out


def build(home: Path, parents: list[Parent], clear: bool) -> Plan:
    """The plan from the gathered parents (worker thread: walks, hashing, requirements reads)."""
    for p in parents:
        p.srcs = expand(home, p, clear)
        p.reqs = read_requirements(home, p.id)
        p.total = tickable(home, p.id)
    files = [s for p in parents for s in p.srcs]
    total = sum(s.size for s in files)
    if len(files) > MAX_FILES:
        raise ForkError(f"That's {len(files):,} files; a fork copies at most {MAX_FILES:,}.")
    if total > MAX_BYTES:
        raise ForkError(f"That's {total / 1024**3:.1f} GB; a fork copies at most {MAX_BYTES // 1024**3} GB.")
    # hash only the clash candidates
    keys: dict[str, int] = {}
    for s in files:
        keys[key(s.rel)] = keys.get(key(s.rel), 0) + 1
    for s in files:
        if keys[key(s.rel)] > 1:
            s.sha = cached_hash(
                s.eid, s.rel, ex.folder(home, s.eid).joinpath(*s.rel.split("/")), s.size, s.mtime_ns
            )
    clashes = _clashes(parents)
    merged = merge_requirements([(p.id, p.reqs) for p in parents])
    vols: dict[str, dict[str, Any]] = {}
    for p in parents:
        for v in p.volumes:
            x = vols.setdefault(v["volume_id"], {"volume_id": v["volume_id"], "name": v["name"], "modes": {}})
            x["modes"][p.id] = v["mode"]
    volumes = [{**v, "conflict": len(set(v["modes"].values())) > 1} for v in vols.values()]
    plan = Plan(parents, clear, clashes, merged, volumes)
    plan.digest = _digest(plan)
    plan.warnings = _warnings(plan)
    return plan


def _digest(plan: Plan) -> str:
    blob = {
        "files": sorted((s.eid, s.rel, s.kind) for s in plan.srcs()),
        "clashes": [
            (c["key"], [(o["experiment_id"], o["sha256"]) for o in c["options"]], c["folder_from"])
            for c in plan.clashes
        ],
        "requirements": [
            (c["name"], [o["line"] for o in c["options"]]) for c in plan.requirements["conflicts"]
        ],
        "volumes": sorted((v["volume_id"], sorted(v["modes"].items())) for v in plan.volumes),
        "parents": [p.id for p in plan.parents],
    }
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()[:32]


def _warnings(plan: Plan) -> list[str]:
    out: list[str] = []
    total = sum(s.size for s in plan.srcs())
    if total > ex.MAX_SNAPSHOT:
        out.append(
            f"Over {ex.MAX_SNAPSHOT // 1024**2} MB: runs copy at most {ex.MAX_SNAPSHOT // 1024**2} MB of the folder."
        )
    try:
        argv = ex.parse_command(plan.parents[0].command)
    except ex.ExperimentError:
        return out
    picked = {key(s.rel) for s in plan.srcs()} | {"main.py"}
    for a in argv[1:]:
        if a.endswith(".py") and not a.startswith("-"):
            if key(a.removeprefix("./")) not in picked:
                out.append(f"`{a}` isn't among the copied files.")
            break
    return out


# ---- the learner's choices --------------------------------------------------------------------------------
@dataclass
class Final:
    files: list[tuple[str, Src]]  # destination path, source
    requirements: str
    volumes: list[dict[str, Any]]


def resolve(plan: Plan, clashes: list[dict[str, Any]], choices: dict[str, str],
            volumes: list[dict[str, Any]] | None) -> Final:  # fmt: skip
    """Apply the choices; 422 for anything unresolved, a bad rename, a bad pin or a volume outside the
    parents' union."""
    by_key = {c["key"]: c for c in plan.clashes}
    dests: dict[tuple[str, str], str | None] = {(s.eid, s.rel): s.rel for s in plan.srcs()}
    picks: dict[str, list[dict[str, Any]]] = {}
    for d in clashes:
        k = key(str(d.get("path") or ""))
        if k not in by_key:
            raise ForkError(f"“{d.get('path')}” isn't a clash in this fork.")
        picks.setdefault(k, []).append(d)
    for k, c in by_key.items():
        opts = {o["experiment_id"]: o for o in c["options"]}
        ds = picks.get(k, [])
        if not ds and c["identical"]:
            for o in c["options"][1:]:
                dests[(o["experiment_id"], o["path"])] = None  # the first parent's copy is kept
            continue
        renamed: set[str] = set()
        for d in ds:
            if d.get("rename"):
                eid = str(d["rename"].get("experiment_id"))
                if eid not in opts:
                    raise ForkError("That rename names a parent this clash doesn't have.")
                if not opts[eid]["renamable"]:
                    raise ForkError(f"“{opts[eid]['path']}” can't be renamed: pick one or leave it out.")
                dests[(eid, opts[eid]["path"])] = ex.rename_target(
                    opts[eid]["path"], str(d["rename"].get("to") or "")
                )
                renamed.add(eid)
        for d in ds:
            if d.get("take"):
                eid = str(d["take"])
                if eid not in opts:
                    raise ForkError("That choice names a parent this clash doesn't have.")
                for o in c["options"]:
                    if o["experiment_id"] != eid and o["experiment_id"] not in renamed:
                        dests[(o["experiment_id"], o["path"])] = None
            elif d.get("leave_out"):
                eid = str(d["leave_out"])
                if eid not in opts:
                    raise ForkError("That choice names a parent this clash doesn't have.")
                dests[(eid, opts[eid]["path"])] = None
    # every destination once (case-insensitively), and no file where a folder is
    seen: dict[str, str] = {}
    folders: set[str] = set()
    out: list[tuple[str, Src]] = []
    for s in plan.srcs():
        dst = dests[(s.eid, s.rel)]
        if dst is None:
            continue
        k = key(dst)
        if k in seen:
            raise ForkError(f"Two files would be “{dst}”: resolve the files with the same name first.")
        seen[k] = dst
        parts = k.split("/")
        folders.update("/".join(parts[:i]) for i in range(1, len(parts)))
        out.append((dst, s))
    for k, dst in seen.items():
        if k in folders:
            raise ForkError(
                f"“{dst}” is a file in one parent and a folder in another: rename it or leave it out."
            )
    if "requirements.txt" in seen:
        raise ForkError("requirements.txt is merged from the parents.")
    text = requirements_text(plan.requirements, choices)
    union = {v["volume_id"]: v for v in plan.volumes}
    if volumes is None:
        picked = [{"volume_id": vid, "mode": "ro"} for vid in union]  # inherited volumes start read-only
    else:
        picked = []
        for v in volumes:
            vid = str(v.get("volume_id"))
            if vid not in union:
                raise ForkError("Only the parents' volumes can be inherited.")
            if v.get("mode") not in ("ro", "rw"):
                raise ForkError("Attach a volume read-only (ro) or read-write (rw).")
            picked.append({"volume_id": vid, "mode": v["mode"]})
    return Final(out, text, picked)


# ---- staging (worker thread) ---------------------------------------------------------------------------
@dataclass
class Staged:
    tree: Path
    rows: list[dict[str, Any]]  # path, source_experiment_id, source_path, sha256, size, mtime_ns
    counts: dict[str, int]
    parents: list[str]
    req_key: str
    requirements: str
    volumes: list[dict[str, Any]]
    command: str
    timeout_s: int
    moved_to: Path | None = None


def _disk(p: Path) -> int:
    return os.stat(p).st_dev


def stage(home: Path, plan: Plan, final: Final, title: str, hypothesis: str) -> Staged:
    """Copy and hash everything into a staging tree. Any failure drops the tree before raising."""
    exps = home / "experiments"
    exps.mkdir(parents=True, exist_ok=True)
    try:
        tree = vol._staging(home)
        if _disk(tree.parent) != _disk(exps):
            raise ForkError(
                "The volumes folder is on another disk than your experiments; forking needs them on the same one.",
                409,
            )
        if not vol.can_clone(home):
            vol._room_for(home, sum(s.size for _d, s in final.files))
    except vol.VolumeError as e:
        raise _vol(e) from None
    tree.mkdir()
    try:
        rows = [_stage_one(home, tree, dst, s, plan.clear_outputs) for dst, s in final.files]
        if not any(key(d) == "main.py" for d, _s in final.files):
            (tree / "main.py").write_text(ex.scaffold_main(title, hypothesis), encoding="utf-8")
    except BaseException as e:
        try:
            vol.discard_staging(home, tree)
        except vol.VolumeError as d:
            raise _vol(d) from None
        if isinstance(e, vol.VolumeError):
            raise _vol(e) from None
        if isinstance(e, FileNotFoundError):
            raise ForkError(CHANGED, 409, changed=True) from None
        if isinstance(e, OSError):
            raise ForkError(f"Copying failed: {e.strerror or e}.", 500) from None
        raise
    counts = {p.id: 0 for p in plan.parents}
    for r in rows:
        counts[r["source_experiment_id"]] += 1
    first = plan.parents[0]
    return Staged(tree, rows, counts, [p.id for p in plan.parents], _req_key(plan.requirements),
                  final.requirements, final.volumes, first.command, first.timeout_s)  # fmt: skip


def _stage_one(home: Path, tree: Path, dst: str, s: Src, clear: bool) -> dict[str, Any]:
    root = ex.folder(home, s.eid)
    parts = xf._parts(s.rel, ForkError)
    if not parts or parts[0] in xf.READ_ONLY_DIRS:
        raise ForkError(CHANGED, 409, changed=True)
    src = root.joinpath(*parts)
    if not os.path.lexists(src):
        raise ForkError(CHANGED, 409, changed=True)
    try:
        ex.check_inside(root, src, ForkError)
    except ForkError:
        raise ForkError(CHANGED, 409, changed=True) from None
    if not stat.S_ISREG(os.lstat(src).st_mode):
        raise ForkError(CHANGED, 409, changed=True)
    out = tree.joinpath(*dst.split("/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    ex.check_inside(tree, out, ForkError)
    done = False
    if s.kind == "nb":
        try:
            nb = nbs.parse(_read_nofollow(src, nbs.MAX_NOTEBOOK))
            data = nbs.dump(nbs.forked(nb, clear))
        except nbs.NotebookError:
            pass  # not readable after all, or too big once cleaned: cloned byte for byte
        else:
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "wb") as w:
                w.write(data)
            done = True
    if not done:
        vol.clone_file(src, out)
    st = os.lstat(out)
    if not stat.S_ISREG(st.st_mode):
        raise ForkError(CHANGED, 409, changed=True)
    return {"path": dst, "source_experiment_id": s.eid, "source_path": s.rel, "sha256": sha256_file(out),
            "size": st.st_size, "mtime_ns": st.st_mtime_ns}  # fmt: skip


def discard(home: Path, staged: Staged) -> None:
    """Drop a staging tree that wasn't moved into place."""
    if staged.moved_to is None and staged.tree.exists():
        try:
            vol.discard_staging(home, staged.tree)
        except vol.VolumeError as e:
            raise _vol(e) from None


def set_aside(staged: Staged) -> Path | None:
    """After the rename, the write failed: the new folder is moved aside (never deleted)."""
    d = staged.moved_to
    if d is None or not d.exists():
        return None
    dst = d.with_name(f"{d.name}.trash-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}")
    d.rename(dst)
    return dst


# ---- recording (inside the write) ----------------------------------------------------------------------
def record(c: sqlite3.Connection, home: Path, eid: str, staged: Staged) -> None:
    """Re-check the parents, take the requirements merge under the write, insert the rows, and move the tree
    into place as the last step."""
    removed = [
        p
        for p in staged.parents
        if (r := c.execute("SELECT deleted_at FROM experiments WHERE id = ?", (p,)).fetchone()) is None
        or r[0]
    ]
    if removed:
        raise ForkError("That experiment was removed.", 409, removed=removed)
    merged = merge_requirements([(p, read_requirements(home, p)) for p in staged.parents])
    if _req_key(merged) != staged.req_key:
        raise ForkError(CHANGED, 409, changed=True)
    (staged.tree / "requirements.txt").write_text(staged.requirements, encoding="utf-8")
    try:
        vol.set_experiment_volumes(c, eid, staged.volumes)
    except vol.VolumeError as e:
        if e.status == 404:
            raise ForkError(CHANGED, 409, changed=True) from None
        raise _vol(e) from None
    now = _now()
    c.execute(
        "UPDATE experiments SET command = ?, timeout_s = ? WHERE id = ?",
        (staged.command, staged.timeout_s, eid),
    )
    for i, p in enumerate(staged.parents):
        c.execute(
            "INSERT INTO experiment_parents(child_id, parent_id, position, files, created_at) VALUES (?,?,?,?,?)",
            (eid, p, i, staged.counts.get(p, 0), now),
        )
    for r in staged.rows:
        if r["source_experiment_id"] not in staged.parents:  # provenance only ever names a parent
            raise ForkError("A copied file names an experiment that isn't a parent.", 500)
        c.execute(
            "INSERT INTO experiment_file_sources(experiment_id, path, source_experiment_id, source_path, sha256, "
            "size, mtime_ns, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                eid,
                r["path"],
                r["source_experiment_id"],
                r["source_path"],
                r["sha256"],
                r["size"],
                r["mtime_ns"],
                now,
            ),
        )
    d = ex.folder(home, eid)
    staged.moved_to = d
    os.rename(staged.tree, d)


# ---- the graph -----------------------------------------------------------------------------------------
def _graph(c: sqlite3.Connection) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str]], set[str]]:
    edges = [
        (r[0], r[1])
        for r in c.execute(
            "SELECT ep.parent_id, ep.child_id FROM experiment_parents ep JOIN experiments e ON e.id = ep.child_id "
            "ORDER BY e.created_at, ep.child_id, ep.position"
        )
    ]
    ids = {x for e in edges for x in e}
    rows: dict[str, dict[str, Any]] = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for r in c.execute(
            f"SELECT id, title, status, deleted_at, created_at FROM experiments WHERE id IN ({marks})",
            tuple(ids),
        ):
            rows[r[0]] = {
                "id": r[0],
                "title": r[1],
                "status": r[2],
                "deleted": r[3] is not None,
                "created_at": r[4],
            }
    kids: dict[str, list[str]] = {}
    for a, b in edges:
        kids.setdefault(a, []).append(b)
    alive: dict[str, bool] = {}

    def live_below(x: str, seen: frozenset[str] = frozenset()) -> bool:
        if x in alive:
            return alive[x]
        v = any(
            (not rows[k]["deleted"]) or (k not in seen and live_below(k, seen | {x})) for k in kids.get(x, [])
        )
        alive[x] = v
        return v

    valid = {x for x in rows if not rows[x]["deleted"] or live_below(x)}
    nodes = {x for a, b in edges if a in valid and b in valid for x in (a, b)}
    return rows, edges, nodes


def in_lineage(c: sqlite3.Connection) -> set[str]:
    """Who is in the graph (§17.1.6): a live experiment with a parent or a child in it; a removed one iff it
    has a live descendant at any depth. The one rule for the page's card and Research's graph."""
    return _graph(c)[2]


def lineage(c: sqlite3.Connection) -> dict[str, Any]:
    rows, edges, nodes = _graph(c)
    return {
        "nodes": [rows[x] for x in sorted(nodes, key=lambda x: (rows[x]["created_at"], x))],
        "edges": [[a, b] for a, b in edges if a in nodes and b in nodes],
    }


def parents_of(c: sqlite3.Connection, eid: str) -> list[dict[str, Any]]:
    return [
        {"id": r[0], "title": r[1], "deleted": r[2] is not None, "files": r[3]}
        for r in c.execute(
            "SELECT e.id, e.title, e.deleted_at, ep.files FROM experiment_parents ep JOIN experiments e ON e.id = ep.parent_id "
            "WHERE ep.child_id = ? ORDER BY ep.position",
            (eid,),
        )
    ]


def children_of(c: sqlite3.Connection, eid: str) -> list[dict[str, Any]]:
    return [
        {"id": r[0], "title": r[1]}
        for r in c.execute(
            "SELECT e.id, e.title FROM experiment_parents ep JOIN experiments e ON e.id = ep.child_id "
            "WHERE ep.parent_id = ? AND e.deleted_at IS NULL ORDER BY e.created_at",
            (eid,),
        )
    ]


def first_parents(c: sqlite3.Connection) -> dict[str, list[str]]:
    """child → its parents in order (the listing's `parents`)."""
    out: dict[str, list[str]] = {}
    for a, b in c.execute("SELECT child_id, parent_id FROM experiment_parents ORDER BY child_id, position"):
        out.setdefault(a, []).append(b)
    return out


# ---- provenance on renames, deletes and listings -----------------------------------------------------------
def moved(c: sqlite3.Connection, eid: str, old: str, new: str) -> None:
    """A file or folder renamed: its rows follow (a stale row at the new path goes first)."""
    if old == new:
        return
    c.execute(
        "DELETE FROM experiment_file_sources WHERE experiment_id = ? AND (path = ? OR substr(path, 1, ?) = ?)",
        (eid, new, len(new) + 1, new + "/"),
    )
    c.execute(
        "UPDATE experiment_file_sources SET path = ? WHERE experiment_id = ? AND path = ?", (new, eid, old)
    )
    c.execute(
        "UPDATE experiment_file_sources SET path = ? || substr(path, ?) WHERE experiment_id = ? AND substr(path, 1, ?) = ?",
        (new, len(old) + 1, eid, len(old) + 1, old + "/"),
    )


def dropped(c: sqlite3.Connection, eid: str, path: str) -> None:
    """A file deleted (or re-made): it isn't the copied file any more."""
    c.execute("DELETE FROM experiment_file_sources WHERE experiment_id = ? AND path = ?", (eid, path))


def source_rows(c: sqlite3.Connection, eid: str, paths: list[str] | None = None) -> dict[str, dict[str, Any]]:
    q = (
        "SELECT s.path, s.source_experiment_id, e.title, e.deleted_at, s.source_path, s.sha256, s.size, s.mtime_ns "
        "FROM experiment_file_sources s JOIN experiments e ON e.id = s.source_experiment_id WHERE s.experiment_id = ?"
    )
    out = {
        r[0]: {
            "experiment_id": r[1],
            "title": r[2],
            "deleted": r[3] is not None,
            "path": r[4],
            "sha256": r[5],
            "size": r[6],
            "mtime_ns": r[7],
        }
        for r in c.execute(q, (eid,))
    }
    if paths is not None:
        want = set(paths)
        out = {k: v for k, v in out.items() if k in want}
    return out


def check(
    home: Path, eid: str, rows: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, int]]:
    """For each row (worker thread): the `source` the pane shows (changed, available), the paths with no
    file any more (stale), and new mtimes for files whose bytes still match."""
    root = ex.folder(home, eid)
    out: dict[str, dict[str, Any]] = {}
    stale: list[str] = []
    touch: dict[str, int] = {}
    for path, r in rows.items():
        p = root.joinpath(*path.split("/"))
        try:
            st = os.lstat(p)
        except OSError:
            stale.append(path)
            continue
        if not stat.S_ISREG(st.st_mode):
            stale.append(path)
            continue
        if st.st_size == r["size"] and st.st_mtime_ns == r["mtime_ns"]:
            changed = False
        elif st.st_size != r["size"] or st.st_size > HASH_MAX:
            changed = True
        else:
            try:
                changed = cached_hash(eid, path, p, st.st_size, st.st_mtime_ns) != r["sha256"]
            except OSError:
                changed = True
            if not changed:
                touch[path] = st.st_mtime_ns
        available = False
        if not r["deleted"]:
            try:
                sp = ex.folder(home, r["experiment_id"]).joinpath(*xf._parts(r["path"], ex.ExperimentError))
                available = stat.S_ISREG(os.lstat(sp).st_mode)
            except (OSError, ex.ExperimentError):
                available = False
        out[path] = {"experiment_id": r["experiment_id"], "title": r["title"], "path": r["path"],
                     "deleted": r["deleted"], "changed": changed, "available": available}  # fmt: skip
    return out, stale, touch


def tidy(c: sqlite3.Connection, eid: str, stale: list[str], touch: dict[str, int]) -> None:
    for p in stale:
        dropped(c, eid, p)
    for p, m in touch.items():
        c.execute(
            "UPDATE experiment_file_sources SET mtime_ns = ? WHERE experiment_id = ? AND path = ?",
            (m, eid, p),
        )
