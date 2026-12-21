"""The RunPod notebook-session latency check (docs/phases/M9b.md §9b.7, M9b-2c), run from runpod_smoke.py:

    uv run python scripts/runpod_smoke.py --session          # live: rents ONE cheap CPU pod for a few minutes
    uv run python scripts/runpod_smoke.py --session --fake   # dry run: the fake RunPod and a local sshd

It starts PaperPath itself (in-process, on a scratch data folder, so your library and your pods are never
touched; the pod is named with that folder's own install id), using the RunPod key saved in PaperPath. Then:
a session on the cheapest CPU machine (15 min idle limit, 1 h deadline: under 10 cents at most), a cell that
prints a timestamped line every 0.5 s for 20 s, and the time from each print on the pod to PaperPath applying
it to the notebook (p50 / p95 / max, corrected for the pod's clock). Stop, then a check that RunPod says the
pod is gone. The numbers are printed and saved to ~/.paperpath/spikes/ (the fake run's into its scratch folder).
The pod is terminated in every case.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import statistics
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

ROOT = Path(__file__).resolve().parents[1]
TICKS = 40
CELL = (
    "import time\n"
    f"for i in range({TICKS}):\n"
    "    print(f'tick {i} {time.time():.6f}', flush=True)\n"
    "    time.sleep(0.5)\n"
)
TICK = re.compile(r"tick (\d+) (\d+\.\d+)")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def _wait(f: Any, timeout: float, every: float = 0.5) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = f()
        if v:
            return v
        time.sleep(every)
    return None


class _MemoryKeyring:
    """The dry run's keyring: only the fake key, never your real one."""

    def __init__(self) -> None:
        import keyring.backend

        class K(keyring.backend.KeyringBackend):
            priority = 1  # type: ignore[assignment]
            store: ClassVar[dict[tuple[str, str], str]] = {}

            def get_password(self, service: str, username: str) -> str | None:
                return self.store.get((service, username))

            def set_password(self, service: str, username: str, password: str) -> None:
                self.store[(service, username)] = password

            def delete_password(self, service: str, username: str) -> None:
                self.store.pop((service, username), None)

        self.k = K()


