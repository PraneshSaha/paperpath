"""Volumes (docs/phases/M9c.md, M9c-1): the list, a volume, keeping a run's outputs as one, and the
volumes an experiment's runs attach."""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.services import desktop
from paperpath.services import experiments as ex
from paperpath.services import volume_add as add
from paperpath.services import volumes as svc

router = APIRouter(tags=["volumes"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.VolumeError | ex.ExperimentError | desktop.DesktopError):
            raise HTTPException(e.status, str(e)) from None


def _home(rt: Any) -> Path:
    return Path(rt.settings.home)


def _changed(rt: Any, **kw: Any) -> None:
    rt.bus.publish("volumes.changed", **kw)


@router.get("/volumes")
async def listing(rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return {**svc.listing(c, _home(rt)), "desktop": desktop.available()}


class NewVolume(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    from_run: str | None = Field(default=None, max_length=40)  # keep this run's outputs as the volume


@router.post("/volumes")
async def create(body: NewVolume, rt: RT) -> dict[str, Any]:
    home = _home(rt)
    with _Err():
        svc.check_name(body.name)
        src = None
        if body.from_run:
            with rt.db.read() as c:
                src = svc.outputs_source(c, home, body.from_run)
        staged = await asyncio.to_thread(svc.prepare_tree, home, src)
        try:
            async with rt.db.write() as c:
                v = svc.create(c, home, body.name, staged, run_id=body.from_run,
                               note=f"outputs of {body.from_run}" if body.from_run else None)  # fmt: skip
        except Exception:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(svc.discard_staging, home, staged[0])
            raise
    _changed(rt, volume_id=v["id"])
    return v


@router.get("/volumes/{vid}")
async def one(vid: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return svc.view(c, _home(rt), vid)


class VolumePatch(BaseModel):
    keep_versions: int | None = None
    checkpoint_glob: str | None = Field(default=None, max_length=200)
    pin: dict[str, Any] | None = None


@router.patch("/volumes/{vid}")
async def patch(vid: str, body: VolumePatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.update(c, _home(rt), vid, body.model_dump(exclude_unset=True))
            v = svc.view(c, _home(rt), vid)
    _changed(rt, volume_id=vid)
    return v


@router.delete("/volumes/{vid}")
async def delete(vid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.remove(c, _home(rt), vid)
    _changed(rt, volume_id=vid)
    return {"ok": True}


class Attach(BaseModel):
    volume_id: str = Field(max_length=20)
    mode: Literal["ro", "rw"]


class AttachIn(BaseModel):
    volumes: list[Attach] = Field(max_length=20)


@router.put("/experiments/{eid}/volumes")
async def set_experiment(eid: str, body: AttachIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            ex.get(c, _home(rt), eid)
            out = svc.set_experiment_volumes(c, eid, [a.model_dump() for a in body.volumes])
    rt.bus.publish("journal.changed", experiment_id=eid)
    return out


# ---- adding files (docs/phases/M9c.md §c.12) ---------------------------------------------------------------
class Pick(BaseModel):
    kind: Literal["files", "folder"]


@router.post("/system/pick")
async def pick(body: Pick, request: Request, rt: RT) -> dict[str, Any]:
    """The Mac's own picker; what was picked, described (files, size, refused names, a zip's contents)."""
    with _Err():
        paths = await desktop.pick(body.kind, request.is_disconnected)
        items = [await asyncio.to_thread(add.describe, _home(rt), p) for p in paths]
    return {"items": items}


@router.post("/volumes/{vid}/reveal")
async def reveal(vid: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.reveal(c, _home(rt), vid)
    return {"ok": True}


@router.post("/volumes/{vid}/uploads")
async def new_upload(vid: str, rt: RT) -> dict[str, Any]:
    """Room for files dropped in the page; each is then sent with PUT, and the add takes the upload's id."""
    with _Err():
        with rt.db.read() as c:
            svc._row(c, vid)
        return {"upload": await asyncio.to_thread(add.new_upload, _home(rt), vid)}


@router.put("/volumes/{vid}/uploads/{uid}")
async def put_upload(vid: str, uid: str, path: str, request: Request, rt: RT) -> dict[str, Any]:
    """One dropped file as the raw body, streamed to disk (never spooled whole first)."""
    raw = request.headers.get("content-length")
    with _Err():
        n = await add.write_upload(
            _home(rt), vid, uid, path, request.stream(), int(raw) if raw and raw.isdigit() else None
        )
    return {"bytes": n}


@router.delete("/volumes/{vid}/uploads/{uid}")
async def drop_upload(vid: str, uid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        add._upload(vid, uid)
        await asyncio.to_thread(add.drop_upload, _home(rt), uid)
    return {"ok": True}


class AddIn(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=200)
    uploads: list[str] = Field(default_factory=list, max_length=10)
    into: str = Field(default="", max_length=200)
    unzip: bool = True


@router.post("/volumes/{vid}/add")
async def add_files(vid: str, body: AddIn, rt: RT) -> dict[str, Any]:
    """Start adding: the latest version plus these files becomes the next version (in the background)."""
    with _Err():
        state = await add.start(
            rt, vid, paths=body.paths, uploads=body.uploads, into=body.into, unzip=body.unzip
        )
    _changed(rt, volume_id=vid)
    return state


@router.post("/volumes/{vid}/add/stop")
async def stop_add(vid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        svc.check_id(vid)
        return {"add": add.stop(_home(rt), vid)}
