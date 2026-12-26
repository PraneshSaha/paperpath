"""Installing packages into a running notebook kernel (docs/phases/M9b.md §9b.13). Standard library only: the
same file is imported by the server (the `REQ` and `canon` rules) and copied into every kernel folder, where
the kernel's startup file loads it and `%pip install …` (and `!pip …`, `!python -m pip …`, `%uv pip …`) and
the notice's Install call `install`.

An install never touches the env the kernel was started from (several sessions and runs share it):
1. what's installed is read from the kernel's own `sys.path` (overlay first, the first of each name wins);
2. one `uv pip compile` resolves the request: the requested lines, the installed packages that depend on a
   requested name pinned as requirements (so a replacement is checked against them), every other installed
   package pinned as a constraint (nothing that wasn't asked for can move), and the installed versions of the
   requested names as preferences (`numpy` stays at what's there; `numpy==1.26.4` or `-U` replaces it);
3. `uv pip install --target <overlay> --no-deps` installs only what's new into `<kdir>/overlay`, which is first
   on the kernel's path (`PYTHONPATH` and `site.addsitedir`, so children see it and `.pth` files run).

uv runs from `/` with absolute paths (no project config is read) and with only the settings `pkgs.json`
carries. The result goes back as one display output of type `MIME`, which PaperPath validates before it
believes any of it.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.metadata as md
import importlib.util
import json
import os
import re
import shlex
import shutil
import site
import subprocess
import sys
import tempfile
from collections.abc import Callable
from typing import Any

MIME = "application/vnd.paperpath.pip+json"
MAX_ITEMS = 200
MAX_REQ = 200
# one requirement: a name, optional extras, optional version specifiers; no `@`, `;`, `#`, URL or path
_VER = r"(?:===|==|!=|~=|<=|>=|<|>)\s*[A-Za-z0-9][A-Za-z0-9.*+!_-]*"
REQ = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(?:\[\s*[A-Za-z0-9][A-Za-z0-9._-]*(?:\s*,\s*[A-Za-z0-9][A-Za-z0-9._-]*)*\s*\])?"
    rf"(?:\s*{_VER}(?:\s*,\s*{_VER})*)?"
)
_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
STATUSES = ("installed", "restart", "stop_start", "already", "failed", "refused")
SAVED = ("installed", "restart", "already")  # what's recorded and added to requirements.txt

USE_PIP = "Use `%pip install <package>` on its own line in a cell: it installs into this kernel."
REFUSE = (
    "Removing or changing packages this way needs a fresh kernel: edit requirements.txt, then Stop and start."
)
NO_UV = "uv isn't available on this machine, so nothing can be installed into this kernel."
# the uv settings that may reach uv (pkgs.json); index credentials never do
UV_ALLOW = (
    "UV_INDEX_URL", "UV_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX", "UV_FIND_LINKS", "UV_OFFLINE",
    "UV_CACHE_DIR", "UV_NATIVE_TLS", "UV_INDEX_STRATEGY", "UV_HTTP_TIMEOUT", "HTTP_PROXY", "HTTPS_PROXY",
    "NO_PROXY", "SSL_CERT_FILE", "XDG_CACHE_HOME",
)  # fmt: skip
_CRED = re.compile(r"://[^/\s]*@")

_cfg: dict[str, Any] = {}


def canon(name: str) -> str:
    """PEP 503: lowercase, runs of `-`, `_`, `.` become `-`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def is_req(line: str) -> bool:
    return len(line) <= MAX_REQ and REQ.fullmatch(line.strip()) is not None


def name_of(req: str) -> str:
    m = _NAME.match(req.strip())
    return m.group(0) if m else req.strip()


def same(a: str, b: str) -> bool:
    """Two requirement lines that say the same thing (`Pillow` and `pillow`, `x>=1` and `x >= 1`)."""

    def norm(s: str) -> str:
        s = s.strip()
        n = name_of(s)
        return canon(n) + "".join(s[len(n) :].split()).lower()

    return norm(a) == norm(b)


