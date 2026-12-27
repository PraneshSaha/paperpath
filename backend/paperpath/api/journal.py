"""Experiments and the research journal (docs/phases/M9a.md §9.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from paperpath.api.deps import RT
from paperpath.api.impl import PaidConfirm
from paperpath.runners import envs
from paperpath.services import desktop, impl, kernels, milestones, volumes
from paperpath.services import exp_files as xf
from paperpath.services import experiments as svc
from paperpath.services import notebooks as nbs

router = APIRouter(tags=["journal"])


class _Err:
    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: BaseException | None, tb: Any) -> None:
        if isinstance(e, svc.ExperimentError | desktop.DesktopError):
            raise HTTPException(e.status, str(e)) from None
        if isinstance(e, impl.ImplError):
            raise HTTPException(e.status, str(e)) from None


def _home(rt: Any) -> Path:
    return Path(rt.settings.home)


def _changed(rt: Any, eid: str | None = None) -> None:
    rt.bus.publish("journal.changed", experiment_id=eid)


# ---- experiments ---------------------------------------------------------------------------------------
class NewExperiment(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    hypothesis: str = Field(default="", max_length=4000)
    paper_ids: list[int] = Field(default_factory=list, max_length=20)
    item_ids: list[str] = Field(default_factory=list, max_length=svc.MAX_ITEMS)
    # M16: link this paper as the experiment's pass 4 or Reproduce paper (at most one of them)
    pass4_paper_id: int | None = None
    reproduce_paper_id: int | None = None
    done_when: str = Field(default="", max_length=1000)  # pass 4's "Done when", into main.py's docstring


class ItemsIn(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=svc.MAX_ITEMS)


@router.get("/experiments")
async def list_experiments(rt: RT) -> dict[str, Any]:
    with rt.db.read() as c:
        return {"experiments": svc.listing(c)}


@router.get("/experiments/prefill")
async def prefill(
    rt: RT, item_ids: Annotated[list[str], Query(min_length=1, max_length=svc.MAX_ITEMS)]
) -> dict[str, Any]:
    """What "Test in an experiment" fills in from the chosen questions."""
    with _Err(), rt.db.read() as c:
        return svc.prefill(c, item_ids)


@router.post("/experiments")
async def create(body: NewExperiment, rt: RT) -> dict[str, Any]:
    if body.pass4_paper_id is not None and body.reproduce_paper_id is not None:
        raise HTTPException(422, "An experiment is linked for pass 4 or for Reproduce, not both.")
    purpose = (
        ("pass4", body.pass4_paper_id)
        if body.pass4_paper_id is not None
        else ("reproduce", body.reproduce_paper_id)
        if body.reproduce_paper_id is not None
        else None
    )
    with _Err():
        async with rt.db.write() as c:
            eid = svc.create(c, _home(rt), title=body.title, hypothesis=body.hypothesis, paper_ids=body.paper_ids,
                             item_ids=body.item_ids, purpose=purpose, done_when=body.done_when)  # fmt: skip
    _changed(rt, eid)
    if body.item_ids:
        rt.bus.publish("passes.changed")  # their stage is now testing
    if purpose is not None:
        _papers_changed(rt, [purpose[1]])
    return {"id": eid}


def _papers_changed(rt: Any, paper_ids: list[int]) -> None:
    """Pass 4's code state and Reproduce follow an experiment's links (M16)."""
    for pid in paper_ids:
        rt.bus.publish("passes.changed", paper_id=pid)
        rt.bus.publish("steps.changed", paper_id=pid)


@router.put("/experiments/{eid}/items")
async def link_items(eid: str, body: ItemsIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.link_items(c, eid, body.item_ids)
    _changed(rt, eid)
    rt.bus.publish("passes.changed")
    return {"ok": True}


@router.delete("/experiments/{eid}/items/{item_id}")
async def unlink_item(eid: str, item_id: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.unlink_item(c, eid, item_id)
    _changed(rt, eid)
    rt.bus.publish("passes.changed")
    return {"ok": True}


@router.get("/experiments/{eid}")
async def get(eid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        reqs, dropped = svc.requirements(_home(rt), eid)
        h = envs.env_hash(reqs)
        async with rt.db.write() as c:
            svc.get(c, _home(rt), eid)
            impl.ensure_env_row(c, h, reqs)  # so the review-and-install dialog has something to show
    with _Err(), rt.db.read() as c:
        e = svc.get(c, _home(rt), eid)
        e["runs"] = svc.runs(c, eid)
        e["volumes"] = volumes.experiment_volumes(c, eid)  # attached by default (M9c-1)
        for r in e["runs"]:
            r["volumes"] = volumes.lease_attachments(c, r["id"])
        e["env"] = {"hash": h, "packages": reqs, "dropped": dropped, "state": impl.env_state(c, _home(rt), h)}
    async with rt.db.write() as c:
        e["nb_env"] = kernels.session_env(c, _home(rt), eid)  # the notebook kernel's own env (M9b-1b)
    e["files"] = svc.files(_home(rt), eid)
    with rt.db.read() as c:
        busy = kernels.live_notebooks(c, eid)
    for f in e["files"]:
        f["kernel_live"] = f["path"] in busy  # its kernel must stop before it's renamed
    return e


class ExperimentPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    hypothesis: str | None = Field(default=None, max_length=4000)
    status: Literal["planned", "running", "done", "dropped"] | None = None
    command: str | None = Field(default=None, max_length=500)
    timeout_s: int | None = None
    runner_id: str | None = Field(default=None, max_length=40)


@router.patch("/experiments/{eid}")
async def patch(eid: str, body: ExperimentPatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.update(c, eid, body.model_dump(exclude_unset=True))
    _changed(rt, eid)
    return {"ok": True}


class MachineIn(BaseModel):
    provider: Literal["modal", "runpod"]
    machine: dict[str, Any] | None = None  # None: forget it (Compute's defaults again)


@router.put("/experiments/{eid}/machine")
async def set_machine(eid: str, body: MachineIn, rt: RT) -> dict[str, Any]:
    """The Run card's Change (§9.10.2): this provider's machine for the next runs. Not while one is going."""
    from paperpath.services import remote_runs

    with _Err():
        async with rt.db.write() as c:
            remote_runs.set_experiment_machine(c, eid, body.provider, body.machine)
            machines = remote_runs.experiment_machines(c, eid)
    _changed(rt, eid)
    return {"machines": machines}


@router.delete("/experiments/{eid}")
async def remove(eid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            papers = list(svc.purposes(c, eid))
            moved = svc.remove(c, _home(rt), eid)
    _changed(rt, eid)
    _papers_changed(rt, papers)  # a deleted experiment no longer counts for pass 4 or Reproduce
    return {"moved_to": moved}


class PaperLink(BaseModel):
    paper_id: int
    on: bool = True


@router.post("/experiments/{eid}/papers")
async def link(eid: str, body: PaperLink, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.link_paper(c, eid, body.paper_id, body.on)
    _changed(rt, eid)
    if not body.on:
        _papers_changed(rt, [body.paper_id])  # its purpose went with the link
    return {"ok": True}


class PurposeIn(BaseModel):
    purpose: Literal["pass4", "reproduce"] | None


@router.put("/experiments/{eid}/papers/{paper_id}/purpose")
async def set_purpose(eid: str, paper_id: int, body: PurposeIn, rt: RT) -> dict[str, Any]:
    """Use for pass 4 / Count toward Reproduce, and undo (M16 §16.1.5): only the learner sets a purpose."""
    with _Err():
        async with rt.db.write() as c:
            svc.set_purpose(c, eid, paper_id, body.purpose)
    _changed(rt, eid)
    _papers_changed(rt, [paper_id])
    return {"ok": True}


@router.post("/experiments/{eid}/open")
async def open_folder(eid: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        svc.open_folder(_home(rt), eid)
    return {"ok": True}


@router.get("/experiments/{eid}/export")
async def export(eid: str, rt: RT) -> Response:
    """The experiment as Markdown: hypothesis, papers, runs with their log tails, and notes."""
    from paperpath.services.export import slug

    with _Err(), rt.db.read() as c:
        md = svc.export_md(c, _home(rt), eid)
        title = svc.get(c, _home(rt), eid)["title"]
    return Response(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug(title)}.md"'},
    )


# files: the workspace's pane and viewer (docs/phases/M9a.md §9.11), then writing and renaming
@router.get("/experiments/{eid}/tree")
async def tree(eid: str, rt: RT, dir: str = "", offset: int = 0, limit: int = xf.PAGE) -> dict[str, Any]:
    """One folder of the experiment (folders first, a page at a time)."""
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        live = kernels.live_notebooks(c, eid)
    with _Err():
        return xf.exp_tree(_home(rt), eid, dir, offset, limit, live)


@router.get("/experiments/{eid}/entry")
async def entry(eid: str, path: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        live = kernels.live_notebooks(c, eid)
    with _Err():
        return {"root": str(svc.folder(_home(rt), eid)), "entry": xf.exp_entry(_home(rt), eid, path, live)}


@router.get("/experiments/{eid}/file")
async def read_file(eid: str, path: str, rt: RT) -> dict[str, Any]:
    """Any text file in the folder (run-written ones too), as strict UTF-8; 415 when it isn't text."""
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        return {"path": path, "text": xf.read_text(xf.exp_file(_home(rt), eid, path), svc.ExperimentError)}


