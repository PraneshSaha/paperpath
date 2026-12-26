"""Remote runs over SSH (docs/phases/M6.md §1.2), shared by the SSH and RunPod runners.

Layout on the host, under the runner's folder (default `.paperpath-remote`, relative to the login's home):
  envs/<hash>/            a uv venv, `.ok` once installed
  runs/<run_id>/          the run dir: your files, tests, run.json, log.txt, state.json, wrapper.pid, tb/
  datasets/<slug>/        a dataset's files and subset index files (rsynced once, incrementally)

A run is started detached (`nohup`) under `_pp_remote.py`, which puts the work in its own process group,
enforces the time limit (and, on pods, an idle limit), and writes state.json when it ends. So a dropped
connection, a closed laptop or a restarted server never kills it: the server polls log.txt and
state.json and reattaches by run id.

Nothing from a host config, path or run id reaches a remote shell unquoted: every piece is validated and
passed through shlex.quote.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The wrapper the host runs: python3 (any 3.8+) or the env's python.
WRAPPER_NAME = "_pp_remote.py"
WRAPPER = r'''
"""PaperPath remote run wrapper (generated). Usage: python _pp_remote.py run.json"""
import json, os, signal, subprocess, sys, time

spec = json.load(open(sys.argv[1]))
try:
    os.setsid()  # leave the ssh session: a dropped connection doesn't reach us
except OSError:
    pass  # already a session leader (a Modal sandbox's main process)
here = os.getcwd()
open(os.path.join(here, "wrapper.pid"), "w").write(str(os.getpid()))
env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL") if k in os.environ}
env.setdefault("LANG", "C.UTF-8")
fill = lambda v: v.replace("{run}", here) if isinstance(v, str) else v
env.update({k: fill(v) for k, v in (spec.get("env") or {}).items()})
spec["cmd"] = [fill(x) for x in spec["cmd"]]
log_path = os.path.join(here, "log.txt")
log = open(log_path, "ab", buffering=0)
t0 = time.time()
state = {"returncode": None, "timed_out": False, "cancelled": False, "idle": False}
child = subprocess.Popen(spec["cmd"], cwd=here, env=env, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)


def kill(sig=signal.SIGTERM):
    try:
        os.killpg(child.pid, sig)
    except OSError:
        pass


def on_term(*_):
    state["cancelled"] = True
    kill()


signal.signal(signal.SIGTERM, on_term)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
timeout = float(spec.get("timeout_s") or 0)
idle = float(spec.get("idle_s") or 0)
last_size, last_change = 0, time.time()
while child.poll() is None:
    time.sleep(0.5)
    now = time.time()
    if timeout and now - t0 > timeout and not state["timed_out"]:
        state["timed_out"] = True
        kill()
    if idle:
        try:
            s = os.path.getsize(log_path)
        except OSError:
            s = 0
        if s != last_size:
            last_size, last_change = s, now
        elif now - last_change > idle and not state["idle"]:
            state["idle"] = True
            kill()
    if (state["timed_out"] or state["cancelled"] or state["idle"]) and now - t0 > 0:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kill(signal.SIGKILL)
state["returncode"] = child.returncode
state["seconds"] = round(time.time() - t0, 2)
tmp = os.path.join(here, "state.json.tmp")
json.dump(state, open(tmp, "w"))
os.replace(tmp, os.path.join(here, "state.json"))
'''

# common places uv lands; ssh's non-login shell doesn't read the profile that adds them
_PATH_PREFIX = "$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin"

_HOST = re.compile(r"^(?!-)[A-Za-z0-9._-]{1,253}$")
_USER = re.compile(r"^(?!-)[A-Za-z0-9._-]{1,64}$")
_DIR = re.compile(r"^(?!-)(?!.*\.\.)[A-Za-z0-9._/~-]{1,200}$")
_RUN = re.compile(r"^(run|val)-[0-9a-f]{12}$")
_HASH = re.compile(r"^[0-9a-f]{16}$")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")


class RemoteError(Exception):
    """Shown to you as-is."""


def control_dir() -> Path:
    """Short folder for ssh ControlPath sockets (Unix sockets have a ~104-byte path limit)."""
    d = Path("/tmp") / f"pp-ssh-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    return d


@dataclass
class Target:
    """Where an SSH host is and how to reach it. `host` is an ssh_config alias or a hostname."""

    host: str
    user: str | None = None
    port: int | None = None
    key_path: str | None = None
    remote_dir: str = ".paperpath-remote"
    ssh_config: str | None = None  # dev and tests: a private ssh_config (PAPERPATH_SSH_CONFIG)
    # SSH hosts: the key must already be known (yes). A pod PaperPath just created: accept-new, into that
    # pod's own known_hosts file.
    host_keys: str = "yes"
    known_hosts: str | None = None
    extra_opts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not _HOST.fullmatch(self.host):
            raise RemoteError("The host name can only have letters, digits, dots, dashes and underscores.")
        if self.user is not None and not _USER.fullmatch(self.user):
            raise RemoteError("The user name can only have letters, digits, dots, dashes and underscores.")
        if self.port is not None and not 0 < int(self.port) < 65536:
            raise RemoteError("The port must be between 1 and 65535.")
        if not _DIR.fullmatch(self.remote_dir) or (
            self.remote_dir.startswith("~") and not self.remote_dir.startswith("~/")
        ):
            raise RemoteError("The remote folder can only have letters, digits and ./_-~ (no ..).")
        if self.host_keys not in ("yes", "accept-new"):
            raise RemoteError("Bad host key policy.")
        if self.key_path is not None:
            p = Path(self.key_path).expanduser()
            if not p.is_file():
                raise RemoteError(f"There's no key file at {self.key_path}.")
        self.ssh_config = self.ssh_config or os.environ.get("PAPERPATH_SSH_CONFIG") or None

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> Target:
        return cls(
            host=str(cfg.get("host") or ""),
            user=cfg.get("user") or None,
            port=int(cfg["port"]) if cfg.get("port") else None,
            key_path=cfg.get("key_path") or None,
            remote_dir=str(cfg.get("remote_dir") or ".paperpath-remote"),
        )

    @property
    def base(self) -> str:
        """The runner folder, as the remote shell sees it (relative paths are under the login's home)."""
        d = self.remote_dir
        if d.startswith("~/"):
            return "$HOME/" + d[2:]
        # relative folders are under the home directory wherever the command runs (runs cd into their dir)
        return d if d.startswith("/") else "$HOME/" + d

    @property
    def rsync_base(self) -> str:
        d = self.remote_dir
        return d[2:] if d.startswith("~/") else d

    @property
    def dest(self) -> str:
        return f"{self.user}@{self.host}" if self.user else self.host

    def ssh_opts(self, control: str = "no") -> list[str]:
        o = [
            "-o", "BatchMode=yes",
            "-o", f"StrictHostKeyChecking={self.host_keys}",
            "-o", "ConnectTimeout=12",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            # reuse the shared connection when one is up (see master()); never start one implicitly, since
            # a forked master would hold this call's pipes open
            "-o", f"ControlMaster={control}",
            "-o", f"ControlPath={control_dir()}/%C",
            "-o", "LogLevel=ERROR",
        ]  # fmt: skip
        if self.known_hosts:
            o += ["-o", f"UserKnownHostsFile={self.known_hosts}"]
        if self.ssh_config:
            o = ["-F", self.ssh_config, *o]
        if self.port:
            o += ["-p", str(self.port)]
        if self.key_path:
            o += ["-i", str(Path(self.key_path).expanduser()), "-o", "IdentitiesOnly=yes"]
        return o + list(self.extra_opts)

    def ssh_argv(self, remote_cmd: str) -> list[str]:
        return ["ssh", *self.ssh_opts(), self.dest, "--", remote_cmd]

    def rsync_argv(
        self, src: str, dst: str, *, delete: bool = False, excludes: tuple[str, ...] = ()
    ) -> list[str]:
        e = " ".join(shlex.quote(x) for x in ["ssh", *self.ssh_opts()])
        a = ["rsync", "-a", "-e", e]
        if delete:
            a.append("--delete")
        for x in excludes:
            a += ["--exclude", x]
        return [*a, src, dst]

    def remote(self, rel: str) -> str:
        """`<dest>:<runner folder>/<rel>` for rsync."""
        return f"{self.dest}:{self.rsync_base.rstrip('/')}/{rel}"


@dataclass
class Out:
    returncode: int
    stdout: str
    stderr: str


async def call(
    argv: list[str],
    *,
    input_: bytes | None = None,
    timeout_s: float = 120,
    on_line: Callable[[str], Any] | None = None,
) -> Out:
    """Run ssh/rsync locally (never through a shell)."""
    p = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if input_ is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    if on_line is None:
        try:
            so, se = await asyncio.wait_for(p.communicate(input_), timeout_s)
        except TimeoutError:
            p.kill()
            await p.wait()
            return Out(124, "", "timed out")
        return Out(p.returncode or 0, so.decode(errors="replace"), se.decode(errors="replace"))
    assert p.stdout is not None and p.stderr is not None
    errs: list[str] = []

    async def pump_err() -> None:
        assert p.stderr is not None
        async for b in p.stderr:
            errs.append(b.decode(errors="replace"))

    async def pump() -> None:
        assert p.stdout is not None
        async for b in p.stdout:
            on_line(b.decode(errors="replace").rstrip("\n"))

    try:
        await asyncio.wait_for(asyncio.gather(pump(), pump_err(), p.wait()), timeout_s)
    except TimeoutError:
        p.kill()
        await p.wait()
        return Out(124, "", "timed out")
    return Out(p.returncode or 0, "", "".join(errs))


def ssh_error(o: Out, t: Target) -> str:
    """A plain sentence for the usual ssh failures."""
    e = o.stderr.strip()
    if "Host key verification failed" in e or "No ED25519 host key is known" in e or "host key is known" in e:
        return (
            f"{t.host}'s host key isn't known to this Mac yet. Connect once in a terminal to check and accept it: "
            f"ssh {'-p ' + str(t.port) + ' ' if t.port else ''}{t.dest}"
        )
    if "REMOTE HOST IDENTIFICATION HAS CHANGED" in e:
        return f"{t.host}'s host key has changed since you last connected. Check why before trusting it (ssh-keygen -R {t.host})."
    if "Permission denied" in e:
        return f"{t.dest} refused the key. PaperPath only uses keys (no passwords): check the key file or your ssh agent."
    if "Could not resolve hostname" in e:
        return f"Couldn't find the host {t.host}. Check the name, or the Host entry in ~/.ssh/config."
    if (
        "Connection refused" in e
        or "Operation timed out" in e
        or "Connection timed out" in e
        or o.returncode == 124
    ):
        return f"Couldn't connect to {t.host}{':' + str(t.port) if t.port else ''}. Is it on, and is sshd running?"
    return f"ssh to {t.host} failed: {e.splitlines()[-1] if e else 'exit ' + str(o.returncode)}"


_masters: dict[str, float] = {}


async def master(t: Target) -> None:
    """Start (or keep) one shared ssh connection to the host for a few minutes, with no pipes attached."""
    key = " ".join(t.ssh_opts()) + t.dest
    if time.monotonic() - _masters.get(key, -1e9) < 60:
        return
    chk = await asyncio.create_subprocess_exec(
        "ssh",
        *t.ssh_opts(),
        "-O",
        "check",
        t.dest,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    if await chk.wait() != 0:
        import tempfile

        with tempfile.TemporaryFile() as err:
            p = await asyncio.create_subprocess_exec(
                "ssh", *t.ssh_opts("yes"), "-o", "ControlPersist=300", "-f", "-N", t.dest,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=err,
            )  # fmt: skip
            rc = await p.wait()
            if rc != 0:
                err.seek(0)
                raise RemoteError(ssh_error(Out(255, "", err.read().decode(errors="replace")), t))
    _masters[key] = time.monotonic()


async def sh(t: Target, cmd: str, *, input_: bytes | None = None, timeout_s: float = 120) -> Out:
    """One remote shell command (already quoted by the caller)."""
    await master(t)
    o = await call(t.ssh_argv(cmd), input_=input_, timeout_s=timeout_s)
    if o.returncode == 255:
        raise RemoteError(ssh_error(o, t))
    return o


# ---- probe -------------------------------------------------------------------------------------------
PROBE = (
    "export PATH=" + _PATH_PREFIX + ":$PATH; "
    'echo "os=$(uname -sm)"; '
    'echo "python=$(python3 -V 2>&1)"; '
    'echo "uv=$(command -v uv || true)"; '
    'echo "uvv=$(uv --version 2>/dev/null || true)"; '
    'echo "rsync=$(command -v rsync || true)"; '
    "if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi --query-gpu=name,memory.total --format=csv,noheader "
    '| sed "s/^/gpu=/"; fi; '
    "mkdir -p {base} && echo \"free_kb=$(df -Pk {base} | awk 'NR==2{{print $4}}')\""
)


async def probe(t: Target) -> dict[str, Any]:
    o = await sh(t, PROBE.format(base=qbase(t)), timeout_s=40)
    info: dict[str, Any] = {"gpus": []}
    for ln in o.stdout.splitlines():
        k, _, v = ln.partition("=")
        if k == "gpu":
            info["gpus"].append(v.strip())
        elif k:
            info[k] = v.strip()
    info["ok"] = bool(info.get("uv")) and bool(info.get("rsync"))
    problems = []
    if not info.get("uv"):
        problems.append(
            "uv isn't installed there (curl -LsSf https://astral.sh/uv/install.sh | sh, on the host)"
        )
    if not info.get("rsync"):
        problems.append("rsync isn't installed there")
    info["problems"] = problems
    return info


def qbase(t: Target) -> str:
    """The runner folder for a remote shell: quoted, with $HOME expanded by the shell."""
    b = t.base
    if b.startswith("$HOME/"):
        return '"$HOME"/' + shlex.quote(b[len("$HOME/") :])
    return shlex.quote(b)


# ---- envs --------------------------------------------------------------------------------------------
async def env_ready(t: Target, h: str) -> bool:
    if not _HASH.match(h):
        raise RemoteError("Bad environment id.")
    o = await sh(t, f"test -f {qbase(t)}/envs/{h}/.ok && echo yes || echo no", timeout_s=30)
    return o.stdout.strip() == "yes"


async def install_env(
    t: Target, h: str, reqs: list[str], python_version: str, on_line: Callable[[str], Any]
) -> None:
    """uv venv + uv pip install on the host, streaming uv's output. Leaves `.ok` only on success."""
    if not _HASH.match(h):
        raise RemoteError("Bad environment id.")
    b, env = qbase(t), f"{qbase(t)}/envs/{h}"
    req_text = "\n".join(reqs) + "\n"
    cmd = (
        f"export PATH={_PATH_PREFIX}:$PATH; set -e; mkdir -p {b}/envs; "
        f"cat > {env}.req; rm -f {env}/.ok; "
        f"uv venv --clear --python {shlex.quote(python_version)} {env} 2>&1; "
        f"uv pip install --python {env}/bin/python -r {env}.req 2>&1; touch {env}/.ok"
    )
    await master(t)
    o = await call(t.ssh_argv(cmd), input_=req_text.encode(), timeout_s=60 * 60)
    for ln in (o.stdout + o.stderr).splitlines():
        on_line(ln)
    if o.returncode == 255:
        raise RemoteError(ssh_error(o, t))
    if o.returncode != 0:
        raise RemoteError(
            f"Installing the environment on {t.host} failed (exit {o.returncode}). The log has uv's output."
        )


async def ensure_env(
    t: Target, h: str, reqs: list[str], python_version: str, on_line: Callable[[str], Any]
) -> None:
    """The env `h` is on the host (installed the first time, with uv's output as lines)."""
    if not await env_ready(t, h):
        on_line(f"Installing the environment on {t.host} ({', '.join(reqs)})…")
        await install_env(t, h, reqs, python_version, on_line)
        on_line("Environment ready.")


async def uv_path(t: Target) -> str:
    """Where uv is on the host ("" when it isn't there): a kernel installs packages into itself with it
    (docs/phases/M9b.md §9b.13)."""
    o = await sh(t, f"export PATH={_PATH_PREFIX}:$PATH; command -v uv || true", timeout_s=30)
    p = o.stdout.strip().splitlines()[-1] if o.stdout.strip() else ""
    return p if p.startswith("/") else ""


async def ensure_uv(t: Target, on_line: Callable[[str], Any]) -> None:
    """Pods only (never on your own hosts): pip-install uv if the image lacks it."""
    o = await sh(
        t,
        f"export PATH={_PATH_PREFIX}:$PATH; command -v uv >/dev/null || python3 -m pip install -q uv 2>&1 | tail -3",
        timeout_s=600,
    )
    for ln in o.stdout.splitlines():
        on_line(ln)


async def touch_heartbeat(t: Target, *, syncing: bool = False) -> None:
    """A pod's dead-man reads these: `.heartbeat` (PaperPath is there) and `.syncing` (volumes coming home)."""
    extra = f" {qbase(t)}/.syncing" if syncing else ""
    await sh(t, f"mkdir -p {qbase(t)} && touch {qbase(t)}/.heartbeat{extra}", timeout_s=30)


async def env_python_device(t: Target, h: str, probe_src: str) -> str:
    o = await sh(t, f"{qbase(t)}/envs/{h}/bin/python -c {shlex.quote(probe_src)}", timeout_s=120)
    d = o.stdout.strip().splitlines()[-1] if o.stdout.strip() else ""
    return d if d in ("cuda", "mps", "cpu") else "cpu"


# ---- datasets ----------------------------------------------------------------------------------------
def dataset_slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "dataset"
    return s


async def push_dataset(t: Target, spec: dict[str, Any], on_line: Callable[[str], Any]) -> dict[str, Any]:
    """rsync the dataset folder and the subset index; returns the spec with paths for the run dir."""
    slug = dataset_slug(str(spec["name"]))
    if not _SLUG.match(slug):
        raise RemoteError("Bad dataset name.")
    out = dict(spec)
    root, index = Path(spec["root"]), Path(spec["index"])
    await sh(t, f"mkdir -p {qbase(t)}/datasets/{slug}/subsets", timeout_s=30)
    if root.is_dir() and any(root.iterdir()):
        on_line(f"Copying {spec['name']} to {t.host} (only what changed)…")
        o = await call(
            t.rsync_argv(str(root) + "/", t.remote(f"datasets/{slug}/data/"), excludes=("subsets/",)),
            timeout_s=6 * 3600,
        )
        if o.returncode:
            raise RemoteError(f"Copying the dataset to {t.host} failed: {o.stderr.strip()[-300:]}")
    o = await call(t.rsync_argv(str(index), t.remote(f"datasets/{slug}/subsets/{index.name}")), timeout_s=300)
    if o.returncode:
        raise RemoteError(f"Copying the subset to {t.host} failed: {o.stderr.strip()[-300:]}")
    # the run dir is <base>/runs/<id>: the dataset is two levels up
    out["root"] = f"../../datasets/{slug}/data"
    out["index"] = f"../../datasets/{slug}/subsets/{index.name}"
    return out


# ---- folders -----------------------------------------------------------------------------------------
def _names(out: str) -> list[str]:
    return [x for x in out.splitlines() if x and not x.endswith("/")]


async def push_tree(t: Target, local_dir: Path, rel: str, *, excludes: tuple[str, ...] = (),
                    timeout_s: float = 900) -> list[str]:  # fmt: skip
    """rsync a local folder into `<runner folder>/<rel>/` (only what changed; never deletes there).
    Returns the files sent."""
    await sh(t, f"mkdir -p {qbase(t)}/{shlex.quote(rel)}", timeout_s=30)
    a = t.rsync_argv(str(local_dir) + "/", t.remote(rel.rstrip("/") + "/"), excludes=excludes)
    a.insert(2, "--out-format=%n")
    o = await call(a, timeout_s=timeout_s)
    if o.returncode:
        raise RemoteError(f"Uploading to {t.host} failed: {o.stderr.strip()[-300:]}")
    return _names(o.stdout)


async def pull_tree(t: Target, rel: str, local: Path, *, max_mb: int | None = None) -> list[str] | None:
    """rsync `<runner folder>/<rel>` back to `local` (files over max_mb stay there). The files that came,
    or None when it couldn't."""
    local.parent.mkdir(parents=True, exist_ok=True)
    argv = t.rsync_argv(t.remote(rel), str(local))
    argv[argv.index("-a")] = "-rt"  # regular files and folders only: no links, owners or devices from there
    argv.insert(2, "--out-format=%n")
    if max_mb:
        argv.insert(2, f"--max-size={max_mb}m")
    o = await call(argv, timeout_s=600)
    return _names(o.stdout) if o.returncode == 0 else None


async def start_detached(t: Target, d: str, prep: str, cmd: str, out: str, ready: str) -> str:
    """Start `cmd` in the remote folder `d` (quoted), detached from the ssh session, its output into
    `out`; returns once the file `ready` exists (its contents), or raises with the output's tail."""
    script = (
        f"cd {d} && {prep} && "
        # not nohup: macOS's exits without a terminal. SIGHUP ignored here survives exec; the program
        # then calls setsid() and leaves the ssh session for good.
        f"(trap '' HUP; exec {cmd} >> {out} 2>&1 < /dev/null &) && "
        # a busy host can take a while to start Python: wait up to 30 s, then show what the output says
        f"for i in $(seq 1 300); do test -s {ready} && break; sleep 0.1; done; "
        f"if test -s {ready}; then echo __PP_OK__; cat {ready}; else echo 'nothing after 30 s'; tail -c 600 {out}; fi"
    )
    o = await sh(t, script, timeout_s=90)
    _out, ok, rest = o.stdout.partition("__PP_OK__\n")
    if o.returncode or not ok:
        raise RemoteError(f"It didn't start on {t.host}: {(o.stderr or o.stdout).strip()[-400:]}")
    return rest


# ---- runs --------------------------------------------------------------------------------------------
def check_run(run_id: str) -> str:
    if not _RUN.fullmatch(run_id):
        raise RemoteError("Bad run id.")
    return run_id


async def push_run(t: Target, local_dir: Path, run_id: str) -> None:
    check_run(run_id)
    (local_dir / WRAPPER_NAME).write_text(WRAPPER)
    await push_tree(t, local_dir, f"runs/{run_id}", excludes=("log.txt",))


def run_json(cmd: list[str], env: dict[str, str], timeout_s: float, idle_s: float | None) -> dict[str, Any]:
    return {"cmd": cmd, "env": env, "timeout_s": timeout_s, "idle_s": idle_s}


async def start_run(t: Target, run_id: str, python: str) -> None:
    """Start the wrapper detached; returns once its pid file exists."""
    check_run(run_id)
    pid = await start_detached(t, f"{qbase(t)}/runs/{run_id}", ": > log.txt && rm -f state.json wrapper.pid",
                               f"{python} {WRAPPER_NAME} run.json", "log.txt", "wrapper.pid")  # fmt: skip
    if not pid.strip().isdigit():
        raise RemoteError(f"The run didn't start on {t.host}: {pid.strip()[-400:]}")


@dataclass
class Poll:
    text: str
    size: int
    state: dict[str, Any] | None
    alive: bool


_SEP = "\n__PP_STATE__\n"


async def poll(t: Target, run_id: str, offset: int) -> Poll:
    """New log bytes since `offset`, and the end state once there is one."""
    check_run(run_id)
    d = f"{qbase(t)}/runs/{run_id}"
    cmd = (
        f"cd {d} 2>/dev/null || {{ echo MISSING; exit 0; }}; "
        f"tail -c +{int(offset) + 1} log.txt 2>/dev/null; printf '{_SEP}'; "
        "wc -c < log.txt 2>/dev/null | tr -d ' '; printf '\\n'; cat state.json 2>/dev/null; printf '\\n'; "
        'if test -s wrapper.pid && kill -0 "$(cat wrapper.pid)" 2>/dev/null; then echo alive; else echo dead; fi'
    )
    o = await sh(t, cmd, timeout_s=60)
    if o.stdout.startswith("MISSING"):
        return Poll("", offset, {"returncode": None, "missing": True}, False)
    text, _, rest = o.stdout.partition(_SEP)
    lines = [x.strip() for x in rest.split("\n") if x.strip()]
    size = int(lines[0]) if lines and lines[0].isdigit() else offset + len(text.encode())
    state = None
    for x in lines:
        if x.startswith("{"):
            try:
                state = json.loads(x)
            except ValueError:
                state = None
    alive = "alive" in lines
    return Poll(text, size, state, alive)


async def stop_run(t: Target, run_id: str) -> None:
    check_run(run_id)
    d = f"{qbase(t)}/runs/{run_id}"
    await sh(
        t,
        f'cd {d} 2>/dev/null && test -s wrapper.pid && kill -TERM "$(cat wrapper.pid)" 2>/dev/null; true',
        timeout_s=30,
    )


async def pull(t: Target, run_id: str, rel: str, local: Path, *, max_mb: int | None = None) -> bool:
    """rsync a file or folder of the run back (the report, TensorBoard logs, an experiment's outputs).
    With max_mb, larger files stay on the runner."""
    check_run(run_id)
    return await pull_tree(t, f"runs/{run_id}/{rel}", local, max_mb=max_mb) is not None


def now() -> float:
    return time.time()
