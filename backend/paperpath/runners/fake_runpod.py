"""A local stand-in for RunPod's REST v2 API, for tests and scenario runs (`paperpath dev fake-runpod`).

Its "pods" are the throwaway sshd from tests/backend/fixtures/sshd.py: a pod's PUBLIC_KEY is added to that
sshd's authorized_keys, `ssh.direct` points at it, and the pod's main process is the real dead-man script
(runpod.DEADMAN) run locally. So stopAt, terminateOnExit and the idle/deadline exits really happen: when
the script exits, the pod is TERMINATED, exactly as RunPod would do it.

Only the endpoints PaperPath uses: GET /v2/catalog/gpus, POST/GET /v2/pods, GET/DELETE /v2/pods/{id}.
The API key must be `rp_fake_test_key`. GET /__calls returns every request it saw.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import secrets
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

KEY = "rp_fake_test_key"
GPUS: list[dict[str, Any]] = [
    {
        "id": "NVIDIA RTX A4000",
        "name": "RTX A4000",
        "memory": 16,
        "price": {"secure": 0.17, "community": 0.09},
    },
    {
        "id": "NVIDIA GeForce RTX 4090",
        "name": "RTX 4090",
        "memory": 24,
        "price": {"secure": 0.69, "community": 0.34},
    },
    {  # like the live catalogue: a cloud that doesn't offer a GPU reports a price of 0
        "id": "NVIDIA GeForce RTX 3070",
        "name": "RTX 3070",
        "memory": 8,
        "price": {"secure": 0, "community": 0.13},
    },
    {
        "id": "NVIDIA A100 80GB PCIe",
        "name": "A100 80GB",
        "memory": 80,
        "price": {"secure": 1.64, "community": 1.19},
    },
]


# like the live /v2/catalog/cpus (checked 2026-12-18): price per vCPU per hour, Secure only
CPUS: list[dict[str, Any]] = [
    {"id": "cpu3c", "name": "Compute-Optimized", "group": "CPU3", "vcpu": {"min": 2, "max": 32}, "ramGbPerVcpu": 2,
     "maxContainerDiskGbPerVcpu": 10, "price": {"securePerVcpu": 0.03}, "availability": "HIGH"},
    {"id": "cpu5g", "name": "General Purpose", "group": "CPU5", "vcpu": {"min": 2, "max": 32}, "ramGbPerVcpu": 4,
     "maxContainerDiskGbPerVcpu": 10, "price": {"securePerVcpu": 0.046}, "availability": "HIGH"},
]  # fmt: skip


class Fake:
    def __init__(self, sshd_dir: Path, base_template: str, *, boot_s: float = 1.0) -> None:
        self.sshd_dir = sshd_dir
        self.base_template = base_template
        self.boot_s = boot_s
        self.pods: dict[str, dict[str, Any]] = {}
        self.procs: dict[str, asyncio.subprocess.Process] = {}
        self.calls: list[dict[str, Any]] = []
        self.tasks: set[asyncio.Task[Any]] = set()
        self.price_factor = 1.0  # POST /__price?factor=1.5: created pods cost more than the catalogue says

    def port(self) -> int:
        return int((self.sshd_dir / "port").read_text())

    def authorise(self, pub: str) -> None:
        ak = self.sshd_dir / "authorized_keys"
        cur = ak.read_text() if ak.exists() else ""
        if pub.strip() and pub.strip() not in cur:
            ak.write_text(cur.rstrip("\n") + "\n" + pub.strip() + "\n")

    async def start_pod(self, pid: str) -> None:
        pod = self.pods[pid]
        await asyncio.sleep(self.boot_s)
        if pod["status"] != "PROVISIONING":
            return
        env = {k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "USER", "LANG")}
        env.update(pod.get("env") or {})
        env["PP_BASE"] = self.base_template.format(pod=pid)
        Path(env["PP_BASE"]).mkdir(parents=True, exist_ok=True)
        with open(Path(env["PP_BASE"]) / "pod.log", "ab") as log:
            p = await asyncio.create_subprocess_exec(
                sys.executable, "-c", env.get("PP_DEADMAN", "import time; time.sleep(1e9)"),
                env=env, stdout=log, stderr=log, start_new_session=True,
            )  # fmt: skip
        self.procs[pid] = p
        pod.update(status="RUNNING", startedAt=_now(), _t0=time.time())
        self.tasks.add(asyncio.create_task(self._watch(pid, p)))

    async def _watch(self, pid: str, p: asyncio.subprocess.Process) -> None:
        pod = self.pods[pid]
        stop_at = _parse(pod.get("stopAt"))
        while p.returncode is None:
            if stop_at and datetime.now(UTC) >= stop_at:
                p.terminate()
                await p.wait()
                self._end(pid, "EXITED", "stopAt reached")
                return
            await asyncio.sleep(0.25)
        # the main process exited: terminateOnExit
        if pod["status"] == "RUNNING":
            self._end(pid, "TERMINATED", "main process exited (terminateOnExit)")

    def _end(self, pid: str, status: str, why: str) -> None:
        pod = self.pods[pid]
        if pod.get("_t0") and not pod.get("_t1"):
            pod["_t1"] = time.time()
        pod.update(status=status, endedReason=why, endedAt=_now())

    def view(self, pod: dict[str, Any]) -> dict[str, Any]:
        v = {k: val for k, val in pod.items() if not k.startswith("_") and k != "env"}
        if pod["status"] == "RUNNING":
            v["ssh"] = {"direct": {"host": "127.0.0.1", "port": self.port(), "username": getpass.getuser()}}
            v["runtime"] = {
                "ports": [{"private": 22, "public": self.port(), "type": "tcp", "ip": "127.0.0.1"}]
            }
        else:
            v["runtime"] = None
        t1 = pod.get("_t1") or time.time()
        v["billedSeconds"] = round(t1 - pod["_t0"], 2) if pod.get("_t0") else 0
        return v


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def app(fake: Fake) -> Starlette:
    def authed(r: Request) -> bool:
        fake.calls.append({"method": r.method, "path": r.url.path, "t": time.time()})
        return r.headers.get("authorization") == f"Bearer {KEY}"

    def no() -> JSONResponse:
        return JSONResponse({"error": "invalid api key"}, status_code=401)

    async def gpus(r: Request) -> Response:
        if not authed(r):
            return no()
        return JSONResponse(
            {"gpus": [{**g, "maxCount": {"secure": 8, "community": 4}, "availability": "High"} for g in GPUS]}
        )

    async def pods(r: Request) -> Response:
        if not authed(r):
            return no()
        if r.method == "GET":
            return JSONResponse([fake.view(p) for p in fake.pods.values() if p["status"] != "TERMINATED"])
        body = await r.json()
        fake.calls[-1]["body"] = {k: v for k, v in body.items() if k != "env"} | {
            "env_keys": sorted((body.get("env") or {}).keys())
        }
        # like RunPod: exactly one of gpu or cpu; a CPU pod's vCPUs are a power of two within its type
        if ("gpu" in body) == ("cpu" in body):
            return JSONResponse({"error": "exactly one of gpu or cpu"}, status_code=400)
        cloud = (body.get("cloud") or "SECURE").lower()
        if "cpu" in body:
            c = next((x for x in CPUS if x["id"] == body["cpu"].get("id")), None)
            n = int(body["cpu"].get("vcpuCount") or 0)
            if c is None or n < 2 or n & (n - 1) or not c["vcpu"]["min"] <= n <= c["vcpu"]["max"]:
                return JSONResponse({"error": "invalid cpu flavor or vcpuCount"}, status_code=400)
            if int(body.get("disk") or 0) > n * c["maxContainerDiskGbPerVcpu"]:
                return JSONResponse({"error": "disk over the CPU type's limit"}, status_code=400)
            cost = c["price"]["securePerVcpu"] * n
        else:
            g = next((x for x in GPUS if x["id"] == (body.get("gpu") or {}).get("id")), None)
            if g is None:
                return JSONResponse({"error": "no such gpu type"}, status_code=400)
            cost = g["price"][cloud] * int((body.get("gpu") or {}).get("count", 1))
        pid = secrets.token_hex(7)
        fake.authorise((body.get("env") or {}).get("PUBLIC_KEY", ""))
        fake.pods[pid] = {
            "id": pid, "name": body["name"], "status": "PROVISIONING", "image": body.get("image"),
            "cost": round(cost * fake.price_factor, 4),
            "cloud": cloud.upper(), "stopAt": body.get("stopAt"), "restarts": body.get("restarts"),
            "createdAt": _now(), "env": body.get("env") or {},
        }  # fmt: skip
        fake.tasks.add(asyncio.create_task(fake.start_pod(pid)))
        return JSONResponse(fake.view(fake.pods[pid]), status_code=201)

    async def pod(r: Request) -> Response:
        if not authed(r):
            return no()
        pid = r.path_params["pid"]
        p = fake.pods.get(pid)
        if p is None or (r.method == "DELETE" and p["status"] == "TERMINATED"):
            return JSONResponse({"error": "not found"}, status_code=404)
        if r.method == "DELETE":
            proc = fake.procs.get(pid)
            if proc and proc.returncode is None:
                proc.terminate()
            fake._end(pid, "TERMINATED", "terminated through the API")
            return Response(status_code=204)
        return JSONResponse(fake.view(p))

    async def cpus(r: Request) -> Response:
        if not authed(r):
            return no()
        return JSONResponse({"cpus": CPUS})

    async def price(r: Request) -> Response:
        fake.price_factor = float(r.query_params.get("factor", "1"))
        return JSONResponse({"price_factor": fake.price_factor})

    async def calls(_r: Request) -> Response:
        return JSONResponse(
            {
                "calls": fake.calls,
                "pods": [fake.view(p) | {"status": p["status"]} for p in fake.pods.values()],
            }
        )

    return Starlette(routes=[
        Route("/v2/catalog/gpus", gpus),
        Route("/v2/catalog/cpus", cpus),
        Route("/__price", price, methods=["POST"]),
        Route("/v2/pods", pods, methods=["GET", "POST"]),
        Route("/v2/pods/{pid}", pod, methods=["GET", "DELETE"]),
        Route("/__calls", calls),
    ])  # fmt: skip


def serve(port: int, sshd_dir: Path, base_template: str) -> None:
    import uvicorn

    uvicorn.run(app(Fake(sshd_dir, base_template)), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    serve(int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
