"""Runners (docs/phases/M6.md §1.1–1.3, §1.7): SSH hosts, RunPod settings and spend, the runner an exercise
uses, the RunPod cost confirmation, the orphan sweep, and the list of every run.

The RunPod API key is write-only: it goes to the OS keyring and only a masked hint comes back.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import impl, remote_runs

router = APIRouter(tags=["runners"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, impl.ImplError):
            raise HTTPException(e.status, str(e)) from None


@router.get("/runners")
async def runners(rt: RT) -> dict[str, Any]:
    with rt.db.read() as c:
        return {"runners": remote_runs.runner_list(c), "runpod": remote_runs.runpod_settings(c),
                "modal": remote_runs.modal_settings(c)}  # fmt: skip


class SshIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    host: str = Field(min_length=1, max_length=253)
    user: str | None = Field(default=None, max_length=64)
    port: int | None = Field(default=None, ge=1, le=65535)
    key_path: str | None = Field(default=None, max_length=500)
    remote_dir: str | None = Field(default=None, max_length=200)


@router.post("/runners/ssh", status_code=201)
async def add_ssh(body: SshIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            rid = remote_runs.add_ssh(c, body.model_dump())
            return remote_runs.runner_row(c, rid) | {"secret_ref": None}


class SshPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    host: str | None = Field(default=None, max_length=253)
    user: str | None = Field(default=None, max_length=64)
    port: int | None = Field(default=None, ge=1, le=65535)
    key_path: str | None = Field(default=None, max_length=500)
    remote_dir: str | None = Field(default=None, max_length=200)


@router.patch("/runners/{runner_id}")
async def update(runner_id: str, body: SshPatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            remote_runs.update_ssh(c, runner_id, body.model_dump(exclude_unset=True))
            return remote_runs.runner_row(c, runner_id) | {"secret_ref": None}


@router.delete("/runners/{runner_id}")
async def remove(runner_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            return {"result": remote_runs.remove_runner(c, runner_id)}


@router.post("/runners/{runner_id}/default")
async def make_default(runner_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            remote_runs.set_default(c, runner_id)
    return {"ok": True}


@router.post("/runners/{runner_id}/test")
async def test(runner_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        return await remote_runs.test_runner(rt.db, rt.settings.home, runner_id)


class RunpodIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=300)
    gpu_id: str | None = Field(default=None, max_length=120)
    count: int | None = Field(default=None, ge=1, le=8)
    cloud: str | None = Field(default=None, pattern="^(SECURE|COMMUNITY)$")
    kind: str | None = Field(default=None, pattern="^(gpu|cpu)$")  # the default machine: a GPU or a CPU pod
    cpu_id: str | None = Field(default=None, max_length=40)
    vcpu: int | None = Field(default=None, ge=2, le=32)
    budget: float | None = None
    monthly_cap: float | None = None


@router.put("/runners/runpod")
async def save_runpod(body: RunpodIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            remote_runs.save_runpod(c, body.model_dump())
            return remote_runs.runpod_settings(c)


class ModalIn(BaseModel):
    token_id: str | None = Field(default=None, max_length=200)
    token_secret: str | None = Field(default=None, max_length=200)
    gpu: str | None = Field(default=None, max_length=20)
    cpu: float | None = None  # default cores and memory (§9.10.2)
    memory_gib: int | None = None
    budget: float | None = None
    monthly_cap: float | None = None


@router.put("/runners/modal")
async def save_modal(body: ModalIn, rt: RT) -> dict[str, Any]:
    """The token is write-only (two keyring entries); only a masked hint of its ID comes back."""
    with _Err():
        async with rt.db.write() as c:
            remote_runs.save_modal(c, body.model_dump())
            return remote_runs.modal_settings(c)


class OwnerRef(BaseModel):
    kind: str = Field(pattern="^(level|experiment)$")
    id: str = Field(min_length=1, max_length=40)


class PaidEstimateIn(BaseModel):
    owner: OwnerRef
    provider: str = Field(pattern="^(runpod|modal)$")
    machine: dict[str, Any] | None = None  # else the experiment's saved machine, else Compute's defaults
    gpu_id: str | None = Field(default=None, max_length=120)
    count: int | None = Field(default=None, ge=1, le=8)
    cloud: str | None = Field(default=None, pattern="^(SECURE|COMMUNITY)$")
    budget: float | None = Field(default=None, gt=0, le=500)
    keep_minutes: int = Field(default=0, ge=0, le=120)
    continue_from: dict[str, Any] | None = None  # {volume_id, version?}: the volume a Continue from attaches
    # a notebook session (M9b-2c): {idle_minutes, deadline_minutes}; the worst case is rate × deadline
    session: dict[str, Any] | None = None


@router.post("/runs/estimate")
async def paid_estimate(body: PaidEstimateIn, rt: RT) -> dict[str, Any]:
    """The paid-run confirmation's numbers, for a level or an experiment, on RunPod or Modal."""
    from paperpath.runners.base import Owner

    owner = Owner(body.owner.kind, body.owner.id)
    with _Err():
        return await remote_runs.estimate_for(
            rt.db, owner, body.provider, body.model_dump(exclude_none=True, exclude={"owner", "provider"})
        )


@router.get("/runners/runpod/gpus")
async def gpus(rt: RT) -> dict[str, Any]:
    from paperpath.runners import runpod
    from paperpath.services import secrets

    try:
        async with runpod.Client(secrets.get_secret(remote_runs.SECRET_RUNPOD) or "") as cl:
            return {"gpus": await cl.gpus()}
    except runpod.RunPodError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/runners/{provider}/sweep")
