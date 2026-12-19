"""M9a-4 machines (docs/phases/M9a.md §9.10): validation, pricing, Modal's reservation rule, RunPod pod bodies.
Rules, not pinned numbers."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from paperpath.runners import machines, modal_client, runpod

# the gpu= strings Modal's GPU guide documents (modal.com/docs/guide/gpu, read 2026-12-18)
MODAL_DOCUMENTED = {"T4", "L4", "A10", "L40S", "A100", "A100-40GB", "A100-80GB", "RTX-PRO-6000", "H100", "H100!",
                    "H200", "B200", "B200+", "B300"}  # fmt: skip


def test_every_modal_gpu_is_documented_parses_in_the_sdk_and_has_a_name():
    from modal._utils.function_utils import parse_gpu_config

    for g in modal_client.MODAL_RATES["gpu_s"]:
        assert g in modal_client.GPU_NAMES and g in modal_client.GPU_MEMORY_GB
        if g:
            assert g in MODAL_DOCUMENTED, g
            assert parse_gpu_config(g).gpu_type == g.upper() and parse_gpu_config(g).count == 1
    assert {"RTX-PRO-6000", "H200", "B200", "B300"} <= set(modal_client.MODAL_RATES["gpu_s"])
    rates = [
        modal_client.MODAL_RATES["gpu_s"][g]
        for g in ("T4", "L4", "A10", "L40S", "H100", "H200", "B200", "B300")
    ]
    assert rates == sorted(rates)  # bigger GPUs cost more


def test_modal_machine_validation_and_defaults():
    assert machines.modal_machine(None) == machines.MODAL_DEFAULT
    assert machines.modal_machine({"gpu": ""}, {"cpu": 4, "memory_gib": 16}) == {
        "gpu": "",
        "cpu": 4.0,
        "memory_gib": 16,
    }
    for bad in ({"gpu": "A10G-fake"}, {"cpu": 3}, {"memory_gib": 3}, {"cpu": "x"}, {"cpu": 0.125}):
        with pytest.raises(machines.MachineError):
            machines.modal_machine(bad)


@pytest.mark.parametrize("gpu", list(modal_client.MODAL_RATES["gpu_s"]))
@pytest.mark.parametrize("cpu", machines.MODAL_CORES)
@pytest.mark.parametrize("mem", machines.MODAL_MEMORY_GIB)
def test_modal_reserves_within_its_limit_and_above_modal_minimums(gpu, cpu, mem):
    m = machines.modal_machine({"gpu": gpu, "cpu": cpu, "memory_gib": mem})
    rc, rm = machines.modal_request(m)
    assert 0.125 <= rc <= m["cpu"] and 128 <= rm <= m["memory_gib"] * 1024
    if gpu:  # the GPU isn't starved: at least a core (or all of them) and half the memory (Fable 7)
        assert rc == min(1.0, cpu) and rm == mem * 1024 // 2
    else:
        assert rc == 0.125 and rm == min(1024, mem * 1024)
    rt = machines.modal_rates(m)
    assert rt["per_s"] == pytest.approx(rt["gpu_s"] + rt["rest_s"]) and rt["least_s"] <= rt["per_s"]


GPUS = [{"id": "NVIDIA RTX A4000", "name": "RTX A4000", "secure": 0.17, "community": None, "max_secure": 4},
        {"id": "NVIDIA RTX 3070", "name": "RTX 3070", "secure": None, "community": 0.13}]  # fmt: skip
CPUS = [{"id": "cpu3c", "name": "Compute-Optimized", "vcpu_min": 2, "vcpu_max": 32, "ram_gb_per_vcpu": 2,
         "max_disk_gb_per_vcpu": 10, "price_per_vcpu": 0.03}]  # fmt: skip


def test_runpod_machines_and_prices():
    g = machines.runpod_machine({"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 2})
    price, name, _ = machines.runpod_price(g, GPUS, CPUS)
    assert price == pytest.approx(0.34) and "2" in name
    c = machines.runpod_machine({"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 4})
    assert c == {"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 4}  # no cloud: CPU pods are Secure only
    price, name, entry = machines.runpod_price(c, GPUS, CPUS)
    assert price == pytest.approx(0.12) and "8 GB" in name
    assert 5 <= machines.runpod_cpu_disk_gb(c, entry, want=500) <= 4 * 10
    for bad in ({"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 3}, {"kind": "cpu", "cpu_id": "cpu3c", "vcpu": 64},
                {"kind": "gpu", "gpu_id": "x", "count": 3}, {"kind": "gpu", "gpu_id": "x", "cloud": "MOON"},
                {"kind": "tpu"}):  # fmt: skip
        with pytest.raises(machines.MachineError):
            machines.runpod_machine(bad)
    # not offered: a cloud with no price, too many GPUs, an unknown type
    for m in ({"kind": "gpu", "gpu_id": "NVIDIA RTX 3070", "count": 1, "cloud": "SECURE"},
              {"kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 8, "cloud": "SECURE"},
              {"kind": "cpu", "cpu_id": "cpu9z", "vcpu": 2}):  # fmt: skip
        with pytest.raises(machines.MachineError):
            machines.runpod_price(machines.runpod_machine(m), GPUS, CPUS)


def test_runpod_cpu_pod_body_has_cpu_not_gpu_and_the_cpu_image():
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(201, json={"id": "p1", "cost": 0.06})

    async def go() -> None:
        async with runpod.Client("k" * 10) as cl:
            cl.http = httpx.AsyncClient(base_url=cl.base, transport=httpx.MockTransport(handler))
            from datetime import UTC, datetime

            now = datetime.now(UTC)
            await cl.create(name="n", cpu_id="cpu3c", vcpu=2, stop_at=now, env={}, args="", disk_gb=20)
            await cl.create(
                name="n", gpu_id="NVIDIA RTX A4000", count=1, cloud="COMMUNITY", stop_at=now, env={}, args=""
            )
            with pytest.raises(ValueError):
                await cl.create(name="n", stop_at=now, env={}, args="")

    asyncio.run(go())
    cpu, gpu = seen
    assert cpu["cpu"] == {"id": "cpu3c", "vcpuCount": 2} and "gpu" not in cpu
    assert cpu["image"] == runpod.CPU_IMAGE and cpu["cloud"] == "SECURE" and cpu["disk"] == 20
    assert gpu["gpu"]["id"] == "NVIDIA RTX A4000" and "cpu" not in gpu and gpu["image"] == runpod.IMAGE