@router.get("/experiments/{eid}/image")
async def read_image(eid: str, path: str, rt: RT) -> Response:
    """An image's bytes for the viewer (fetched with the token header, shown from a blob URL)."""
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        data, media = xf.read_image(xf.exp_file(_home(rt), eid, path), svc.ExperimentError)
    return Response(data, media_type=media, headers=_IMAGE_HEADERS)


_IMAGE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'",
}


class RevealIn(BaseModel):
    path: str = Field(default="", max_length=1000)


@router.post("/experiments/{eid}/reveal")
async def reveal(eid: str, body: RevealIn, rt: RT) -> dict[str, Any]:
    """Show a file or folder of the experiment in Finder."""
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        root = svc.folder(_home(rt), eid)
        xf.exp_entry(_home(rt), eid, body.path)  # checked: no links, nothing outside
        desktop.open_in_finder(root.joinpath(*body.path.split("/")) if body.path else root)
    return {"ok": True}


class FileIn(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    text: str = Field(max_length=svc.MAX_FILE)


@router.put("/experiments/{eid}/file")
async def write_file(eid: str, body: FileIn, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        coding = milestones.coding_open(c, eid) and milestones.file_changes_code(
            _home(rt), eid, body.path, body.text
        )
    marked = False
    if coding:  # the first changed file is Started coding (M15 §15.6.1); a write transaction only then
        async with rt.db.write() as c:
            marked = milestones.mark(c, eid, "coding")
    with _Err():
        svc.write_file(_home(rt), eid, body.path, body.text)
    if marked or body.path == "requirements.txt":  # an open kernel bar shows what changed (§9b.13)
        _changed(rt, eid)
    return {"ok": True}


class RenameIn(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=120)


@router.post("/experiments/{eid}/file/rename")
async def rename_file(eid: str, body: RenameIn, rt: RT) -> dict[str, Any]:
    """Rename a file or a notebook in its folder (docs/phases/M9b.md §9b.11). A notebook: under its lock
    (no cell write can race it) and in one write with its sessions (no kernel start can either)."""
    home = _home(rt)
    with _Err(), rt.db.read() as c:
        svc.get(c, home, eid)
    with _Err():
        if body.path.endswith(".ipynb"):
            async with nbs.lock(home, eid, body.path), rt.db.write() as c:
                new = kernels.rename_notebook(c, home, eid, body.path, body.name)
            if new != body.path:
                rt.bus.publish("notebook.renamed", experiment_id=eid, path=body.path, to=new)
        else:
            src, dst, new = svc.plan_rename(home, eid, body.path, body.name)
            if new != body.path:
                svc.apply_rename(src, dst)
    _changed(rt, eid)
    return {"path": new}


@router.delete("/experiments/{eid}/file")
async def delete_file(eid: str, path: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        svc.delete_file(_home(rt), eid, path)
    return {"ok": True}


# notebooks (docs/phases/M9b.md §9b.1): their own routes, cell operations merged under a lock
class NewNotebook(BaseModel):
    name: str | None = Field(default=None, max_length=120)


@router.post("/experiments/{eid}/notebooks")
async def new_notebook(eid: str, body: NewNotebook, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        rel = nbs.create(_home(rt), eid, body.name)
    _changed(rt, eid)
    return {"path": rel}


def _kernels(rt: Any) -> kernels.Kernels:
    k: kernels.Kernels = rt.parts["kernels"]
    return k


def _decorate(rt: Any, eid: str, v: dict[str, Any]) -> dict[str, Any]:
    """The notebook plus its kernel (the toolbar) and each cell's marker (queued, running, aborted, stale)."""
    with rt.db.read() as c:
        s = kernels.live(c, eid, v["path"]) or kernels.latest(c, eid, v["path"])
        live_id = s["id"] if s and s["status"] != "ended" else None
        k = kernels.kernel_view(c, s, _kernels(rt).view.get(s["id"]) if s else None)
        if k is not None and s is not None and s["status"] != "ended":
            k["reqs"] = kernels.reqs_delta(c, _home(rt), eid, s)  # the requirements notice (§9b.13)
            k["install"] = _kernels(rt).install_view(s["id"])
        lost = kernels.lost_sessions(c, {x.get("session") or "" for x in v["cells"]})
        v["marks"] = kernels.marks(c, live_id, lost, v["cells"])
    v["kernel"] = k
    return v


@router.get("/experiments/{eid}/notebook")
async def get_notebook(eid: str, path: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        async with nbs.lock(_home(rt), eid, path):
            v = nbs.view(_home(rt), eid, path)
    return _decorate(rt, eid, v)


class CellOps(BaseModel):
    ops: list[dict[str, Any]] = Field(max_length=nbs.MAX_OPS)


@router.patch("/experiments/{eid}/notebook")
async def patch_notebook(eid: str, path: str, body: CellOps, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
        coding = milestones.coding_open(c, eid)
    with _Err():
        async with nbs.lock(_home(rt), eid, path):
            v = nbs.apply(_home(rt), eid, path, body.ops)
    rt.bus.publish("notebook.changed", experiment_id=eid, path=v["path"], rev=v["rev"])
    if v.pop("code_changed") and coding:  # a changed code cell is Started coding (M15 §15.6.1)
        async with rt.db.write() as c:
            if milestones.mark(c, eid, "coding"):
                _changed(rt, eid)
    return _decorate(rt, eid, v)


class StartKernel(BaseModel):
    run_all: bool = False
    runner_id: str = Field(
        default="local", max_length=40
    )  # this Mac, an SSH host (M9b-2b) or RunPod (M9b-2c)
    # a paid machine's confirmation: {machine, budget, total, session: {idle_minutes, deadline_minutes}}
    confirm: dict[str, Any] | None = None


@router.post("/experiments/{eid}/notebook/kernel")
async def start_kernel(eid: str, path: str, rt: RT, body: StartKernel | None = None) -> dict[str, Any]:
    """Start a kernel on the machine picked: this Mac at once; a host or a pod once it's there and set up
    (the toolbar follows the steps). A pod needs the cost confirmation's `confirm`."""
    b = body or StartKernel()
    with _Err():
        return await _kernels(rt).start(
            eid, path, run_all=b.run_all, runner_id=b.runner_id, confirm=b.confirm
        )


class RunCells(BaseModel):
    cells: list[str] | None = Field(default=None, max_length=2000)  # None: every code cell, as one batch


@router.post("/experiments/{eid}/notebook/run")
async def run_cells(eid: str, path: str, body: RunCells, rt: RT) -> dict[str, Any]:
    with _Err():
        n = await _kernels(rt).run(eid, path, body.cells, batch=body.cells is None or len(body.cells) > 1)
    return {"queued": n}


@router.post("/experiments/{eid}/notebook/kernel/push")
async def kernel_push(eid: str, path: str, rt: RT) -> dict[str, Any]:
    """A host's kernel: send the experiment's files changed since they were sent (never deletes there)."""
    with _Err():
        return {"files": await _kernels(rt).push(eid, path)}


@router.post("/experiments/{eid}/notebook/kernel/pull")
async def kernel_pull(eid: str, path: str, rt: RT) -> dict[str, Any]:
    """A host's kernel: bring its outputs/ into the experiment's sessions/<id>/outputs/."""
    with _Err():
        return {"files": await _kernels(rt).pull(eid, path)}


@router.post("/experiments/{eid}/notebook/kernel/install")
async def kernel_install(eid: str, path: str, rt: RT) -> dict[str, Any]:
    """The notice's Install into this kernel (docs/phases/M9b.md §9b.13): requirements.txt's new package
    lines go into the running kernel (`{queued: [lines]}`); pressed again while it's still queued, it's
    withdrawn (`{withdrawn: true}`). 409: no live kernel, still starting, nothing to install, one running;
    502: the kernel can't be reached."""
    with _Err():
        return await _kernels(rt).install(eid, path)


@router.post("/experiments/{eid}/notebook/kernel/{op}")
async def kernel_op(eid: str, path: str, op: str, rt: RT) -> dict[str, Any]:
    with _Err():
        await _kernels(rt).control(eid, path, op)
    return {"ok": True}


@router.delete("/experiments/{eid}/notebook")
async def delete_notebook(eid: str, path: str, rt: RT) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        svc.get(c, _home(rt), eid)
    with _Err():
        # the check and the delete in one write: no kernel start in between
        async with nbs.lock(_home(rt), eid, path), rt.db.write() as c:
            if kernels.live(c, eid, path):
                raise HTTPException(409, "A kernel is running for this notebook: stop it first.")
            nbs.delete(_home(rt), eid, path)
    _changed(rt, eid)
    return {"ok": True}


# runs
class ContinueFrom(BaseModel):
    """Continue from a volume's version (M9c-1 §c.5): attached read-write, PP_RESUME_FROM its checkpoint."""

    volume_id: str = Field(max_length=20)
    version: int | None = Field(default=None, ge=1)


class RunIn(BaseModel):
    """A paid runner's confirmation (what the drawer showed); nothing for this Mac or SSH."""

    confirm: PaidConfirm | None = None
    continue_from: ContinueFrom | None = None


@router.post("/experiments/{eid}/run")
async def run(eid: str, rt: RT, body: RunIn | None = None) -> dict[str, Any]:
    mgr: impl.Manager = rt.parts["impl"]
    with _Err():
        confirm = body.confirm.model_dump(exclude_none=True) if body and body.confirm else None
        cont = body.continue_from.model_dump() if body and body.continue_from else None
        rid = await mgr.start_experiment_run(eid, confirm, cont)
    _changed(rt, eid)
    return {"run_id": rid}


# ---- the journal ---------------------------------------------------------------------------------------
class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=50_000)
    experiment_id: str | None = Field(default=None, max_length=40)
    paper_id: int | None = None


@router.get("/journal")
async def journal(
    rt: RT,
    experiment_id: str | None = None,
    kind: str | None = None,
    paper_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    item_id: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    with _Err(), rt.db.read() as c:
        return {
            "entries": svc.entries(
                c,
                _home(rt),
                experiment_id=experiment_id,
                kind=kind,
                paper_id=paper_id,
                since=since,
                until=until,
                item_id=item_id,
                limit=limit,
            )
        }


@router.post("/journal")
async def add_note(body: NoteIn, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            jid = svc.add_note(c, body.body, experiment_id=body.experiment_id, paper_id=body.paper_id)
    _changed(rt, body.experiment_id)
    return {"id": jid}


class EntryPatch(BaseModel):
    body: str = Field(max_length=50_000)


@router.patch("/journal/{jid}")
async def edit(jid: str, body: EntryPatch, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.edit_entry(c, jid, body.body)
    _changed(rt)
    return {"ok": True}


@router.delete("/journal/{jid}")
async def delete(jid: str, rt: RT) -> dict[str, Any]:
    with _Err():
        async with rt.db.write() as c:
            svc.delete_entry(c, jid)
    _changed(rt)
    return {"ok": True}