def _fake(work: Path) -> dict[str, Any]:
    """The fake RunPod (pods = a local sshd running the real dead-man) and its environment."""
    import socket

    import keyring
    import uvicorn

    sys.path.insert(0, str(ROOT))
    from tests.backend.fixtures import sshd

    from paperpath.runners import fake_runpod as fr

    if not sshd.available():
        sys.exit("The dry run needs /usr/sbin/sshd and rsync.")
    keyring.set_keyring(_MemoryKeyring().k)
    d = work / "sshd"
    sshd.start(d)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    fake = fr.Fake(d, str(work / "pods" / "{pod}"), boot_s=0.5)
    server = uvicorn.Server(uvicorn.Config(fr.app(fake), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    _wait(lambda: server.started, 10, 0.05)
    os.environ.update(PAPERPATH_DEV="1", PAPERPATH_RUNPOD_API=f"http://127.0.0.1:{port}/v2",
                      PAPERPATH_RUNPOD_REMOTE_DIR=str(work / "pods" / "{pod}"),
                      PAPERPATH_SSH_CONFIG=str(d / "ssh_config"))  # fmt: skip
    return {"server": server, "fake": fake, "sshd": d}


def _clock_offset(home: Path, ref: dict[str, Any]) -> float:
    """The pod's clock minus this Mac's (median of a few ssh round trips, taking the middle of each)."""
    from paperpath.runners import remote
    from paperpath.services import remote_runs

    t = remote_runs._target(home, ref)
    out = []
    for _ in range(5):
        t0 = time.time()
        o = asyncio.run(remote.sh(t, "python3 -c 'import time; print(repr(time.time()))'", timeout_s=30))
        t1 = time.time()
        with contextlib.suppress(ValueError):
            out.append(float(o.stdout.strip().splitlines()[-1]) - (t0 + t1) / 2)
    return statistics.median(out) if out else 0.0


def main(fake: bool) -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    work = Path(tempfile.mkdtemp(prefix="pp-runpod-session-"))
    print(f"RunPod notebook-session latency check{' (dry run: fake RunPod)' if fake else ''}\nscratch folder: {work}\n",
          flush=True)  # fmt: skip
    fk = _fake(work) if fake else None

    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app
    from paperpath.config import Settings
    from paperpath.runners import runpod
    from paperpath.services import notebooks as nbs
    from paperpath.services import remote_runs, secrets

    if not fake and not secrets.get_secret(remote_runs.SECRET_RUNPOD):
        sys.exit("No RunPod key: save one in PaperPath (Preferences → Compute) first.")
    home = work / "home"
    settings = Settings(home=home, port=7878)

    applied: dict[
        int, float
    ] = {}  # tick → seconds from its print (pod clock, corrected) to PaperPath applying it
    offset = {"s": 0.0}
    orig = nbs.set_outputs

    def recording(*a: Any, **kw: Any) -> Any:
        out = orig(*a, **kw)
        now = time.time()
        for o in a[4] if len(a) > 4 else kw.get("outputs", []):
            txt = o.get("text") if isinstance(o, dict) else None
            txt = "".join(txt) if isinstance(txt, list) else (txt or "")
            for m in TICK.finditer(txt):
                i = int(m.group(1))
                if i not in applied:
                    applied[i] = now - (float(m.group(2)) - offset["s"])
        return out

    nbs.set_outputs = recording
    sid = pod_id = None
    report: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "fake": fake}
    try:
        with TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                        headers={"x-paperpath-token": "tok"}) as c:  # fmt: skip
            body: dict[str, Any] = {"budget": 1, "monthly_cap": 5}
            if fake:
                body["api_key"] = "rp_fake_test_key"
            assert c.put("/api/runners/runpod", json=body).status_code == 200
            e = c.post(
                "/api/experiments", json={"title": "Session latency", "hypothesis": "", "paper_ids": []}
            ).json()["id"]
            c.put(f"/api/experiments/{e}/file", json={"path": "requirements.txt", "text": ""})
            rel = c.post(f"/api/experiments/{e}/notebooks", json={"name": "latency"}).json()["path"]
            first = c.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()["cells"][0]["id"]
            c.patch(f"/api/experiments/{e}/notebook", params={"path": rel},
                    json={"ops": [{"op": "set_source", "id": first, "source": CELL}]})  # fmt: skip

            # the cheapest CPU machine, as the drawer prices it
            cpus = c.get("/api/runners/runpod/cpus").json()["cpus"]
            cpu = min((x for x in cpus if x["price_per_vcpu"]), key=lambda x: x["price_per_vcpu"])
            machine = {"kind": "cpu", "cpu_id": cpu["id"], "vcpu": max(2, int(cpu.get("vcpu_min") or 2))}
            sess = {"idle_minutes": 15, "deadline_minutes": 60}
            est = c.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": e}, "provider": "runpod",
                                                     "machine": machine, "session": sess}).json()  # fmt: skip
            if not check("the session estimate is ok", bool(est.get("ok")), f"{est.get('machine_name')}, "
                         f"${est.get('price_per_hr')}/hr, at most ${est.get('total')}" if est.get("ok") else str(est)):  # fmt: skip
                return 1
            r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={
                "runner_id": "runpod", "confirm": {"machine": est["machine"], "budget": est["budget"],
                                                   "total": est["total"], "session": sess}})  # fmt: skip
            if not check("the kernel starts", r.status_code == 200, r.text[:300]):
                return 1
            sid = r.json()["id"]

            def kernel() -> dict[str, Any] | None:
                return c.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()["kernel"]

            def db_ref() -> dict[str, Any]:
                import sqlite3

                with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
                    v = db.execute("SELECT ref_json FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
                return json.loads(v[0] or "{}") if v else {}

            last = [""]

            def ready() -> bool:
                k = kernel() or {}
                if k.get("step") and k["step"] != last[0]:
                    last[0] = k["step"]
                    print(f"      … {k['step']}", flush=True)
                return k.get("status") in ("idle", "failed", "lost")

            t0 = time.monotonic()
            _wait(ready, 20 * 60, 1.0)
            k = kernel() or {}
            pod_id = db_ref().get("pod_id")
            if not check("the kernel is ready on the pod", k.get("status") == "idle",
                         f"{time.monotonic() - t0:.0f} s to start, pod {pod_id}" if k.get("status") == "idle" else str(k)):  # fmt: skip
                return 1
            report["start_s"] = round(time.monotonic() - t0, 1)
            offset["s"] = _clock_offset(home, db_ref())
            report["pod_clock_offset_s"] = round(offset["s"], 4)
            print(f"      pod clock offset {offset['s']:+.3f} s", flush=True)

            assert (
                c.post(
                    f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [first]}
                ).status_code
                == 200
            )
            _wait(lambda: len(applied) >= TICKS, 90, 0.25)
            lat = sorted(applied.values())
            q = statistics.quantiles(lat, n=20) if len(lat) >= 2 else lat
            stats = {"n": len(lat), "of": TICKS, "p50": round(statistics.median(lat), 3) if lat else None,
                     "p95": round(q[18], 3) if len(lat) >= 2 else None, "max": round(max(lat), 3) if lat else None}  # fmt: skip
            report["output_latency_s"] = stats
            check("every printed line reached the notebook", len(lat) == TICKS, f"{len(lat)} of {TICKS}")
            print(f"      output latency (print on the pod → applied in PaperPath): p50 {stats['p50']} s · "
                  f"p95 {stats['p95']} s · max {stats['max']} s", flush=True)  # fmt: skip

            assert (
                c.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
            )
            done = _wait(lambda: db_ref().get("terminated"), 180, 1.0)
            check("Stop pulls outputs/ and releases the pod", bool(done), str(db_ref().get("pulled")))
            import sqlite3

            with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
                cost = db.execute(
                    "SELECT cost_actual FROM notebook_sessions WHERE id = ?", (sid,)
                ).fetchone()[0]
            report["cost_usd"] = cost
            print(f"      cost of the session: ${cost or 0:.4f}", flush=True)
    finally:
        nbs.set_outputs = orig
        if pod_id:  # in every case: the pod goes

            async def gone() -> Any:
                async with runpod.Client(secrets.get_secret(remote_runs.SECRET_RUNPOD) or "") as cl:
                    p = await cl.get(pod_id)
                    if p is not None and p.get("status") not in ("TERMINATED", "EXITED"):
                        with contextlib.suppress(runpod.RunPodError):
                            await cl.terminate(pod_id)
                        p = await cl.get(pod_id)
                    return p

            p = asyncio.run(gone())
            check("nothing is left running", p is None or p.get("status") in ("TERMINATED", "EXITED"),
                  str((p or {}).get("status", "gone")))  # fmt: skip
        if fk:
            fk["server"].should_exit = True
            for pr in list(fk["fake"].procs.values()):
                if pr.returncode is None:
                    pr.terminate()
            from tests.backend.fixtures import sshd

            sshd.stop(fk["sshd"])
        report["checks"] = [{"name": n, "ok": ok, "detail": d} for n, ok, d in results]
        where = work if fake else Path.home() / ".paperpath" / "spikes"
        where.mkdir(parents=True, exist_ok=True)
        out = where / f"runpod-session-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        out.write_text(json.dumps(report, indent=2))
        failed = [n for n, ok, _ in results if not ok]
        print(
            f"\n{len(results) - len(failed)}/{len(results)} passed."
            + (f" Failed: {', '.join(failed)}" if failed else "")
        )
        print(f"Saved: {out}")
    return 1 if [n for n, ok, _ in results if not ok] else 0