async def sweep(provider: str, rt: RT) -> dict[str, Any]:
    if provider not in remote_runs.PROVIDERS:
        raise HTTPException(404, "Only paid providers are swept.")
    mgr: impl.Manager = rt.parts["impl"]
    return await mgr.remote.sweep_orphans(provider)


class RunnerChoice(BaseModel):
    runner_id: str | None = Field(default=None, max_length=40)


@router.put("/impl/levels/{level_id}/runner")
async def choose(level_id: str, body: RunnerChoice, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            remote_runs.set_workspace_runner(c, level_id, body.runner_id)
            lv = impl._ctx(c, level_id)
            return impl._runner_brief(c, lv["workspace_id"])


class QuoteIn(BaseModel):
    machine: dict[str, Any] | None = None  # partial: filled from Compute's defaults


@router.post("/runners/{provider}/quote")
async def machine_quote(provider: str, body: QuoteIn, rt: RT) -> dict[str, Any]:
    """The machine picker's numbers: a machine priced, its options, the provider's default (§9.10.2)."""
    with _Err():
        return await remote_runs.machine_quote(rt.db, provider, body.machine)


@router.get("/runners/runpod/cpus")
async def cpus(rt: RT) -> dict[str, Any]:
    from paperpath.runners import runpod
    from paperpath.services import secrets

    try:
        async with runpod.Client(secrets.get_secret(remote_runs.SECRET_RUNPOD) or "") as cl:
            return {"cpus": await cl.cpus()}
    except runpod.RunPodError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/runs")
async def all_runs(rt: RT, limit: int = 100) -> dict[str, Any]:
    """Every run on every runner, newest first, with the paper and level it belongs to."""
    limit = max(1, min(500, limit))
    with rt.db.read() as c:
        rows = c.execute(
            "SELECT r.id, l.level, l.title, p.title, n.id, n.path_id, rn.name, rn.kind, x.id, x.title FROM impl_runs r "
            "LEFT JOIN impl_levels l ON l.id = r.level_id LEFT JOIN impl_exercises e ON e.id = l.exercise_id "
            "LEFT JOIN path_nodes n ON n.id = e.path_node_id LEFT JOIN papers p ON p.id = n.paper_id "
            "LEFT JOIN runners rn ON rn.id = r.runner_id LEFT JOIN experiments x ON x.id = r.experiment_id "
            "WHERE r.kind IN ('tests','train','command') "
            "ORDER BY r.created_at DESC, r.rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for rid, level, ltitle, ptitle, node_id, path_id, rname, rkind, xid, xtitle in rows:
            run = impl.run_row(c, rid)
            res = run.get("result") or {}
            out.append({
                "id": rid, "kind": run["kind"], "status": run["status"], "level": level, "level_title": ltitle,
                "paper_title": ptitle, "node_id": node_id, "path_id": path_id, "runner": rname, "runner_kind": rkind,
                "created_at": run["created_at"], "started_at": run["started_at"], "ended_at": run["ended_at"],
                "seconds": res.get("seconds"), "passed": res.get("passed"), "total": res.get("total"),
                "cost_actual": run["cost_actual"], "cost_estimate": run["cost_estimate"], "remote": run["remote"],
                "experiment": {"id": xid, "title": xtitle} if xid else None,
            })  # fmt: skip
        out += _session_rows(c, limit)
        spent = remote_runs.spent_by_provider(c)
    out.sort(key=lambda r: r["created_at"] or "", reverse=True)
    # month_spent (RunPod) stays for the current page; `spent` is per provider (docs/phases/M9a.md §9.1)
    return {"runs": out[:limit], "month_spent": spent["runpod"], "spent": spent}


def _session_rows(c: Any, limit: int) -> list[dict[str, Any]]:
    """Notebook sessions as rows of type "notebook" (docs/phases/M9b.md §9b.3): their machine, how long and
    what they cost (so far, while one is on)."""
    from datetime import datetime

    from paperpath.services import kernels

    out = []
    for r in c.execute(
        f"SELECT {', '.join('s.' + k.strip() for k in kernels._COLS.split(','))}, x.title, rn.name, rn.kind "
        "FROM notebook_sessions s "
        "JOIN experiments x ON x.id = s.experiment_id LEFT JOIN runners rn ON rn.id = s.runner_id "
        "ORDER BY s.started_at DESC, s.rowid DESC LIMIT ?",
        (limit,),
    ).fetchall():
        s = kernels._row(r[:-3])
        live = s["status"] != "ended"
        secs = None
        if s["ended_at"] and s["started_at"]:
            secs = (
                datetime.fromisoformat(s["ended_at"]) - datetime.fromisoformat(s["started_at"])
            ).total_seconds()
        ref = kernels._ref(s)
        out.append({
            "id": s["id"], "kind": "notebook", "status": "running" if live else "ended", "end_reason": s["end_reason"],
            "notebook": s["notebook"], "experiment": {"id": s["experiment_id"], "title": r[-3]},
            "runner": r[-2], "runner_kind": r[-1] or s["kind"], "created_at": s["started_at"],
            "started_at": s["started_at"], "ended_at": s["ended_at"], "seconds": secs,
            "cost_actual": kernels.session_cost(s) if live and s["price_per_hr"] else s["cost_actual"],
            "cost_estimate": None, "remote": {"gpu": ref.get("gpu")} if ref.get("gpu") else None,
            "level": None, "level_title": None, "paper_title": None, "node_id": None, "path_id": None,
            "passed": None, "total": None,
        })  # fmt: skip
    return out
