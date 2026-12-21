"""Live RunPod smoke test for CPU pods (docs/phases/M9a.md §9.10.6, Fable 6 and 8). Run it yourself:

    uv run python scripts/runpod_smoke.py

It uses the API key saved in PaperPath (Preferences → Compute). It rents ONE CPU pod (the cheapest CPU type,
2 vCPUs: about $0.06/hr) for two to three minutes, so it costs well under a cent, and terminates it in every
case. The pod is named with a throwaway install id, so PaperPath's sweep never mistakes it for one of yours.
It prints PASS/FAIL per rule; exit code 0 only if every check passed.

With `--session` it runs the notebook-session latency check instead (scripts/runpod_session_check.py; add
`--fake` for a dry run against the fake RunPod).

What it checks, through the same client, key and pod command PaperPath uses:
  1. the key works; the CPU catalogue lists types with a price per vCPU
  2. a CPU pod is created from a `cpu` body (no `gpu`), the CPU image, and a disk within the type's cap
  3. the pod's own `cost` matches the estimate (price per vCPU × vCPUs): the unit PaperPath assumes
  4. SSH works with PaperPath's key, and the image has python3 (what the run wrapper needs)
  5. the dead-man switch ends a CPU pod by itself at its deadline (terminateOnExit)
  6. nothing is left running
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from paperpath.config import get_settings  # noqa: E402
from paperpath.runners import machines, remote, runpod  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def key() -> str:
    from paperpath.services import remote_runs
    from paperpath.services import secrets as pp_secrets

    k = pp_secrets.get_secret(remote_runs.SECRET_RUNPOD)
    if not k:
        sys.exit("No RunPod key: save one in PaperPath (Preferences → Compute) first.")
    return k


async def main() -> int:
    home = get_settings().home
    install = secrets.token_hex(6)  # throwaway: never your PaperPath's install id
    name = runpod.pod_name("run-" + secrets.token_hex(6), install)
    print(f"RunPod CPU-pod smoke test · pod {name}\n", flush=True)
    pod_id: str | None = None
    async with runpod.Client(key()) as cl:
        try:
            # 1
            cpus = await cl.cpus()
            priced = [c for c in cpus if c["price_per_vcpu"]]
            check(
                "the CPU catalogue lists priced types",
                bool(priced),
                ", ".join(f"{c['id']} ${c['price_per_vcpu']}/vCPU" for c in priced[:4]),
            )
            if not priced:
                return 1
            cpu = priced[0]
            m = machines.runpod_machine(
                {"kind": "cpu", "cpu_id": cpu["id"], "vcpu": max(2, int(cpu["vcpu_min"] or 2))}
            )
            price, label, entry = machines.runpod_price(m, [], cpus)
            disk = machines.runpod_cpu_disk_gb(m, entry)

            # 2 create, with a deadline 150 s away: the dead-man switch must end it by itself
            deadline = datetime.now(UTC) + timedelta(seconds=150)
            env = {"PUBLIC_KEY": runpod.public_key(home), "PP_DEADMAN": runpod.DEADMAN, "PP_DEADLINE": str(deadline.timestamp()),
                   "PP_IDLE_S": "600", "PP_GRACE_S": "60"}  # fmt: skip
            pod = await cl.create(name=name, cpu_id=m["cpu_id"], vcpu=m["vcpu"], stop_at=deadline + timedelta(minutes=5), env=env,
                                  args=runpod.pod_args(), disk_gb=disk)  # fmt: skip
            pod_id = str(pod["id"])
            check(f"a CPU pod is created ({label}, {disk} GB disk, {runpod.CPU_IMAGE})", True, pod_id)

            # 3 the price unit
            cost = float(pod.get("cost") or 0)
            check("the pod's cost matches the estimate (price per vCPU per hour × vCPUs)",
                  abs(cost - price) <= max(0.005, price * (runpod.PRICE_SLACK - 1)), f"pod ${cost}/hr, estimate ${price}/hr")  # fmt: skip

            # 4 SSH and python3
            ssh = None
            for _ in range(120):
                p = await cl.get(pod_id) or {}
                ssh = runpod.ssh_of(p) if p.get("status") == "RUNNING" else None
                if ssh or p.get("status") in ("EXITED", "TERMINATED"):
                    break
                await asyncio.sleep(2.5)
            check("the pod comes up with direct SSH", bool(ssh), str(ssh))
            if ssh:
                host, port, user = ssh
                t = remote.Target(host=host, user=user, port=port, key_path=str(runpod.app_key(home)), remote_dir=runpod.remote_dir(pod_id),
                                  host_keys="accept-new", known_hosts=str(runpod.known_hosts(home, pod_id)))  # fmt: skip
                out = None
                for _ in range(20):
                    try:
                        out = await remote.sh(
                            t, "python3 -c 'import sys; print(sys.version.split()[0])'", timeout_s=30
                        )
                        break
                    except remote.RemoteError:
                        await asyncio.sleep(3)
                check(
                    "SSH works with PaperPath's key and the image has python3",
                    bool(out and out.returncode == 0),
                    (out.stdout.strip() if out else "no connection"),
                )

            # 5 the dead-man switch ends it by itself
            t0 = time.time()
            st = None
            while time.time() - t0 < 300:
                st = (await cl.get(pod_id) or {}).get("status")
                if st in ("EXITED", "TERMINATED", None):
                    break
                await asyncio.sleep(5)
            left = (deadline - datetime.now(UTC)).total_seconds()
            check(
                "the dead-man switch ends the CPU pod by itself at its deadline",
                st in ("EXITED", "TERMINATED", None),
                f"status {st}, {left:.0f} s from the deadline",
            )
        finally:
            if pod_id:
                with contextlib.suppress(runpod.RunPodError):  # already gone
                    await cl.terminate(pod_id)
                p = await cl.get(pod_id)
                check(
                    "nothing is left running",
                    p is None or p.get("status") in ("TERMINATED", "EXITED"),
                    str((p or {}).get("status", "gone")),
                )
    failed = [n for n, ok, _ in results if not ok]
    print(
        f"\n{len(results) - len(failed)}/{len(results)} passed."
        + (f" Failed: {', '.join(failed)}" if failed else "")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    if (
        "--session" in sys.argv
    ):  # the notebook-session latency check (M9b-2c): scripts/runpod_session_check.py
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from runpod_session_check import main as session_main

        sys.exit(session_main(fake="--fake" in sys.argv))
    sys.exit(asyncio.run(main()))