def uv_env_from(*sources: dict[str, str]) -> dict[str, str]:
    """The allowlisted uv settings from each source in turn (later ones win), credentials dropped."""
    out: dict[str, str] = {}
    for src in sources:
        for k in UV_ALLOW:
            v = src.get(k)
            if isinstance(v, str) and v and not _CRED.search(v):
                out[k] = v
    return out


# ---- configuration (the kernel folder's pkgs.json) -----------------------------------------------------
def configure(kdir: str) -> None:
    try:
        with open(os.path.join(kdir, "pkgs.json")) as f:
            v = json.load(f)
    except (OSError, ValueError):
        v = {}
    _cfg.clear()
    _cfg.update(v if isinstance(v, dict) else {})
    _cfg["kdir"] = kdir
    _cfg.setdefault("overlay", os.path.join(kdir, "overlay"))


def _overlay() -> str:
    return str(_cfg.get("overlay") or "")


def _uv() -> str | None:
    p = _cfg.get("uv")
    if isinstance(p, str) and p and os.path.isfile(p) and os.access(p, os.X_OK):
        return p
    return shutil.which("uv")


def _uv_run_env() -> dict[str, str]:
    """The kernel's env minus what would aim uv somewhere else, plus pkgs.json's settings."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("VIRTUAL_ENV", "PYTHONPATH") and not k.startswith("UV_")
    }
    extra = _cfg.get("env")
    env.update(uv_env_from(extra if isinstance(extra, dict) else {}))
    return env


# ---- parsing ------------------------------------------------------------------------------------------
def parse(args: list[str]) -> tuple[str, list[str], dict[str, bool]] | str:
    """("install", requirements, flags), ("list", [], {}), or the sentence that refuses it."""
    if not args:
        return "Say what to install: `%pip install <package>`."
    cmd, rest = args[0], args[1:]
    if cmd in ("list", "freeze") and not rest:
        return (cmd, [], {})
    if cmd != "install":
        return REFUSE
    flags = {"quiet": False, "upgrade": False, "save": True}
    reqs: list[str] = []
    for a in rest:
        if a in ("-q", "--quiet"):
            flags["quiet"] = True
        elif a in ("-U", "--upgrade"):
            flags["upgrade"] = True
        elif a == "--no-save":
            flags["save"] = False
        elif a.startswith("-") or not is_req(a):
            return REFUSE
        else:
            reqs.append(" ".join(a.split()))
    if not reqs:
        return "Say what to install: `%pip install <package>`."
    if len(reqs) > MAX_ITEMS:
        return f"At most {MAX_ITEMS} packages at a time."
    return ("install", reqs, flags)


# ---- what's installed -----------------------------------------------------------------------------------
Dist = tuple[str, str, list[str]]  # (name, version, the names it requires)


def installed(path: list[str] | None = None) -> dict[str, Dist]:
    """Every distribution on the kernel's path by canonical name; the first one wins, as imports do."""
    out: dict[str, Dist] = {}
    for d in md.distributions(path=path if path is not None else sys.path):
        name = d.metadata["Name"] if d.metadata else None
        if not name or not d.version:
            continue
        c = canon(name)
        if c in out:
            continue
        needs = [canon(name_of(r)) for r in (d.requires or [])]
        out[c] = (name, d.version, needs)
    return out


def _pin(name: str, version: str) -> str | None:
    line = f"{name}=={version}"
    return line if is_req(line) else None


# ---- running uv -----------------------------------------------------------------------------------------
class Interrupted(Exception):
    pass


def _run(cmd: list[str], on_line: Callable[[str], None]) -> tuple[int, list[str]]:
    """uv in its own session from `/`, its lines passed on; Ctrl-C stops it (terminate, then kill)."""
    tail: list[str] = []
    p = subprocess.Popen(cmd, cwd="/", env=_uv_run_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)  # fmt: skip
    try:
        assert p.stdout is not None
        for line in p.stdout:
            line = line.rstrip("\n")
            tail = [*tail[-40:], line]
            on_line(line)
        return p.wait(), tail
    except KeyboardInterrupt:
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        raise Interrupted() from None


