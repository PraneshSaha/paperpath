"""Implementation exercises, envs, datasets, TensorBoard and the Compute page (docs/phases/M5.md W7).

The hidden tests are shown (read-only) once a level is ready; the solution only after Show solution.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.runners import datasets as ds
from paperpath.runners import envs, workspace
from paperpath.services import impl as svc

router = APIRouter(tags=["impl"])


def _home(rt: Any) -> Path:
    return Path(rt.settings.home)


def _mgr(rt: Any) -> svc.Manager:
    m: svc.Manager = rt.parts["impl"]
    return m


def _run_agent(rt: Any) -> Any:
    async def run(agent_id: str, deps: Any) -> Any:
        return (await rt.factory.run(agent_id, deps)).output

    return run


class _Err:
    """`with _Err():` maps service errors to HTTP errors with their sentence."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.ImplError):
            raise HTTPException(e.status, str(e)) from None
        if isinstance(e, workspace.PathRefused):
            raise HTTPException(400, str(e)) from None


# ---- exercise and levels -----------------------------------------------------------------------------
@router.get("/impl/node/{node_id}")
async def node(node_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return svc.node_view(c, _home(rt), node_id)


@router.post("/impl/node/{node_id}/levels/{level}")
async def open_level(node_id: str, level: int, rt: RT) -> dict[str, Any]:
    """Open a level: authored (a background job) the first time."""
    if level not in (1, 2, 3):
        raise HTTPException(404, "Levels are 1, 2 and 3.")
    with _Err():
        async with rt.db.write() as c:
            lid, jid = svc.open_level(c, _home(rt), node_id, level)
            paper_id = svc.node_info(c, node_id)["paper_id"]
    rt.bus.publish("steps.changed", paper_id=paper_id)  # the Reproduce goal is active now (M16)
    if jid:
        rt.bus.publish("job.status", job_id=jid, status="queued", kind="impl_author")
        rt.bus.publish("impl.changed", level_id=lid, status="authoring")
        rt.worker.notify()
    return {"level_id": lid, "job_id": jid}


@router.get("/impl/levels/{level_id}")
async def level(level_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return svc.level_view(c, _home(rt), level_id, _mgr(rt))


@router.post("/impl/levels/{level_id}/retry")
async def retry(level_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            jid = svc.retry_level(c, level_id)
    rt.bus.publish("impl.changed", level_id=level_id, status="authoring")
    rt.worker.notify()
    return {"job_id": jid}


class FileIn(BaseModel):
    path: str = Field(max_length=200)
    content: str = Field(max_length=workspace.MAX_BYTES)


@router.put("/impl/levels/{level_id}/files")
async def save_file(level_id: str, body: FileIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.save_file(c, level_id, body.path, body.content)
    return {"saved": body.path, "at": time.time()}


class PathIn(BaseModel):
    path: str = Field(max_length=200)


@router.post("/impl/levels/{level_id}/files/reset")
async def reset_file(level_id: str, body: PathIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            content = svc.reset_file(c, level_id, body.path)
    return {"path": body.path, "content": content}


class PaidConfirm(BaseModel):
    """What a paid run's confirmation showed (RunPod or Modal): the run starts only if it still holds."""

    machine: dict[str, Any] | None = None  # the machine it showed (§9.10): what runs, saved on Start
    gpu_id: str | None = Field(default=None, max_length=120)  # before machines: "" = Modal's CPU only
    count: int = Field(default=1, ge=1, le=8)
    cloud: str | None = Field(default=None, pattern="^(SECURE|COMMUNITY)$")  # RunPod only
    budget: float = Field(gt=0, le=500)
    total: float = Field(ge=0)
    keep_minutes: int = Field(default=0, ge=0, le=120)  # RunPod: keep the pod up after the run (billed)


class RunIn(BaseModel):
    kind: str = Field(default="tests", pattern="^(tests|train)$")
    confirm: PaidConfirm | None = None


@router.post("/impl/levels/{level_id}/run")
async def run(level_id: str, body: RunIn, rt: RT) -> dict[str, Any]:
    with _Err():
        rid = await _mgr(rt).start_run(
            level_id, body.kind, body.confirm.model_dump(exclude_none=True) if body.confirm else None
        )
    return {"run_id": rid}


@router.get("/impl/runs/{run_id}")
async def get_run(run_id: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        r = svc.run_row(c, run_id)
    r["log"] = svc.run_log(_home(rt), r)
    return r


@router.post("/impl/runs/{run_id}/stop")
async def stop_run(run_id: str, rt: RT) -> dict[str, Any]:
    return {"stopped": _mgr(rt).stop(run_id)}


class TimeoutIn(BaseModel):
    seconds: int = Field(ge=60, le=svc.MAX_TIMEOUT)


@router.put("/impl/levels/{level_id}/timeout")
async def set_timeout(level_id: str, body: TimeoutIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            return {"timeout_s": svc.set_timeout(c, level_id, body.seconds)}


async def _agent_call(fn: Any) -> dict[str, Any]:
    from paperpath.services.agent_runs import error_message

    try:
        out: dict[str, Any] = await fn
        return out
    except svc.ImplError as e:
        raise HTTPException(e.status, str(e)) from None
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, error_message(e)) from None


@router.post("/impl/levels/{level_id}/hint")
async def hint(level_id: str, rt: RT) -> dict[str, Any]:
    return await _agent_call(svc.hint(rt.db, level_id, _run_agent(rt)))


class ExplainIn(BaseModel):
    test: str = Field(max_length=400)


@router.post("/impl/levels/{level_id}/explain")
async def explain(level_id: str, body: ExplainIn, rt: RT) -> dict[str, Any]:
    return await _agent_call(svc.explain(rt.db, level_id, body.test, _run_agent(rt)))


@router.post("/impl/levels/{level_id}/solution")
async def solution(level_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            files = svc.mark_solution_seen(c, level_id)
    rt.bus.publish("impl.changed", level_id=level_id, status="solution")
    return {"files": [{"path": k, "content": v} for k, v in files.items()]}


# ---- envs -----------------------------------------------------------------------------------------
_ESTIMATES: dict[str, int | None] = {}


async def _pypi_json(url: str) -> Any:
    async with httpx.AsyncClient(timeout=5.0, headers={"User-Agent": "PaperPath (local app)"}) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


@router.get("/impl/envs/{h}")
async def env(h: str, rt: RT, estimate: bool = False) -> dict[str, Any]:
    with rt.db.read() as c:
        st = svc.env_state(c, _home(rt), h)
    if st is None:
        raise HTTPException(404, "No such environment.")
    if estimate and not rt.settings.dev:
        if h not in _ESTIMATES:
            _ESTIMATES[h] = await envs.estimate_download([p["req"] for p in st["packages"]], _pypi_json)
        st["download_bytes"] = _ESTIMATES[h]
    elif estimate:
        st["download_bytes"] = None  # dev and tests never call PyPI
    st["uv"] = envs.uv_binary() is not None
    return st


@router.post("/impl/envs/{h}/install")
async def install(h: str, rt: RT) -> dict[str, Any]:
    """The explicit confirmation from the package dialog."""
    with rt.db.read() as c:
        st = svc.env_state(c, _home(rt), h)
    if st is None:
        raise HTTPException(404, "No such environment.")
    if st["status"] == "ready":
        return {"status": "ready"}
    _mgr(rt).install(h)
    return {"status": "installing"}


@router.post("/impl/envs/{h}/stop")
async def stop_install(h: str, rt: RT) -> dict[str, Any]:
    return {"stopped": _mgr(rt).stop_install(h)}


# ---- datasets ---------------------------------------------------------------------------------------
@router.get("/impl/datasets")
async def catalog(rt: RT) -> dict[str, Any]:
    return {"datasets": [e.public() for e in ds.CATALOG.values() if rt.settings.dev or not e.dev_only]}


class SubsetIn(BaseModel):
    name: str = Field(max_length=120)
    split: str = Field(default="train", max_length=20)
    n: int = Field(default=500, ge=1, le=2_000_000)
    classes: list[str] = Field(default_factory=list, max_length=200)
    seed: int = Field(default=0, ge=0, le=2**31)


def _entry(rt: Any, body: SubsetIn) -> tuple[ds.Entry, ds.SubsetParams]:
    e = ds.find(body.name)
    if e is None or (e.dev_only and not rt.settings.dev):
        raise HTTPException(404, f"PaperPath doesn't know a dataset called “{body.name}”.")
    try:
        return e, ds.clamp(e, ds.SubsetParams(body.split, body.n, tuple(body.classes), body.seed))
    except ValueError as err:
        raise HTTPException(400, str(err)) from None


@router.post("/impl/datasets/estimate")
async def estimate(body: SubsetIn, rt: RT) -> dict[str, Any]:
    e, p = _entry(rt, body)
    with rt.db.read() as c:
        r = c.execute(
            "SELECT id FROM datasets WHERE name = ? AND version = ?", (e.name, e.version)
        ).fetchone()
        downloaded = bool(r and svc.dataset_downloaded(c, r[0]))
    est = ds.estimate(e, p)
    if downloaded:
        est.update(download_bytes=0, note=f"{e.name} is already downloaded; only the index is new.")
    return {
        "entry": e.public(),
        "params": {"split": p.split, "n": p.n, "classes": list(p.classes), "seed": p.seed},
        **est,
    }


@router.post("/impl/levels/{level_id}/dataset")
async def choose_subset(level_id: str, body: SubsetIn, rt: RT) -> dict[str, Any]:
    """Download (once) and index the subset: the confirmation from the picker."""
    e, p = _entry(rt, body)
    if e.gated:
        raise HTTPException(409, f"{e.name} can't be downloaded here: {e.licence} Use Attach folder.")
    with _Err():
        with rt.db.read() as c:
            svc.level_row(c, level_id)
        _mgr(rt).prepare_subset(level_id, e, p)
    return {"status": "preparing"}


class AttachIn(SubsetIn):
    folder: str = Field(max_length=1000)


@router.post("/impl/levels/{level_id}/dataset/attach")
async def attach(level_id: str, body: AttachIn, rt: RT) -> dict[str, Any]:
    """A gated set (ImageNet, COCO) from a folder you downloaded yourself. Read only; never moved or copied."""
    e, p = _entry(rt, body)
    folder = Path(body.folder).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(400, "That folder doesn't exist (give the full path).")
    with _Err():
        async with rt.db.write() as c:
            svc.level_row(c, level_id)
            row = svc.dataset_row(c, _home(rt), e)
            assert row is not None
            c.execute(
                "UPDATE datasets SET path = ?, spec_json = ? WHERE id = ?",
                (
                    str(folder),
                    json.dumps({"ident": e.ident, "downloaded": True, "attached": True}),
                    row["id"],
                ),
            )
        _mgr(rt).prepare_subset(level_id, e, p)
    return {"status": "preparing"}


@router.post("/impl/levels/{level_id}/dataset/stop")
async def stop_data(level_id: str, rt: RT) -> dict[str, Any]:
    return {"stopped": _mgr(rt).stop(f"data:{level_id}")}


# ---- TensorBoard ------------------------------------------------------------------------------------
def _tb_python(rt: Any, ws_id: str) -> Path:
    home = _home(rt)
    with rt.db.read() as c:
        rows = c.execute(
            "SELECT l.env_hash, l.requirements_json FROM impl_levels l JOIN impl_workspaces w ON w.exercise_id = l.exercise_id "
            "WHERE w.id = ? AND l.env_hash IS NOT NULL ORDER BY l.level DESC",
            (ws_id,),
        ).fetchall()
    for h, reqs in rows:
        if any(envs.name_of(r) == "tensorboard" for r in json.loads(reqs or "[]")):
            py = envs.python_of(envs.env_dir(home, h))
            if py.exists():
                return py
    raise HTTPException(409, "TensorBoard comes with level 3's environment: install it first.")


def _has_events(root: Path) -> bool:
    return root.is_dir() and any(root.rglob("events.out.tfevents.*"))


@router.get("/tensorboard/{ws_id}")
async def tb_status(ws_id: str, rt: RT) -> dict[str, Any]:
    try:
        root = svc.tb_root(_home(rt), ws_id)
    except ValueError:
        raise HTTPException(404, "No such workspace.") from None
    b = rt.parts["tensorboard"].status(ws_id)
    return {"running": b is not None, "url": b.url if b else None, "has_runs": _has_events(root)}


@router.post("/tensorboard/{ws_id}/start")
async def tb_start(ws_id: str, rt: RT) -> dict[str, Any]:
    try:
        root = svc.tb_root(_home(rt), ws_id)
    except ValueError:
        raise HTTPException(404, "No such workspace.") from None
    py = _tb_python(rt, ws_id)
    try:
        b = await rt.parts["tensorboard"].start(ws_id, py, root)
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    return {"running": True, "url": b.url, "has_runs": _has_events(root)}


@router.post("/tensorboard/{ws_id}/heartbeat")
async def tb_heartbeat(ws_id: str, rt: RT) -> dict[str, Any]:
    return {"running": rt.parts["tensorboard"].heartbeat(ws_id)}


@router.post("/tensorboard/{ws_id}/stop")
async def tb_stop(ws_id: str, rt: RT) -> dict[str, Any]:
    return {"stopped": await rt.parts["tensorboard"].stop(ws_id)}


# ---- Compute (Preferences) ----------------------------------------------------------------------------
@router.get("/compute")
async def compute(rt: RT) -> dict[str, Any]:
    home = _home(rt)
    with rt.db.read() as c:
        s = svc.compute_summary(c, home)
        runners = [
            {"id": r[0], "kind": r[1], "name": r[2], "is_default": bool(r[3])}
            for r in c.execute(
                "SELECT id, kind, name, is_default FROM runners WHERE is_archived = 0 ORDER BY is_default DESC, name"
            )
        ]
    devices = sorted(set(_mgr(rt).devices.values()))
    return {**s, "runners": runners, "device": devices[0] if devices else None}


class CleanIn(BaseModel):
    older_than_days: int = Field(default=30, ge=0, le=3650)


@router.post("/compute/clean")
async def clean(body: CleanIn, rt: RT) -> dict[str, Any]:
    async with rt.db.write() as c:
        removed = svc.clean_envs(c, _home(rt), older_than_days=body.older_than_days)
    return {"removed": removed}


@router.post("/compute/test")
async def test_local(rt: RT) -> dict[str, Any]:
    """Local runner check: uv is there, and which device torch would use (in a ready env)."""
    home = _home(rt)
    if envs.uv_binary() is None:
        return {"ok": False, "message": "uv isn't installed or on PATH."}
    with rt.db.read() as c:
        ready = [
            r[0] for r in c.execute("SELECT hash FROM impl_envs WHERE status = 'ready' ORDER BY used_at DESC")
        ]
    for h in ready:
        py = envs.python_of(envs.env_dir(home, h))
        if py.exists():
            dev = await svc.device_for(_mgr(rt), py, home)
            return {"ok": True, "device": dev, "message": f"Local runner works. Device: {dev}."}
    return {
        "ok": True,
        "device": None,
        "message": "uv found. The device is detected once an exercise environment exists.",
    }
