"""A paid run's machine (docs/phases/M9a.md §9.10): what an experiment (or one exercise run) uses on Modal or
RunPod. One shape per provider, validated and priced here, and nowhere else:

- Modal  `{"gpu": "" | "T4" | …, "cpu": cores, "memory_gib": GiB}`: the sandbox *reserves* a little (CPU only:
  ⅛ core, 1 GiB; with a GPU: at least 1 core and half the memory, so the GPU isn't starved, Fable 7) and is
  *capped* at the choice. Modal bills max(reservation, use); estimates bill the caps for the whole run.
- RunPod `{"kind": "gpu", "gpu_id", "count", "cloud"}` or `{"kind": "cpu", "cpu_id", "vcpu"}`, priced from the
  live catalogue (`/v2/catalog/gpus`, `/v2/catalog/cpus`). CPU pods are Secure cloud only.

An experiment keeps one machine per provider (`{"modal": {...}, "runpod": {...}}`, Fable 5); a run keeps the
resolved machine it started with in its remote ref (Fable 4).
"""

from __future__ import annotations

from typing import Any

from paperpath.runners import modal_client

MODAL_CORES = (0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
MODAL_MEMORY_GIB = (1, 2, 4, 8, 16, 32, 64)
MODAL_DEFAULT = {"gpu": "A10", "cpu": 2.0, "memory_gib": 8}
RUNPOD_VCPUS = (2, 4, 8, 16, 32)
RUNPOD_GPU_DEFAULT = {"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE"}
PROVIDERS = ("modal", "runpod")


class MachineError(ValueError):
    """A machine that can't run: the message is a sentence for the learner."""


# ---- Modal ---------------------------------------------------------------------------------------------
def modal_machine(raw: dict[str, Any] | None, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    """A complete, valid Modal machine: `raw` over `defaults` over MODAL_DEFAULT."""
    m = {**MODAL_DEFAULT, **(defaults or {}), **(raw or {})}
    gpu = str(m.get("gpu") or "")
    if gpu not in modal_client.MODAL_RATES["gpu_s"]:
        raise MachineError(f"Modal doesn't offer the GPU {gpu!r} here.")
    try:
        cpu, mem = float(m["cpu"]), int(m["memory_gib"])
    except (TypeError, ValueError, KeyError):
        raise MachineError("Choose the CPU cores and memory from the lists.") from None
    if cpu not in MODAL_CORES:
        raise MachineError(f"CPU cores are one of {', '.join(f'{c:g}' for c in MODAL_CORES)}.")
    if mem not in MODAL_MEMORY_GIB:
        raise MachineError(f"Memory is one of {', '.join(str(x) for x in MODAL_MEMORY_GIB)} GiB.")
    return {"gpu": gpu, "cpu": cpu, "memory_gib": mem}


def modal_request(m: dict[str, Any]) -> tuple[float, int]:
    """(cores, MiB) the sandbox reserves; its limits are the machine's. Never above the limits."""
    if not m["gpu"]:
        return 0.125, 1024
    return min(1.0, float(m["cpu"])), int(m["memory_gib"]) * 1024 // 2


def modal_rates(m: dict[str, Any]) -> dict[str, float]:
    """Per second: the GPU, CPU and memory at their caps, and the whole machine at its caps (what an estimate
    bills), plus what the reservation alone costs (the least a running sandbox costs)."""
    r = modal_client.MODAL_RATES
    gpu = float(r["gpu_s"][m["gpu"]])
    rest = float(m["cpu"]) * r["cpu_core_s"] + int(m["memory_gib"]) * r["mem_gib_s"]
    rc, rm = modal_request(m)
    least = gpu + rc * r["cpu_core_s"] + (rm / 1024) * r["mem_gib_s"]
    return {"gpu_s": gpu, "rest_s": rest, "per_s": gpu + rest, "least_s": least}


def modal_name(m: dict[str, Any]) -> str:
    gpu = modal_client.GPU_NAMES[m["gpu"]]
    return f"{gpu} · {m['cpu']:g} {'core' if m['cpu'] == 1 else 'cores'} · {m['memory_gib']} GiB"


# ---- RunPod --------------------------------------------------------------------------------------------
def runpod_machine(raw: dict[str, Any] | None, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    """A complete RunPod machine in shape (prices and ids are checked against the live catalogue later)."""
    m = {**RUNPOD_GPU_DEFAULT, **(defaults or {})}
    if raw:
        m = {**m, **raw} if raw.get("kind", m["kind"]) == m["kind"] else dict(raw)
    kind = m.get("kind") or "gpu"
    if kind == "gpu":
        cloud = str(m.get("cloud") or "SECURE").upper()
        if cloud not in ("SECURE", "COMMUNITY"):
            raise MachineError("Cloud is Secure or Community.")
        try:
            count = int(m.get("count") or 1)
        except (TypeError, ValueError):
            raise MachineError("Choose how many GPUs from the list.") from None
        if count not in (1, 2, 4, 8):
            raise MachineError("A pod has 1, 2, 4 or 8 GPUs.")
        gpu_id = str(m.get("gpu_id") or "").strip()
        if not gpu_id:
            raise MachineError("Choose a GPU.")
        return {"kind": "gpu", "gpu_id": gpu_id, "count": count, "cloud": cloud}
    if kind == "cpu":
        cpu_id = str(m.get("cpu_id") or "").strip()
        try:
            vcpu = int(m.get("vcpu") or 0)
        except (TypeError, ValueError):
            vcpu = 0
        if not cpu_id:
            raise MachineError("Choose a CPU type.")
        if vcpu not in RUNPOD_VCPUS:
            raise MachineError(f"A CPU pod has {', '.join(str(v) for v in RUNPOD_VCPUS)} vCPUs.")
        return {"kind": "cpu", "cpu_id": cpu_id, "vcpu": vcpu}
    raise MachineError("A RunPod machine is a GPU pod or a CPU pod.")


def runpod_price(
    m: dict[str, Any], gpus: list[dict[str, Any]], cpus: list[dict[str, Any]]
) -> tuple[float, str, dict[str, Any]]:
    """(price per hour for the whole pod, a short name, the catalogue entry) from the live catalogue."""
    if m["kind"] == "gpu":
        g = next((x for x in gpus if x["id"] == m["gpu_id"]), None)
        if g is None:
            raise MachineError(f"RunPod doesn't offer {m['gpu_id']} right now.")
        per = g["secure"] if m["cloud"] == "SECURE" else g["community"]
        if not per:
            raise MachineError(
                f"{g['name']} isn't offered on {m['cloud'].lower()} cloud right now: pick the other cloud or another GPU."
            )
        mx = g.get("max_secure" if m["cloud"] == "SECURE" else "max_community")
        if mx and m["count"] > int(mx):
            raise MachineError(f"RunPod offers at most {mx} × {g['name']} in one pod.")
        name = f"{m['count']} × {g['name']}" if m["count"] > 1 else str(g["name"])
        return round(float(per) * m["count"], 4), name, g
    c = next((x for x in cpus if x["id"] == m["cpu_id"]), None)
    if c is None:
        raise MachineError(f"RunPod doesn't offer the CPU type {m['cpu_id']} right now.")
    lo, hi = int(c.get("vcpu_min") or 2), int(c.get("vcpu_max") or 32)
    if not lo <= m["vcpu"] <= hi:
        raise MachineError(f"{c['name']} has {lo} to {hi} vCPUs.")
    if not c.get("price_per_vcpu"):
        raise MachineError(f"{c['name']} has no price right now.")
    gb = round(float(c.get("ram_gb_per_vcpu") or 0) * m["vcpu"])
    return round(float(c["price_per_vcpu"]) * m["vcpu"], 4), f"CPU pod · {m['vcpu']} vCPU · {gb} GB", c


def runpod_cpu_disk_gb(m: dict[str, Any], cpu: dict[str, Any], want: int = 20) -> int:
    """A CPU pod's container disk: what the run wants, within vCPUs × the type's per-vCPU cap."""
    cap = int(cpu.get("max_disk_gb_per_vcpu") or 10) * int(m["vcpu"])
    return max(5, min(want, cap))


# ---- either ------------------------------------------------------------------------------------------
def validate(
    provider: str, raw: dict[str, Any] | None, defaults: dict[str, Any] | None = None
) -> dict[str, Any]:
    if provider == "modal":
        return modal_machine(raw, defaults)
    if provider == "runpod":
        return runpod_machine(raw, defaults)
    raise MachineError("Only Modal and RunPod runs have a machine to choose.")


def saved_for(machine_json: dict[str, Any] | None, provider: str) -> dict[str, Any] | None:
    """The machine an experiment saved for this provider, if any (never another provider's, Fable 5)."""
    v = (machine_json or {}).get(provider)
    return dict(v) if isinstance(v, dict) else None
