"""Notebooks in an experiment folder (docs/phases/M9b.md §9b.1, §9b.6): real .ipynb files (nbformat 4.5).

- The browser never sends a whole notebook: it sends **cell operations by cell id** that the server merges
  into what's on disk under a per-notebook lock (read → apply → tmp + os.replace), so a source save, an
  output write (M9b-1b) and an edit made in Jupyter don't overwrite each other.
- The revision is a counter in the notebook's own metadata (`metadata.paperpath.rev`), bumped on every
  write here. A file that differs from what this server last wrote was changed outside PaperPath: the
  view says so (`external`), and operations still merge by cell id.
- Outputs are untrusted. The view renders them into a small allowlist: text and errors (ANSI stripped,
  capped), PNG/JPEG/SVG images (base64 checked), HTML inside a CSP'd srcdoc (no scripts, no network
  loads), Markdown (rendered by the app's Markdown, which never renders raw HTML), and a live install's
  result (§9b.13, shape-checked; only the last one in a cell is shown). Anything else is a note.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nbformat as _nbformat

from paperpath.runners import _pp_pkgs as pkgs
from paperpath.services import experiments as ex

nbformat: Any = _nbformat  # untyped library: one typed handle for this module

MAX_NOTEBOOK = 25 * 1024 * 1024
MAX_TEXT_OUT = 1_000_000  # one text output, characters
MAX_IMAGE = 2 * 1024 * 1024  # one image, bytes
MAX_CELL_OUT = 5 * 1024 * 1024  # all outputs of one cell, as rendered
MAX_SOURCE = 1_000_000
MAX_OPS = 500
_CELL_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_IMAGES = ("image/png", "image/jpeg")
_NEEDS_JS = ("application/javascript", "application/vnd.jupyter.widget-view+json", "text/javascript")
CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"

_locks: dict[tuple[str, int], asyncio.Lock] = {}
_written: dict[str, str] = {}  # path → sha256 of the bytes this server last wrote


class NotebookError(ex.ExperimentError):
    pass


def lock(home: Path, eid: str, rel: str) -> asyncio.Lock:
    """One lock per notebook per event loop: an asyncio.Lock binds to the loop it first waits on, and the app
    can be stopped and started again in one process (a restart, the tests)."""
    key = (str(path(home, eid, rel)), id(asyncio.get_running_loop()))
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


# ---- paths ------------------------------------------------------------------------------------------
def path(home: Path, eid: str, rel: str) -> Path:
    """The notebook's file, checked on every use: relative, ≤ 3 folders deep, inside the experiment
    folder, not a symlink (nor under one)."""
    root = ex.folder(home, eid)
    p = root / ex.safe_rel(rel, suffixes=(".ipynb",))
    ex.check_inside(root, p, NotebookError)
    return p


def moved(home: Path, eid: str, old: str, new: str) -> None:
    """After a rename: what this server last wrote follows the file (so it isn't "changed outside
    PaperPath"), and the old name's locks go (a new file there gets its own)."""
    a, b = str(path(home, eid, old)), str(path(home, eid, new))
    if a in _written:
        _written[b] = _written.pop(a)
    for key in [k for k in _locks if k[0] == a and not _locks[k].locked()]:
        del _locks[key]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _ensure_ids(nb: Any) -> bool:
    """nbformat 4.5 cell ids; a notebook without them gets them (written on the next save)."""
    changed = False
    if (nb.nbformat, nb.nbformat_minor) < (4, 5):
        nb.nbformat_minor = 5
        changed = True
    seen: set[str] = set()
    for cell in nb.cells:
        cid = cell.get("id")
        if not isinstance(cid, str) or not _CELL_ID.match(cid) or cid in seen:
            cell["id"] = _new_id()
            changed = True
        seen.add(cell["id"])
    return changed


def _read(p: Path) -> tuple[Any, bytes]:
    if not p.is_file():
        raise NotebookError("That notebook doesn't exist.", 404)
    if p.stat().st_size > MAX_NOTEBOOK:
        raise NotebookError(
            f"Notebooks over {MAX_NOTEBOOK // 1024**2} MB aren't opened here: clear some outputs in Jupyter.",
            413,
        )
    raw = p.read_bytes()
    return parse(raw), raw


def parse(raw: bytes) -> Any:
    """A notebook from its bytes (nbformat 4); 422 when it isn't one PaperPath can read."""
    try:
        return nbformat.reads(raw.decode("utf-8"), as_version=4)
    except Exception as e:  # nbformat raises several types for a bad file
        raise NotebookError(
            f"That file isn't a notebook PaperPath can read ({type(e).__name__}).", 422
        ) from None


def dump(nb: Any) -> bytes:
    """The notebook's bytes as written; 413 over 25 MB."""
    data: bytes = nbformat.writes(nb).encode("utf-8")
    if len(data) > MAX_NOTEBOOK:
        raise NotebookError("That would make the notebook over 25 MB.", 413)
    return data


def _write(p: Path, nb: Any) -> None:
    meta = nb.metadata.setdefault("paperpath", {})
    meta["rev"] = int(meta.get("rev", 0)) + 1
    data = dump(nb)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    _written[str(p)] = _sha(data)


def forked(nb: Any, clear_outputs: bool) -> Any:
    """A parent's notebook as a fork gets it (docs/phases/M17.md §17.1.4): the parent's kernel bookkeeping
    (`metadata.paperpath`, on the notebook and on each cell) is dropped, so the child starts at rev 0 with
    no claim on the parent's kernels; with `clear_outputs`, outputs and execution counts go too. Cell ids
    are kept (bad ones repaired)."""
    nb.metadata.pop("paperpath", None)
    for cell in nb.cells:
        cell.get("metadata", {}).pop("paperpath", None)
        if clear_outputs and cell.get("cell_type") == "code":
            cell["outputs"] = []
            cell["execution_count"] = None
    _ensure_ids(nb)
    return nb


# ---- create / read ----------------------------------------------------------------------------------
def create(home: Path, eid: str, name: str | None = None) -> str:
    """A new notebook with one empty code cell; `untitled.ipynb` (then -2, -3 …) when no name is given."""
    base_name = (name or "untitled").strip()
    if not base_name.endswith(".ipynb"):
        base_name += ".ipynb"
    rel = ex.safe_rel(base_name, suffixes=(".ipynb",))
    root = ex.folder(home, eid)
    if not root.is_dir():
        raise NotebookError("That experiment doesn't exist.", 404)
    stem, n = rel[: -len(".ipynb")], 1
    while (root / rel).exists():
        if name:
            raise NotebookError(f"“{rel}” already exists.", 409)
        n += 1
        rel = f"{stem}-{n}.ipynb"
    p = path(home, eid, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    nb = nbformat.v4.new_notebook()
    nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    nb.metadata["language_info"] = {"name": "python"}
    nb.cells = [nbformat.v4.new_code_cell("")]
    _ensure_ids(nb)
    _write(p, nb)
    return rel


def view(home: Path, eid: str, rel: str) -> dict[str, Any]:
    """Call under `lock(...)`: a notebook that needed cell ids gets them written now, so the ids the
    browser edits by are the ones on disk."""
    p = path(home, eid, rel)
    nb, raw = _read(p)
    if _ensure_ids(nb):
        external = str(p) in _written and _written[str(p)] != _sha(raw)
        _write(p, nb)
        v = _view(p, rel, nb, None)
        v["external"] = external
        return v
    return _view(p, rel, nb, raw)


def _view(p: Path, rel: str, nb: Any, raw: bytes | None) -> dict[str, Any]:
    key = str(p)
    external = raw is not None and key in _written and _written[key] != _sha(raw)
    if raw is not None:
        _written[key] = _sha(raw)  # say it once; later views compare against this
    return {
        "path": rel,
        "rev": int(nb.metadata.get("paperpath", {}).get("rev", 0)),
        "external": external,
        "cells": [_cell(c) for c in nb.cells],
    }


def _cell(c: Any) -> dict[str, Any]:
    t = c.get("cell_type")
    out: dict[str, Any] = {
        "id": c["id"],
        "type": t if t in ("code", "markdown") else "raw",
        "source": _src(c.get("source")),
    }
    if t == "code":
        out["execution_count"] = c.get("execution_count")
        out["outputs"] = render_outputs(c.get("outputs") or [])
        run = (c.get("metadata") or {}).get("paperpath") or {}
        out["session"] = run.get("session") if isinstance(run, dict) else None  # which kernel produced them
        gen = run.get("gen") if isinstance(run, dict) else None
        out["gen"] = gen if isinstance(gen, int) and not isinstance(gen, bool) else None  # and its generation
    return out


def _src(s: Any) -> str:
    return "".join(s) if isinstance(s, list) else str(s or "")


# ---- outputs ----------------------------------------------------------------------------------------
def _text(s: Any) -> str:
    return _ANSI.sub("", _src(s))


def _cap(s: str, n: int = MAX_TEXT_OUT) -> tuple[str, bool]:
    return (s, False) if len(s) <= n else (s[:n], True)


def _b64(s: Any, limit: int) -> str | None:
    """A base64 image payload, checked; None when it isn't valid or is too big."""
    v = re.sub(r"\s+", "", _src(s))
    if len(v) * 3 // 4 > limit:
        return None
    try:
        base64.b64decode(v, validate=True)
    except (binascii.Error, ValueError):
        return None
    return v


def wrap_html(html: str) -> str:
    """HTML output for a sandboxed iframe's srcdoc: the CSP comes first, so no scripts run and nothing
    loads from the network (images only as data: URIs)."""
    body, cut = _cap(html, MAX_TEXT_OUT)
    note = "<p style='color:#888'>(cut: the output was over 1 MB)</p>" if cut else ""
    return (
        f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{CSP}">'
        "<meta charset=utf-8><style>body{font:13px system-ui,sans-serif;margin:6px;color:#222;background:#fff}"
        "table{border-collapse:collapse}td,th{border-bottom:1px solid #ddd;padding:3px 8px;text-align:right}</style>"
        f"{body}{note}"
    )


def _short(v: Any, n: int = 100) -> str | None:
    return str(v)[:n] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None


def pip_output(data: Any) -> dict[str, Any] | None:
    """A live install's output (`_pp_pkgs.MIME`, written by the kernel, so untrusted): its shape checked and
    cut to size, or None. Running: {running, reqs}; done: {save, items: [{req, name, status, version, loaded,
    message}]}."""
    if not isinstance(data, dict) or data.get("v") != 1:
        return None
    if data.get("state") == "running":
        reqs = data.get("reqs")
        ok = [r for r in reqs if isinstance(r, str) and pkgs.is_req(r)] if isinstance(reqs, list) else []
        return {"running": True, "reqs": ok[: pkgs.MAX_ITEMS]}
    items = data.get("items")
    if not isinstance(items, list):
        return None
    out = []
    for it in items[: pkgs.MAX_ITEMS]:
        if not isinstance(it, dict) or it.get("status") not in pkgs.STATUSES:
            continue
        out.append({"req": str(it.get("req") or "")[: pkgs.MAX_REQ], "name": str(it.get("name") or "")[:200],
                    "status": it["status"], "version": _short(it.get("version")), "loaded": _short(it.get("loaded")),
                    "message": str(it.get("message") or "")[:2000]})  # fmt: skip
    return {"running": False, "save": data.get("save") is True, "items": out}


def _bundle(data: dict[str, Any]) -> dict[str, Any]:
    if pkgs.MIME in data:
        pip = pip_output(data[pkgs.MIME])
        if pip is not None:
            return {"k": "pip", **pip}
    for mime in _IMAGES:
        if mime in data:
            v = _b64(data[mime], MAX_IMAGE)
            return (
                {"k": "image", "mime": mime, "b64": v}
                if v
                else {"k": "note", "text": "An image over 2 MB (or unreadable) isn't shown."}
            )
    if "image/svg+xml" in data:
        svg = _src(data["image/svg+xml"]).encode("utf-8")
        if len(svg) > MAX_IMAGE:
            return {"k": "note", "text": "An SVG over 2 MB isn't shown."}
        return {"k": "image", "mime": "image/svg+xml", "b64": base64.b64encode(svg).decode()}
    if "text/html" in data:
        return {"k": "html", "srcdoc": wrap_html(_src(data["text/html"]))}
    if "text/markdown" in data:
        t, cut = _cap(_src(data["text/markdown"]))
        return {"k": "markdown", "text": t, "cut": cut}
    if "text/plain" in data:
        t, cut = _cap(_text(data["text/plain"]))
        return {"k": "text", "text": t, "cut": cut}
    if any(m in data for m in _NEEDS_JS):
        return {"k": "note", "text": "This output needs JavaScript: open the notebook in Jupyter to see it."}
    kinds = ", ".join(sorted(str(k) for k in data)[:3])
    return {"k": "note", "text": f"An output of a type PaperPath doesn't show ({kinds[:80]})."}


def render_outputs(outputs: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    total = 0
    last_pip = max((i for i, o in enumerate(outputs) if _is_pip(o)), default=-1)
    for i, o in enumerate(outputs):
        if _is_pip(o) and i != last_pip:  # the "installing" output gives way to the result
            continue
        t = o.get("output_type")
        if t == "stream":
            text, cut = _cap(_text(o.get("text")))
            r: dict[str, Any] = {
                "k": "stream",
                "name": "stderr" if o.get("name") == "stderr" else "stdout",
                "text": text,
                "cut": cut,
            }
        elif t == "error":
            tb = "\n".join(_text(x) for x in (o.get("traceback") or []))
            text, cut = _cap(tb or f"{o.get('ename', 'Error')}: {o.get('evalue', '')}")
            r = {
                "k": "error",
                "ename": str(o.get("ename", ""))[:200],
                "evalue": _text(o.get("evalue"))[:2000],
                "text": text,
                "cut": cut,
            }
        elif t in ("execute_result", "display_data"):
            data = o.get("data") or {}
            r = _bundle(data if isinstance(data, dict) else {})
        else:
            continue
        size = len(str(r.get("text", ""))) + len(str(r.get("b64", ""))) + len(str(r.get("srcdoc", "")))
        if total + size > MAX_CELL_OUT:
            out.append({"k": "note", "text": "More output was cut here: this cell's outputs are over 5 MB."})
            break
        total += size
        out.append(r)
    return out


def _is_pip(o: Any) -> bool:
    data = o.get("data") if isinstance(o, dict) else None
    return o.get("output_type") == "display_data" and isinstance(data, dict) and pkgs.MIME in data


def last_pip(outputs: list[Any]) -> Any:
    """The data of a request's last live-install result (not the "installing" one), or None."""
    for o in reversed(outputs):
        if _is_pip(o) and isinstance(o["data"][pkgs.MIME], dict) and "items" in o["data"][pkgs.MIME]:
            return o["data"][pkgs.MIME]
    return None


# ---- cell operations --------------------------------------------------------------------------------
def apply(home: Path, eid: str, rel: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge cell operations into the notebook on disk. Call under `lock(...)`. An operation on a cell
    that no longer exists (deleted elsewhere) is refused on its own; the rest still apply."""
    if len(ops) > MAX_OPS:
        raise NotebookError("Too many changes at once.", 413)
    p = path(home, eid, rel)
    nb, raw0 = _read(p)
    raw: bytes | None = raw0
    fixed = _ensure_ids(nb)
    external = str(p) in _written and _written[str(p)] != _sha(raw0)
    refused: list[dict[str, Any]] = []
    inserted: list[str] = []
    changed = fixed
    code_changed = False  # Started coding (M15): an op that changes a code cell's code, not an id fix-up
    for i, op in enumerate(ops):
        try:
            one, code = _one(nb, op, inserted)
            changed = changed or one
            code_changed = code_changed or code
        except NotebookError as e:
            refused.append({"index": i, "reason": str(e)})
    if changed:
        _write(p, nb)
        raw = None
    v = _view(p, rel, nb, raw)
    v.update(
        external=external or v["external"], refused=refused, inserted=inserted, code_changed=code_changed
    )
    return v


def _find(nb: Any, cid: Any) -> int:
    if not isinstance(cid, str):
        raise NotebookError("A cell id is missing.")
    for i, c in enumerate(nb.cells):
        if c["id"] == cid:
            return i
    raise NotebookError("That cell isn't in the notebook any more (changed elsewhere).")


def _after(nb: Any, after: Any) -> int:
    return 0 if after is None else _find(nb, after) + 1


def _new_cell(kind: str, source: str = "", cid: str | None = None) -> Any:
    if kind not in ("code", "markdown"):
        raise NotebookError("A cell is code or Markdown.")
    c = nbformat.v4.new_code_cell(source) if kind == "code" else nbformat.v4.new_markdown_cell(source)
    c["id"] = cid if cid and _CELL_ID.match(cid) else _new_id()
    return c


def _one(nb: Any, op: dict[str, Any], inserted: list[str]) -> tuple[bool, bool]:
    """Apply one operation: (the notebook changed, a code cell's code changed). Moving or deleting cells
    and Markdown edits change the notebook but not its code."""
    kind = op.get("op")
    if kind == "set_source":
        i = _find(nb, op.get("id"))
        src = op.get("source")
        if not isinstance(src, str) or len(src) > MAX_SOURCE:
            raise NotebookError("A cell's text must be under 1 MB.")
        if _src(nb.cells[i].get("source")) == src:
            return False, False
        nb.cells[i]["source"] = src
        # "an edited cell ran" ticks the research checklist's built (M10b, M9b-1b)
        nb.cells[i].setdefault("metadata", {})["paperpath_edited"] = datetime.now(UTC).isoformat()
        return True, nb.cells[i].get("cell_type") == "code"
    if kind == "insert":
        cid = op.get("id")
        if isinstance(cid, str) and any(c["id"] == cid for c in nb.cells):
            return False, False  # a retry of an insert that already landed
        at = _after(nb, op.get("after"))
        cell = _new_cell(
            str(op.get("type", "code")),
            str(op.get("source") or "")[:MAX_SOURCE],
            cid if isinstance(cid, str) else None,
        )
        nb.cells.insert(at, cell)
        inserted.append(cell["id"])
        return True, cell["cell_type"] == "code" and bool(_src(cell.get("source")).strip())
    if kind == "delete":
        try:
            i = _find(nb, op.get("id"))
        except NotebookError:
            return False, False  # already gone
        del nb.cells[i]
        if not nb.cells:
            nb.cells.append(_new_cell("code"))
        return True, False
    if kind == "move":
        i = _find(nb, op.get("id"))
        cell = nb.cells.pop(i)
        try:
            at = _after(nb, op.get("after"))
        except NotebookError:
            nb.cells.insert(i, cell)
            raise
        nb.cells.insert(at, cell)
        return at != i, False
    if kind == "set_type":
        i = _find(nb, op.get("id"))
        old = nb.cells[i]
        new = str(op.get("type"))
        if old.get("cell_type") == new:
            return False, False
        cell = _new_cell(new, _src(old.get("source")), old["id"])
        nb.cells[i] = cell
        return True, new == "code" and bool(_src(cell.get("source")).strip())
    raise NotebookError("Unknown change.")


def delete(home: Path, eid: str, rel: str) -> None:
    p = path(home, eid, rel)
    if p.is_file():
        p.unlink()
    _written.pop(str(p), None)


# ---- kernel output → the notebook (M9b-1b) ----------------------------------------------------------
def collapse_cr(text: str) -> str:
    """Progress bars (tqdm) rewrite a line with \r: keep what the line finally showed."""
    out = []
    for line in text.split("\n"):
        if "\r" in line:
            line = next((part for part in reversed(line.split("\r")) if part), "")
        out.append(line)
    return "\n".join(out)


def outputs_from_lines(lines: list[dict[str, Any]]) -> tuple[list[Any], dict[str, Any] | None]:
    """A request's messages (gen-<n>/out/<seq>.jsonl) as nbformat outputs, and its `done` line if any.
    Built from the whole file every time, so applying it twice (a reattach) gives the same outputs."""
    outs: list[Any] = []
    done = None
    for m in lines:
        t = m.get("t")
        if t == "stream":
            name = "stderr" if m.get("name") == "stderr" else "stdout"
            if outs and outs[-1].get("output_type") == "stream" and outs[-1].get("name") == name:
                outs[-1]["text"] = outs[-1]["text"] + str(m.get("text", ""))
            else:
                outs.append(nbformat.v4.new_output("stream", name=name, text=str(m.get("text", ""))))
        elif t == "display":
            data = m.get("data") if isinstance(m.get("data"), dict) else {}
            outs.append(nbformat.v4.new_output("display_data", data=data))
        elif t == "error":
            tb = [str(x) for x in (m.get("traceback") or [])][:200]
            outs.append(nbformat.v4.new_output("error", ename=str(m.get("ename", ""))[:200],
                                               evalue=str(m.get("evalue", ""))[:5000], traceback=tb))  # fmt: skip
        elif t == "clear":
            outs = []
        elif t == "done":
            done = m
    for o in outs:
        if o.get("output_type") == "stream":
            o["text"] = collapse_cr(o["text"])
    return outs, done


def set_outputs(
    home: Path, eid: str, rel: str, cell_id: str, outputs: list[Any], execution_count: int | None,
    run: dict[str, Any],
) -> tuple[int, str | None] | None:  # fmt: skip
    """Replace one cell's outputs (call under `lock(...)`). Returns (the new revision, when the cell was last
    edited) or None when the cell is gone (deleted while it ran) or the notebook can't be read."""
    try:
        p = path(home, eid, rel)
        nb, _raw = _read(p)
    except ex.ExperimentError:
        return None
    _ensure_ids(nb)
    for c in nb.cells:
        if c["id"] == cell_id and c.get("cell_type") == "code":
            c["outputs"] = outputs
            c["execution_count"] = execution_count
            meta = c.setdefault("metadata", {})
            meta["paperpath"] = run
            _write(p, nb)
            return int(nb.metadata["paperpath"]["rev"]), meta.get("paperpath_edited")
    return None


def source_of(home: Path, eid: str, rel: str, cell_id: str) -> str | None:
    """One cell's source now (call under `lock(...)`), or None."""
    try:
        return next((c["source"] for c in cells_of(home, eid, rel) if c["id"] == cell_id), None)
    except ex.ExperimentError:
        return None


def cells_of(home: Path, eid: str, rel: str) -> list[dict[str, Any]]:
    """The cells as {id, type, source}, for sending to a kernel (call under `lock(...)`)."""
    nb, _raw = _read(path(home, eid, rel))
    _ensure_ids(nb)
    return [{"id": c["id"], "type": c.get("cell_type"), "source": _src(c.get("source"))} for c in nb.cells]
