"""RunPod pods over REST v2 (docs/phases/M6.md §1.3), plain httpx.

A run on RunPod is: create a pod (after your confirmation of the cost) → wait for SSH → the SSH runner's
flow (upload, env, detached run, log, results back) → terminate. Guards that don't need the laptop:

- the pod is named `paperpath-<run_id>`, and that name is saved before the create call;
- `stopAt` (RunPod stops the pod at that time) and `restarts = {policy: NEVER, terminateOnExit: true}`;
- the pod's main process is DEADMAN below: it exits at the deadline, when nothing has run for the idle
  limit, or when a finished run (or a notebook kernel that ended) wasn't collected within the grace period;
  its exit terminates the pod. A live kernel supervisor counts as busy, so a notebook session outlives
  PaperPath being closed (docs/phases/M9b.md §9b.4); for a session the idle limit is a boot allowance only.
  PaperPath touches `.heartbeat` around every transfer and `.syncing` while it brings volumes home, so
  neither a long upload nor a long final sync looks idle (docs/phases/M9c.md §c.3);
- no persistent volume, so even a stopped pod bills nothing.

The app's own SSH key (`<home>/runpod/id_ed25519`) goes in as the pod's PUBLIC_KEY: your account's SSH keys
are never read or changed.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

API = "https://api.runpod.io/v2"
IMAGE = "runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04"
# CPU pods: Runpod's own CPU base image (python3, openssh-server; ~700 MB), not the CUDA one (§9.10.7 item 8)
CPU_IMAGE = "runpod/base:3.0.0-ubuntu2404"
PRICE_SLACK = 1.02  # a created pod's `cost` may be up to 2% (plus half a cent) over the estimate (rounding)
NAME_PREFIX = "paperpath-"
DEFAULT_BUDGET = 5.0
DEFAULT_MONTHLY_CAP = 20.0
IDLE_S = 15 * 60
GRACE_S = 10 * 60
SETUP_S = 15 * 60  # pull, boot, env install before the run's own time limit starts
FRESH_S = 120  # a heartbeat younger than this means PaperPath is there
KEEP_MAX_MIN = 120  # "keep the pod up N min after the run" (billed)
# volumes go to a pod over your connection: a range until this runner has measured its own (§c.3)
UPLOAD_BPS = (4 * 1024**2, 10 * 1024**2)
DISK_GB = {"gpu": 40, "cpu": 20}  # a pod's container disk without volumes
RW_MIN_BYTES = 1024**3  # a read-write volume grows during the run: reserve for at least this coming back
# install id since M9a-3; a notebook session (nbs-) holds a pod too since M9b-2a
_RUN_NAME = re.compile(r"^paperpath-(?:([0-9a-f]{12})-)?(run|val|nbs)-[0-9a-f]{12}$")

# The pod's main process. Its exit terminates the pod (terminateOnExit).
DEADMAN = r"""
import glob, json, os, subprocess, time
deadline = float(os.environ["PP_DEADLINE"])
idle = float(os.environ.get("PP_IDLE_S", "900"))
grace = float(os.environ.get("PP_GRACE_S", "600"))
fresh = float(os.environ.get("PP_FRESH_S", "120"))
tick = float(os.environ.get("PP_TICK_S", "5"))
base = os.path.expanduser(os.environ.get("PP_BASE", "~/pp"))
boot = time.time()
last_busy = boot


def wrappers_alive():
    alive = False
    for pidf in glob.glob(os.path.join(base, "runs", "*", "wrapper.pid")):
        d = os.path.dirname(pidf)
        if os.path.exists(os.path.join(d, "state.json")):
            continue
        try:
            os.kill(int(open(pidf).read().strip()), 0)
            alive = True
        except (OSError, ValueError):
            pass
    return alive


def newest_state_age():
    states = glob.glob(os.path.join(base, "runs", "*", "state.json"))
    return min((time.time() - os.path.getmtime(s) for s in states), default=None)


# notebook kernels (M9b-2c): (a supervisor is alive, seconds since the newest kernel ended). Alive = its
# state.json has no end and its heartbeat is fresh; a killed supervisor's heartbeat goes stale, so it stops
# counting without ever writing an end.
def kernels():
    now, alive, ended = time.time(), False, None
    for s in glob.glob(os.path.join(base, "kernels", "*", "state.json")):
        try:
            with open(s) as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        if st.get("alive") and now - float(st.get("heartbeat") or 0) < fresh:
            alive = True
        elif st.get("ended_at"):
            age = now - float(st["ended_at"])
            ended = age if ended is None else min(ended, age)
    return alive, ended


