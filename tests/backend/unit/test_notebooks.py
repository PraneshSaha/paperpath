"""M9b-1a units: notebook files (docs/phases/M9b.md §9b.1, §9b.6): cell operations merged by id, the
revision, edits made outside PaperPath, path safety, and outputs rendered into a safe allowlist."""

from __future__ import annotations

import base64
import json
import os

import nbformat
import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
from paperpath.services import notebooks as nbs

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()


@pytest.fixture()
def home(tmp_path):
    return tmp_path


@pytest.fixture()
def eid(home):
    c = open_connection(home / "t.db")
    migrate(c, home / "t.db")
    e = ex.create(c, home, title="Smaller pooling grid")
    c.close()
    return e


def ops(home, eid, rel, *o):
    return nbs.apply(home, eid, rel, list(o))


def test_new_notebooks_are_real_ipynb_with_one_code_cell_and_ids(home, eid):
    rel = nbs.create(home, eid)
    assert rel == "untitled.ipynb" and nbs.create(home, eid) == "untitled-2.ipynb"
    nb = nbformat.read(ex.folder(home, eid) / rel, as_version=4)
    nbformat.validate(nb)
    assert (nb.nbformat, nb.nbformat_minor) >= (4, 5) and [c.cell_type for c in nb.cells] == ["code"]
    assert nb.cells[0].get("id")
    with pytest.raises(nbs.NotebookError):
        nbs.create(home, eid, "untitled")  # a name you chose that exists is refused, not renamed


def test_cell_operations_merge_by_id_and_bump_the_revision(home, eid):
    rel = nbs.create(home, eid, "explore")
    v = nbs.view(home, eid, rel)
    first = v["cells"][0]["id"]
    v = ops(home, eid, rel, {"op": "set_source", "id": first, "source": "import math"},
            {"op": "insert", "after": first, "type": "markdown", "source": "### Notes", "id": "md-1"},
            {"op": "insert", "after": "md-1", "type": "code", "source": "math.pi"})  # fmt: skip
    assert [c["type"] for c in v["cells"]] == ["code", "markdown", "code"] and v["rev"] == 2
    assert v["inserted"][0] == "md-1" and v["cells"][0]["source"] == "import math"
    last = v["cells"][2]["id"]
    v = ops(
        home,
        eid,
        rel,
        {"op": "move", "id": last, "after": None},
        {"op": "set_type", "id": "md-1", "type": "code"},
    )
    assert v["cells"][0]["id"] == last and v["cells"][2]["type"] == "code"
    v = ops(
        home, eid, rel, {"op": "insert", "after": first, "type": "code", "id": "md-1"}
    )  # a retried insert
    assert len(v["cells"]) == 3 and v["rev"] == 3  # no change, no new revision


def test_an_op_on_a_cell_deleted_elsewhere_is_refused_alone(home, eid):
    rel = nbs.create(home, eid)
    first = nbs.view(home, eid, rel)["cells"][0]["id"]
    v = ops(
        home,
        eid,
        rel,
        {"op": "set_source", "id": "gone", "source": "x"},
        {"op": "set_source", "id": first, "source": "y = 1"},
    )
    assert len(v["refused"]) == 1 and v["refused"][0]["index"] == 0 and v["cells"][0]["source"] == "y = 1"
    v = ops(home, eid, rel, {"op": "delete", "id": first})
    assert len(v["cells"]) == 1 and v["cells"][0]["id"] != first  # never empty: a fresh cell takes its place


def test_an_edit_made_in_jupyter_is_noticed_and_kept(home, eid):
    rel = nbs.create(home, eid)
    p = ex.folder(home, eid) / rel
    nb = nbformat.read(p, as_version=4)
    nb.cells.append(nbformat.v4.new_markdown_cell("added in Jupyter"))
    nbformat.write(nb, p)
    v = nbs.view(home, eid, rel)
    assert v["external"] and v["cells"][-1]["source"] == "added in Jupyter"
    v = ops(home, eid, rel, {"op": "set_source", "id": v["cells"][0]["id"], "source": "print(1)"})
    assert v["cells"][-1]["source"] == "added in Jupyter" and not v["external"]


def test_a_notebook_without_ids_gets_them(home, eid):
    p = ex.folder(home, eid) / "old.ipynb"
    p.write_text(json.dumps({"nbformat": 4, "nbformat_minor": 2, "metadata": {},
                             "cells": [{"cell_type": "code", "source": ["a = 1"], "metadata": {}, "outputs": [], "execution_count": None}]}))  # fmt: skip
    v = nbs.view(home, eid, "old.ipynb")
    cid = v["cells"][0]["id"]
    v = ops(home, eid, "old.ipynb", {"op": "set_source", "id": cid, "source": "a = 2"})
    assert v["cells"][0]["source"] == "a = 2" and nbformat.read(p, as_version=4).nbformat_minor >= 5


def test_paths_stay_inside_and_links_are_refused(home, eid, tmp_path_factory):
    for bad in ("../x.ipynb", "/etc/x.ipynb", "runs/x.ipynb", "notes.txt", "a/b/c/d.ipynb"):
        with pytest.raises(ex.ExperimentError):
            nbs.path(home, eid, bad)
    outside = tmp_path_factory.mktemp("elsewhere") / "secret.ipynb"
    nbformat.write(nbformat.v4.new_notebook(), outside)
    os.symlink(outside, ex.folder(home, eid) / "link.ipynb")
    with pytest.raises(nbs.NotebookError):
        nbs.view(home, eid, "link.ipynb")
    with pytest.raises(ex.ExperimentError):  # the plain-text editor never writes a notebook
        ex.write_file(home, eid, "untitled.ipynb", "{}")