def _read_pins(path: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if "==" in line and ";" not in line:
                name, ver = (x.strip() for x in line.split("==", 1))
                name = name.split("[", 1)[0]
                out[canon(name)] = (name, ver)
    return out


def _item(req: str, status: str, **kw: Any) -> dict[str, Any]:
    return {"req": req, "name": kw.pop("name", name_of(req)), "status": status, "version": kw.pop("version", None),
            "loaded": kw.pop("loaded", None), "message": kw.pop("message", "")}  # fmt: skip


def _flags(new: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Per new distribution: `restart` when one of its top-level names is already imported, `stop_start` when
    one doesn't resolve into the overlay (a part of an env package), else `installed`."""
    ov = os.path.realpath(_overlay())
    tops: dict[str, list[str]] = {}
    for top, dists in md.packages_distributions().items():
        for d in dists:
            tops.setdefault(canon(d), []).append(top)
    out: dict[str, str] = {}
    for c in new:
        status = "installed"
        for top in tops.get(c, []):
            if top in sys.modules:
                status = "restart"
                break
            try:
                spec = importlib.util.find_spec(top)
            except (ImportError, ValueError):
                spec = None
            where = [spec.origin] if spec is not None and spec.origin else []
            if spec is not None and spec.submodule_search_locations:
                where = [*where, *list(spec.submodule_search_locations)]
            if not where or not any(os.path.realpath(w).startswith(ov + os.sep) for w in where if w):
                status = "stop_start"
        out[c] = status
    return out


_RANK = {"installed": 0, "restart": 1, "stop_start": 2}


def install(args: list[str], *, on_line: Callable[[str], None]) -> dict[str, Any] | None:
    """Run a pip-style command in this kernel. Returns the result ({v, save, items}), or None for `list`."""
    p = parse(args)
    if isinstance(p, str):
        return {
            "v": 1,
            "save": False,
            "items": [_item(" ".join(args)[:MAX_REQ], "refused", name="", message=p)],
        }
    cmd, reqs, flags = p
    if cmd in ("list", "freeze"):
        for _c, (name, ver, _n) in sorted(installed().items()):
            on_line(f"{name}=={ver}")
        return None
    save = flags["save"]
    uv = _uv()
    if not uv:
        return {"v": 1, "save": save, "items": [_item(r, "failed", message=NO_UV) for r in reqs]}
    overlay = _overlay()
    os.makedirs(overlay, exist_ok=True)
    have = installed()
    asked = {canon(name_of(r)) for r in reqs}
    dependents = [d for c, d in have.items() if c not in asked and asked & set(d[2])]
    others = [d for c, d in have.items() if c not in asked]
    prefer = [] if flags["upgrade"] else [have[c] for c in asked if c in have]
    with tempfile.TemporaryDirectory(prefix="pp-pip-") as tmp:
        files = {
            "in.txt": [*reqs, *(x for d in dependents if (x := _pin(d[0], d[1])))],
            "constraints.txt": [x for d in others if (x := _pin(d[0], d[1]))],
            "out.txt": [x for d in prefer if (x := _pin(d[0], d[1]))],
        }
        for n, lines in files.items():
            with open(os.path.join(tmp, n), "w") as f:
                f.write("".join(f"{x}\n" for x in lines))
        compile_cmd = [uv, "pip", "compile", "--quiet", "--no-header", "--no-annotate", "--python", sys.executable,
                       "-c", os.path.join(tmp, "constraints.txt"), "-o", os.path.join(tmp, "out.txt"),
                       os.path.join(tmp, "in.txt")]  # fmt: skip
        if flags["upgrade"]:
            for c in sorted(asked):
                compile_cmd += ["--upgrade-package", c]
        try:
            rc, tail = _run(compile_cmd, on_line)
        except Interrupted:
            return {"v": 1, "save": save, "items": [_item(r, "failed", message="Interrupted.") for r in reqs]}
        if rc != 0:
            text = "\n".join(tail).lower()
            clash = sorted(
                n for c, (n, _v, _r) in have.items() if c not in asked and (c in text or n.lower() in text)
            )
            msg = "Nothing was installed; requirements.txt is unchanged."
            if clash:
                msg += f" It clashes with what's here ({', '.join(clash[:3])}): change requirements.txt, then Stop and start."
            return {"v": 1, "save": save, "items": [_item(r, "failed", message=msg) for r in reqs]}
        got = _read_pins(os.path.join(tmp, "out.txt"))
    new = {c: nv for c, nv in got.items() if c not in have or have[c][1] != nv[1]}
    if new:
        try:
            rc, _tail = _run([uv, "pip", "install", "--python", sys.executable, "--target", overlay, "--no-deps",
                              *(f"{n}=={v}" for n, v in new.values())], on_line)  # fmt: skip
        except Interrupted:
            importlib.invalidate_caches()
            now = installed([overlay])
            landed = [f"{n} {v}" for c, (n, v) in new.items() if c in now and now[c][1] == v]
            msg = "Interrupted." + (f" In this kernel's overlay now: {', '.join(landed)}." if landed else "")
            return {"v": 1, "save": save, "items": [_item(r, "failed", message=msg) for r in reqs]}
        if rc != 0:
            msg = "Nothing was installed; requirements.txt is unchanged."
            return {"v": 1, "save": save, "items": [_item(r, "failed", message=msg) for r in reqs]}
        importlib.invalidate_caches()
        site.addsitedir(overlay)  # runs new .pth files
    flags_new = _flags(new) if new else {}
    worst = max((_RANK[f] for c, f in flags_new.items() if c not in asked), default=0)
    items = []
    for r in reqs:
        c = canon(name_of(r))
        if c in new:
            status = flags_new.get(c, "installed")
            if _RANK[status] < worst:
                status = next(k for k, v in _RANK.items() if v == worst)
            loaded = have[c][1] if c in have else None
            items.append(_item(r, status, name=new[c][0], version=new[c][1], loaded=loaded))
        else:
            if c in have:
                items.append(_item(r, "already", name=have[c][0], version=have[c][1]))
            else:
                name, ver = got.get(c, (name_of(r), ""))
                items.append(_item(r, "already", name=name, version=ver or None))
    return {"v": 1, "save": save, "items": items}


# ---- in the kernel: the entry points ----------------------------------------------------------------------
def sentence(result: dict[str, Any]) -> str:
    """The text/plain stand-in for the result (Jupyter elsewhere shows this)."""
    out = []
    for it in result.get("items", []):
        st, name, ver = it.get("status"), it.get("name") or it.get("req"), it.get("version")
        if st == "installed":
            out.append(f"{name} {ver} is ready in this kernel.")
        elif st == "restart":
            out.append(f"{name} {it.get('loaded')} is already loaded: restart the kernel to use {ver}.")
        elif st == "stop_start":
            out.append(f"{name} {ver} was installed but can't load in this kernel: Stop and start.")
        elif st == "already":
            out.append(f"{name} {ver} is already here.")
        else:
            out.append(str(it.get("message") or "Nothing was installed."))
    return "\n".join(out)


def _display(data: dict[str, Any]) -> None:
    display: Any = importlib.import_module("IPython.display").display
    display(data, raw=True)


def cli(args: list[str], *, capture: list[str] | None = None) -> int:
    """One pip command in the kernel: uv's lines into the cell (or `capture`), then the result. 0 when every
    item went in (or was already here)."""
    p = parse(args)
    if not isinstance(p, str) and p[0] == "install":
        names = ", ".join(p[1])
        _display(
            {
                MIME: {"v": 1, "state": "running", "reqs": p[1]},
                "text/plain": f"Installing {names} into this kernel…",
            }
        )

    def line(s: str) -> None:
        if capture is not None:
            capture.append(s)
        else:
            print(s, flush=True)

    res = install(args, on_line=line)
    if res is None:
        return 0
    _display({MIME: res, "text/plain": sentence(res)})
    return 1 if any(it["status"] in ("failed", "refused") for it in res["items"]) else 0


def queued(gen: int, seq: int) -> None:
    """The notice's Install (a `pkgs` request): its lines were written by the supervisor, never put in code."""
    path = os.path.join(str(_cfg.get("kdir") or ""), "pkgs-in", f"{int(gen)}-{int(seq)}.json")
    with open(path) as f:
        lines = json.load(f)
    lines = (
        [x for x in lines if isinstance(x, str) and is_req(x)][:MAX_ITEMS] if isinstance(lines, list) else []
    )
    if lines:
        cli(["install", *lines])


_PIP = re.compile(r"pip(?:3(?:\.\d+)?)?")
_PY = re.compile(r"python(?:3(?:\.\d+)?)?")
_OPS = re.compile(r"\|\||&&|[|;<>`]|\$\(")
OPS = "ops"


def pip_args(argv: list[str]) -> list[str] | None:
    """The pip arguments when this command line is pip for this kernel, else None."""
    if not argv:
        return None
    a0 = argv[0]
    if _PIP.fullmatch(a0):
        return argv[1:]
    if a0 == "uv" and argv[1:2] == ["pip"]:
        return argv[2:]
    me = _PY.fullmatch(a0) or (os.sep in a0 and os.path.abspath(a0) == os.path.abspath(sys.executable))
    if me and argv[1:3] == ["-m", "pip"]:
        return argv[3:]
    return None


def route(cmd: str) -> list[str] | str | None:
    """A shell line (already expanded): pip's arguments, OPS (pip mixed with shell operators), or None."""
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return OPS if re.match(r"\s*(?:pip|python|uv)", cmd) else None
    args = pip_args(argv)
    if args is None:
        return None
    return OPS if _OPS.search(cmd) else args


def hook(ip: Any) -> None:
    """In the kernel's startup file: `%pip`, `%uv pip`, `!pip …` and friends install through `cli`."""
    system, getoutput = ip.system, ip.getoutput

    def routed_system(cmd: str, *a: Any, **k: Any) -> Any:
        r = route(ip.var_expand(cmd, depth=1))
        if r is None:
            return system(cmd, *a, **k)
        if r == OPS:
            print(USE_PIP, file=sys.stderr)
            ip.user_ns["_exit_code"] = 1
            return None
        ip.user_ns["_exit_code"] = cli(list(r))
        return None

    def routed_getoutput(cmd: str, *a: Any, **k: Any) -> Any:
        r = route(ip.var_expand(cmd, depth=1))
        if r is None:
            return getoutput(cmd, *a, **k)
        from IPython.utils.text import SList

        if r == OPS:
            print(USE_PIP, file=sys.stderr)
            ip.user_ns["_exit_code"] = 1
            return SList([])
        lines: list[str] = []
        ip.user_ns["_exit_code"] = cli(list(r), capture=lines)
        return SList(lines)

    def pip_magic(line: str) -> None:
        try:
            cli(shlex.split(line))
        except ValueError:
            print(USE_PIP, file=sys.stderr)

    def uv_magic(line: str) -> None:
        try:
            argv = shlex.split(line)
        except ValueError:
            argv = []
        if argv[:1] != ["pip"]:
            print(USE_PIP, file=sys.stderr)
            return
        cli(argv[1:])

    ip.system = routed_system
    ip.getoutput = routed_getoutput
    ip.register_magic_function(pip_magic, "line", "pip")
    ip.register_magic_function(uv_magic, "line", "uv")


def startup(kdir: str, ip: Any) -> None:
    """Every kernel start (Restart included): the overlay's .pth files, then the hooks."""
    configure(kdir)
    with contextlib.suppress(OSError):
        os.makedirs(_overlay(), exist_ok=True)
    site.addsitedir(_overlay())
    hook(ip)