def age_of(name):
    try:
        return time.time() - os.path.getmtime(os.path.join(base, name))
    except OSError:
        return None


def why():
    global last_busy
    now = time.time()
    if now >= deadline:
        return "deadline"
    hb = age_of(".heartbeat")  # PaperPath touches it while connected (every transfer, polling)
    sy = age_of(".syncing")  # PaperPath is bringing volumes home: busy, even after the run ended
    k_alive, k_ended = kernels()
    busy = wrappers_alive() or k_alive or (hb is not None and hb < fresh) or (sy is not None and sy < idle)
    if busy:
        last_busy = now
    ages = [a for a in (newest_state_age(), k_ended) if a is not None]
    if not busy and ages and min(ages) > grace:  # a run or a kernel ended and nobody came for it
        return "not collected"
    if not busy and now - last_busy > idle:
        return "idle"
    return None


while True:
    r = why()
    if r:
        print("paperpath dead-man switch: exiting (" + r + "), which terminates this pod", flush=True)
        # "[.]": this script's own text (in every dead-man's command line) must not match
        subprocess.call(["pkill", "-TERM", "-f", "_pp_remote[.]py"])
        # this folder's kernel supervisors only (a test's fake pod shares the machine with other kernels)
        pat = "".join("\\" + ch if ch in ".^$*+?{}[]|()\\" else ch for ch in os.path.join(base, "kernels"))
        subprocess.call(["pkill", "-TERM", "-f", pat + "/nbs-[0-9a-f]+/_pp_kernel[.]py"])
        break
    time.sleep(tick)
"""


class RunPodError(Exception):
    """Shown to you as-is."""


def api_base() -> str:
    # dev and tests point this at `paperpath dev fake-runpod`; never honoured outside dev mode
    if os.environ.get("PAPERPATH_DEV") == "1" and os.environ.get("PAPERPATH_RUNPOD_API"):
        return os.environ["PAPERPATH_RUNPOD_API"].rstrip("/")
    return API


def remote_dir(pod_id: str) -> str:
    """The runner folder on the pod (relative to root's home). Dev: a template with {pod} (the fake)."""
    if os.environ.get("PAPERPATH_DEV") == "1" and os.environ.get("PAPERPATH_RUNPOD_REMOTE_DIR"):
        return os.environ["PAPERPATH_RUNPOD_REMOTE_DIR"].format(pod=pod_id)
    return "pp"


def pod_name(run_id: str, install: str | None = None) -> str:
    """`paperpath-<install id>-<run id>` (M9a-3); without an install id, the old `paperpath-<run id>`."""
    n = NAME_PREFIX + (f"{install}-" if install else "") + run_id
    if not _RUN_NAME.fullmatch(n):
        raise RunPodError("Bad run id.")
    return n


def is_ours(name: str | None, install: str | None = None) -> bool:
    """A PaperPath pod of this install, or an old-style one (named before install ids). Another install's
    pods are never ours."""
    m = _RUN_NAME.fullmatch(name or "")
    if m is None:
        return False
    return m.group(1) is None or install is None or m.group(1) == install


@dataclass
class Estimate:
    gpu_id: str
    count: int
    cloud: str
    price_per_hr: float
    max_hours: float
    total: float
    budget: float
    month_spent: float
    monthly_cap: float
    ok: bool
    reason: str | None


def plan_run(
    *,
    price_per_gpu: float,
    count: int,
    run_timeout_s: float,
    budget: float,
    month_spent: float,
    monthly_cap: float,
    setup_s: float = SETUP_S,
) -> tuple[float, float, float, str | None]:
    """→ (price/hr, max hours, worst-case total, refusal reason or None). `setup_s`: billed time before the
    run's own limit starts (a pod's boot and install; a Modal sandbox's margin)."""
    price = round(price_per_gpu * count, 4)
    if price <= 0:
        return price, 0, 0, "This machine has no price right now."
    want_h = (run_timeout_s + setup_s) / 3600
    max_h = min(want_h, budget / price)
    total = round(price * max_h, 2)
    if budget <= 0:
        return price, 0, 0, "Set a budget above $0 for this run."
    if max_h * 3600 < setup_s + 60:
        return (
            price,
            max_h,
            total,
            (
                f"${budget:.2f} buys {max_h * 60:.0f} minutes of this machine: not enough to set up and run. Raise the per-run limit or pick a smaller machine."
            ),
        )
    if month_spent + total > monthly_cap + 1e-9:
        return (
            price,
            max_h,
            total,
            (
                f"This run could cost up to ${total:.2f}, and ${month_spent:.2f} of this month's ${monthly_cap:.2f} cap is spent. "
                "Raise the monthly cap in Preferences → Compute, or lower this run's budget."
            ),
        )
    return price, max_h, total, None


def transfer_s(nbytes: float, bps: float) -> float:
    """Worst-case seconds to move `nbytes` at `bps` (a minute of overhead per transfer)."""
    return 0.0 if nbytes <= 0 else 60 + nbytes / bps


def upload_rate(measured: float | None) -> tuple[float, float]:
    """(slow, fast) bytes/s for estimates: the measured rate (half of it for the worst case) or the range."""
    if measured and measured > 0:
        return max(256 * 1024, measured / 2), measured
    return UPLOAD_BPS


def plan_volumes(vols: list[dict[str, Any]], *, kind: str, keep_s: float = 0, measured_bps: float | None = None,
                 cpu_disk_cap_gb: int | None = None) -> dict[str, Any]:  # fmt: skip
    """What attached volumes add to a pod (§c.3, §R 16-17): the upload before the run (billed), the reserve
    kept at the end to bring read-write volumes home (each at least RW_MIN_BYTES, since the run fills them;
    plus "keep the pod up"), and the disk they need (sent
    straight into the run's folder: no cache, so ×1). `vols`: [{bytes, mode}]. Refuses a CPU pod whose disk
    can't hold them."""
    total = sum(int(v.get("bytes") or 0) for v in vols)
    back = sum(max(RW_MIN_BYTES, int(v.get("bytes") or 0)) for v in vols if v.get("mode") == "rw")
    slow, fast = upload_rate(measured_bps)
    disk = max(DISK_GB[kind], DISK_GB[kind] // 2 + math.ceil(total / 1024**3))
    reason = None
    if kind == "cpu" and total and cpu_disk_cap_gb is not None and disk > cpu_disk_cap_gb:
        reason = (
            f"The attached volumes need about {disk} GB of disk; this CPU pod holds at most {cpu_disk_cap_gb} GB. "
            "Choose more vCPUs or a GPU pod, or attach less."
        )
    return {
        "bytes": total, "back_bytes": back,
        "upload_s": transfer_s(total, slow),
        "upload_minutes": [round(transfer_s(total, fast) / 60), round(transfer_s(total, slow) / 60)] if total else [0, 0],
        "reserve_s": transfer_s(back, slow) + max(0.0, keep_s), "keep_s": max(0.0, keep_s),
        "disk_gb": disk, "reason": reason,
    }  # fmt: skip


def deadline_for(max_hours: float, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) + timedelta(seconds=math.floor(max_hours * 3600))


def cost_of(price_per_hr: float, started: datetime, ended: datetime) -> float:
    return round(price_per_hr * max(0.0, (ended - started).total_seconds()) / 3600, 4)


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


# ---- the app's own SSH key ---------------------------------------------------------------------------
def app_key(home: Path) -> Path:
    d = home / "runpod"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    k = d / "id_ed25519"
    if not k.exists():
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "paperpath-runpod", "-f", str(k)],
            check=True,
        )
    return k