def test_big_notebooks_are_refused_and_left_out_of_run_snapshots(home, eid, tmp_path):
    p = ex.folder(home, eid) / "big.ipynb"
    p.write_bytes(b" " * (nbs.MAX_NOTEBOOK + 1))
    with pytest.raises(nbs.NotebookError):
        nbs.view(home, eid, "big.ipynb")
    small = nbs.create(home, eid, "small")
    dst = tmp_path / "snap"
    ex.snapshot(ex.folder(home, eid), dst)
    assert (dst / small).exists() and not (dst / "big.ipynb").exists()
    listed = {f["path"]: f for f in ex.files(home, eid)}
    assert listed[small]["notebook"] and not listed[small]["editable"] and not listed["main.py"]["notebook"]


# ---- outputs ----------------------------------------------------------------------------------------
def test_outputs_are_rendered_into_a_safe_allowlist():
    out = nbs.render_outputs([
        {"output_type": "stream", "name": "stdout", "text": "\x1b[31mred\x1b[0m done\n"},
        {"output_type": "error", "ename": "KeyError", "evalue": "'grid'", "traceback": ["\x1b[0;31mKeyError\x1b[0m: 'grid'"]},
        {"output_type": "display_data", "data": {"image/png": PNG, "text/plain": "<Figure>"}},
        {"output_type": "display_data", "data": {"image/png": "not base64!!"}},
        {"output_type": "display_data", "data": {"image/svg+xml": "<svg xmlns='http://www.w3.org/2000/svg'/>"}},
        {"output_type": "execute_result", "data": {"text/html": "<table><tr><td>1</td></tr></table><img src='https://evil.example/x.png'>"}},
        {"output_type": "display_data", "data": {"application/vnd.jupyter.widget-view+json": {}}},
        {"output_type": "display_data", "data": {"application/x-weird": "?"}},
        {"output_type": "execute_result", "data": {"text/plain": "0.312"}},
    ])  # fmt: skip
    kinds = [o["k"] for o in out]
    assert kinds == ["stream", "error", "image", "note", "image", "html", "note", "note", "text"]
    assert out[0]["text"] == "red done\n" and "\x1b" not in out[1]["text"]
    assert out[2]["mime"] == "image/png" and out[4]["mime"] == "image/svg+xml"
    html = out[5]["srcdoc"]
    assert (
        html.index("Content-Security-Policy") < html.index("<table>")
        and "default-src 'none'" in html
        and "img-src data:" in html
    )
    assert "JavaScript" in out[6]["text"]


def test_outputs_are_capped_per_text_and_per_cell():
    big = "x" * (nbs.MAX_TEXT_OUT + 10)
    out = nbs.render_outputs([{"output_type": "stream", "name": "stdout", "text": big}])
    assert out[0]["cut"] and len(out[0]["text"]) == nbs.MAX_TEXT_OUT
    many = [{"output_type": "stream", "name": "stdout", "text": "y" * 900_000} for _ in range(10)]
    out = nbs.render_outputs(many)
    assert out[-1]["k"] == "note" and "5 MB" in out[-1]["text"] and len(out) < 10


# ---- kernel output → the notebook (M9b-1b) ----------------------------------------------------------
def test_kernel_lines_become_outputs_merged_collapsed_and_rebuilt_the_same_way():
    lines = [
        {"t": "stream", "name": "stdout", "text": "epoch 1\n 10%\r 50%\r100%\n"},
        {"t": "stream", "name": "stdout", "text": "done ✓\n"},
        {"t": "stream", "name": "stderr", "text": "warn\n"},
        {"t": "display", "data": {"text/plain": "42"}},
        {"t": "error", "ename": "KeyError", "evalue": "'x'", "traceback": ["KeyError: 'x'"]},
        {"t": "done", "status": "error", "execution_count": 3},
    ]
    outs, done = nbs.outputs_from_lines(lines)
    assert [o["output_type"] for o in outs] == ["stream", "stream", "display_data", "error"]
    assert outs[0]["text"] == "epoch 1\n100%\ndone ✓\n" and done["execution_count"] == 3
    again, _ = nbs.outputs_from_lines(lines)
    assert again == outs  # a reattach rebuilds from byte 0: the same outputs, not doubled
    cleared, _ = nbs.outputs_from_lines([*lines[:2], {"t": "clear"}, lines[3]])
    assert [o["output_type"] for o in cleared] == ["display_data"]


def test_set_outputs_replaces_a_cells_outputs_and_stamps_where_they_came_from(home, eid):
    rel = nbs.create(home, eid)
    cid = nbs.view(home, eid, rel)["cells"][0]["id"]
    ops(home, eid, rel, {"op": "set_source", "id": cid, "source": "print(1)"})
    outs, _ = nbs.outputs_from_lines([{"t": "stream", "name": "stdout", "text": "1\n"}])
    for _ in range(2):
        _rev, edited = nbs.set_outputs(
            home, eid, rel, cid, outs, 1, {"session": "nbs-0123456789ab", "gen": 0, "seq": 0}
        )
    cell = nbs.view(home, eid, rel)["cells"][0]
    assert cell["outputs"] == [{"k": "stream", "name": "stdout", "text": "1\n", "cut": False}]
    assert cell["execution_count"] == 1 and cell["session"] == "nbs-0123456789ab" and edited
    assert nbs.set_outputs(home, eid, rel, "gone", outs, 1, {}) is None