def public_key(home: Path) -> str:
    return (app_key(home).with_suffix(".pub")).read_text().strip()


def known_hosts(home: Path, pod_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pod_id):
        raise RunPodError("Bad pod id.")
    return home / "runpod" / f"known_hosts_{pod_id}"


# ---- the API -----------------------------------------------------------------------------------------
class Client:
    def __init__(self, key: str, *, base: str | None = None, timeout: float = 30) -> None:
        if not key:
            raise RunPodError("Add your RunPod API key in Preferences → Compute first.")
        self.base = base or api_base()
        self.http = httpx.AsyncClient(
            base_url=self.base,
            timeout=timeout,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "paperpath"},
        )

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.http.aclose()

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = await self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise RunPodError(f"Couldn't reach RunPod ({type(e).__name__}). Check your connection.") from None
        if r.status_code in (401, 403):
            raise RunPodError(
                "RunPod refused the API key. Check it in Preferences → Compute (it needs pod and catalog access)."
            )
        if r.status_code == 404:
            return None
        if r.status_code == 429:
            raise RunPodError(
                f"RunPod is limiting requests. Try again in {r.headers.get('Retry-After', 'a few')} seconds."
            )
        if r.status_code == 409:
            raise RunPodError(f"RunPod couldn't do that right now: {_msg(r)}")
        if r.status_code >= 400:
            raise RunPodError(f"RunPod answered {r.status_code}: {_msg(r)}")
        if r.status_code == 204 or not r.content:
            return {}
        return r.json()

    async def gpus(self) -> list[dict[str, Any]]:
        d = await self._req("GET", "/catalog/gpus", params={"product": "POD", "include": "AVAILABILITY"})
        out = []
        for g in (d or {}).get("gpus", []):
            price = g.get("price") or {}
            out.append({
                "id": g.get("id"), "name": g.get("name") or g.get("id"), "memory": g.get("memory"),
                # the live catalogue reports 0 for a cloud that doesn't offer the GPU: not offered, not free
                "secure": price.get("secure") or None, "community": price.get("community") or None,
                "max_secure": (g.get("maxCount") or {}).get("secure"),
                "max_community": (g.get("maxCount") or {}).get("community"),
                "availability": g.get("availability"),
            })  # fmt: skip
        return sorted(out, key=lambda g: g["secure"] or g["community"] or 1e9)

    async def cpus(self) -> list[dict[str, Any]]:
        """CPU pod types (`/v2/catalog/cpus`): price per vCPU per hour (Secure cloud), memory per vCPU."""
        d = await self._req("GET", "/catalog/cpus", params={"product": "POD", "include": "AVAILABILITY"})
        out = []
        for c in (d or {}).get("cpus", []):
            v, price = c.get("vcpu") or {}, c.get("price") or {}
            out.append({
                "id": c.get("id"), "name": c.get("name") or c.get("id"), "group": c.get("group"),
                "vcpu_min": v.get("min") or 2, "vcpu_max": v.get("max") or 32,
                "ram_gb_per_vcpu": c.get("ramGbPerVcpu"), "max_disk_gb_per_vcpu": c.get("maxContainerDiskGbPerVcpu"),
                "price_per_vcpu": price.get("securePerVcpu") or None, "availability": c.get("availability"),
            })  # fmt: skip
        return sorted(out, key=lambda c: c["price_per_vcpu"] or 1e9)

    async def create(
        self, *, name: str, stop_at: datetime, env: dict[str, str], args: str, cloud: str = "SECURE",
        gpu_id: str | None = None, count: int = 1, cpu_id: str | None = None, vcpu: int = 0,
        image: str | None = None, disk_gb: int = 40,
    ) -> dict[str, Any]:  # fmt: skip
        """A GPU pod (`gpu_id`, `count`) or a CPU pod (`cpu_id`, `vcpu`): exactly one of the two."""
        if bool(gpu_id) == bool(cpu_id):
            raise ValueError("a pod has a GPU or a CPU type, not both or neither")
        machine = (
            {"gpu": {"id": gpu_id, "count": count}} if gpu_id else {"cpu": {"id": cpu_id, "vcpuCount": vcpu}}
        )
        body = {
            "name": name, "image": image or (IMAGE if gpu_id else CPU_IMAGE), **machine,
            "cloud": cloud if gpu_id else "SECURE", "disk": disk_gb,
            "env": env, "ports": ["22/tcp"], "startSsh": True, "args": args,
            "stopAt": stop_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "restarts": {"policy": "NEVER", "terminateOnExit": True},
        }  # fmt: skip
        d = await self._req("POST", "/pods", json=body)
        if not d or not d.get("id"):
            raise RunPodError("RunPod didn't return a pod.")
        return dict(d)

    async def get(self, pod_id: str) -> dict[str, Any] | None:
        d = await self._req("GET", f"/pods/{pod_id}")
        return dict(d) if d else None

    async def list(self) -> list[dict[str, Any]]:
        d = await self._req("GET", "/pods")
        items = d.get("pods", d) if isinstance(d, dict) else d
        return list(items or [])

    async def terminate(self, pod_id: str) -> None:
        await self._req("DELETE", f"/pods/{pod_id}")


def _msg(r: httpx.Response) -> str:
    try:
        j = r.json()
        return str(j.get("message") or j.get("error") or j)[:300]
    except ValueError:
        return r.text[:300]


def ssh_of(pod: dict[str, Any]) -> tuple[str, int, str] | None:
    """(host, port, user) of the pod's direct SSH, once it's up."""
    d = (pod.get("ssh") or {}).get("direct") or {}
    if d.get("host") and d.get("port"):
        return str(d["host"]), int(d["port"]), str(d.get("username") or "root")
    for p in (pod.get("runtime") or {}).get("ports") or []:
        if int(p.get("private", 0)) == 22 and p.get("ip") and p.get("public"):
            return str(p["ip"]), int(p["public"]), "root"
    return None


def pod_args() -> str:
    """The pod's main command: RunPod's start script (sshd with PUBLIC_KEY) in the background, then DEADMAN."""
    return (
        "bash -c '( [ -x /start.sh ] && /start.sh ) >/tmp/start.log 2>&1 & exec python3 -c \"$PP_DEADMAN\"'"
    )
