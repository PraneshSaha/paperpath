"""Forking an experiment over the API (docs/phases/M17.md §17.4): which files are copied, clashes,
requirements, volumes, notebooks, provenance on every rename and delete path, the graph, and failure
atomicity (no row, no live folder, no staging tree left)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
from pathlib import Path

import nbformat
import pytest

from paperpath.services import experiments as ex
from paperpath.services import forks
from paperpath.services import notebooks as nbs
from paperpath.services import volumes as vol


def _exp(c, title: str = "A", command: str | None = None) -> str:
    eid = c.post(
        "/api/experiments", json={"title": title, "hypothesis": f"H of {title}", "paper_ids": []}
    ).json()["id"]
    if command:
        assert c.patch(f"/api/experiments/{eid}", json={"command": command}).status_code == 200
    return eid


def _root(settings, e: str) -> Path:
    return ex.folder(Path(settings.home), e)


def _put(settings, e: str, rel: str, data: bytes | str) -> Path:
    p = _root(settings, e) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


def P(eid: str, include=("",), exclude=()) -> dict:
    return {"experiment_id": eid, "include": list(include), "exclude": list(exclude)}


def _plan(c, parents, clear=False):
    return c.post("/api/experiments/fork-plan", json={"parents": parents, "clear_outputs": clear})


def _fork(
    c, parents, *, title="Child", clashes=(), reqs=None, volumes=None, clear=False, digest=None, papers=()
):
    if digest is None:
        r = _plan(c, parents, clear)
        assert r.status_code == 200, r.text
        digest = r.json()["digest"]
    fork = {"parents": parents, "clear_outputs": clear, "digest": digest, "clashes": list(clashes),
            "requirements": reqs or {}}  # fmt: skip
    if volumes is not None:
        fork["volumes"] = volumes
    return c.post(
        "/api/experiments", json={"title": title, "hypothesis": "", "paper_ids": list(papers), "fork": fork}
    )


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}


def _snap(root: Path) -> dict[str, tuple]:
    out = {}
    for p in root.rglob("*"):
        st = os.lstat(p)
        out[p.relative_to(root).as_posix()] = (
            st.st_mode,
            st.st_mtime_ns,
            p.read_bytes() if p.is_file() and not p.is_symlink() else None,
        )
    return out


def _db(settings) -> sqlite3.Connection:
    return sqlite3.connect(Path(settings.home) / "paperpath.db")


def _staging_empty(settings) -> bool:
    st = vol.root(Path(settings.home)) / ".staging"
    return not st.exists() or not any(st.iterdir())


def _ids(c) -> set[str]:
    return {x["id"] for x in c.get("/api/experiments").json()["experiments"]}


def _nb(cells: list[tuple[str, str]], *, paperpath=True) -> bytes:
    nb = nbformat.v4.new_notebook()
    for i, (src, out) in enumerate(cells):
        cell = nbformat.v4.new_code_cell(src)
        cell["id"] = f"cell{i}"
        cell["execution_count"] = i + 1
        cell["outputs"] = [nbformat.v4.new_output("stream", name="stdout", text=out)]
        if paperpath:
            cell["metadata"]["paperpath"] = {"session": "nbs-000000000001", "gen": 2}
        nb.cells.append(cell)
    if paperpath:
        nb.metadata["paperpath"] = {"rev": 7}
    return nbformat.writes(nb).encode()


# ---- what is copied ----------------------------------------------------------------------------------------
def test_a_fork_copies_exactly_the_ticked_files_and_leaves_the_parent_alone(app_client, settings, tmp_path):
    c = app_client
    a = _exp(c, "CPC audio encoder")
    outside = tmp_path / "outside"
    (outside / "d").mkdir(parents=True)
    (outside / "secret.txt").write_text("secret")
    (outside / "d" / "x.py").write_text("x")
    for rel in ("src/a.py", "src/b.py", "src/data/x.csv", "src/data/keep.csv", "runs/r1/out.txt",
                "outputs/o.txt", "sessions/s/x.txt", "volumes/v/x.txt", ".hidden", ".paperpath/kernels/k/x",
                "__pycache__/c.pyc", "src/__pycache__/c.pyc", "src/.env"):  # fmt: skip
        _put(settings, a, rel, rel)
    os.symlink(outside / "secret.txt", _root(settings, a) / "linkfile.txt")
    os.symlink(outside / "d", _root(settings, a) / "linkdir")
    before = _snap(_root(settings, a))
    parents = [
        P(
            a,
            ["src", "runs", "outputs", "linkfile.txt", "linkdir", "src/data/keep.csv"],
            ["src/b.py", "src/data"],
        )
    ]
    plan = _plan(c, parents).json()
    assert plan["totals"]["files"] == 2 and plan["parents"][0]["files"] == 2
    # "N of M files": M is every file the tree offers, not hidden, cached, linked or run-written ones
    root = _root(settings, a)
    offered = set()
    for d, _, names in os.walk(root):
        for n in names:
            rel = (Path(d) / n).relative_to(root)
            hidden = any(x.startswith(".") or x == "__pycache__" for x in rel.parts)
            run_written = rel.parts[0] in ("runs", "outputs", "sessions", "volumes")
            if not (
                hidden or run_written or os.path.islink(root / rel) or rel.as_posix() == "requirements.txt"
            ):
                offered.add(rel.as_posix())
    assert {"src/a.py", "src/data/keep.csv"} <= offered and plan["parents"][0]["total"] == len(offered)
    assert plan["prefill"]["title"].startswith("CPC audio encoder") and plan["prefill"]["hypothesis"]
    r = _fork(c, parents)
    assert r.status_code == 200, r.text
    child = r.json()["id"]
    root = _root(settings, child)
    assert _files(root) == {"src/a.py", "src/data/keep.csv", "main.py", "requirements.txt"}
    assert (root / "src/a.py").read_text() == "src/a.py"
    assert _snap(_root(settings, a)) == before  # bytes, mode and mtime of every parent file
    with _db(settings) as db:
        row = db.execute(
            "SELECT env_hash, coding_at, first_run_at FROM experiments WHERE id = ?", (child,)
        ).fetchone()
        assert row == (None, None, None)
        assert (
            db.execute("SELECT COUNT(*) FROM notebook_sessions WHERE experiment_id = ?", (child,)).fetchone()[
                0
            ]
            == 0
        )
        srcs = db.execute(
            "SELECT path, source_experiment_id, source_path, sha256, size FROM experiment_file_sources WHERE experiment_id = ? ORDER BY path",
            (child,),
        ).fetchall()
    assert [(s[0], s[1], s[2]) for s in srcs] == [
        ("src/a.py", a, "src/a.py"),
        ("src/data/keep.csv", a, "src/data/keep.csv"),
    ]
    for path, _e, _sp, sha, size in srcs:
        data = (root / path).read_bytes()
        assert sha == hashlib.sha256(data).hexdigest() and size == len(data)
    assert not (root / ".paperpath").exists()
    assert _staging_empty(settings)


def test_bad_requests_are_refused_and_leave_nothing(app_client, settings, tmp_path):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "src/a.py", "a")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.py").write_text("x")
    os.symlink(tmp_path / "out", _root(settings, a) / "linkdir")
    known = _ids(c)
    bad = [
        [P(a, ["src"], ["src"])],  # the same path in both lists
        [P(a, ["requirements.txt"])],
        [P(a, ["../x"])], [P(a, ["/etc"])], [P(a, ["a\\b"])], [P(a, ["a\x00b"])], [P(a, [".paperpath"])],
        [P(a, ["linkdir/x.py"])],  # through a linked folder
        [P(a), P(a)],  # duplicate parents
        [P(_exp(c, f"p{i}")) for i in range(5)],  # five parents
        [P(a, ["x"] * 501)],  # over-long list
        [P(a, ["a" * 1001])],  # over-long path
    ]  # fmt: skip
    known = _ids(c)
    for parents in bad:
        assert _plan(c, parents).status_code == 422, parents
        assert _fork(c, parents, digest="x").status_code == 422, parents
    assert _ids(c) == known and _staging_empty(settings)


def test_parents_must_be_live(app_client, settings):
    c = app_client
    a = _exp(c, "A")
    assert c.delete(f"/api/experiments/{a}").status_code == 200
    r = _plan(c, [P(a)])
    assert r.status_code == 409 and r.json()["detail"]["removed"] == [a]


# ---- clashes -----------------------------------------------------------------------------------------------
def _two(c, settings):
    a, b = _exp(c, "CPC audio encoder"), _exp(c, "InfoNCE on toy sequences")
    _put(settings, a, "src/model.py", "model A")
    _put(settings, b, "src/model.py", "model B")
    _put(settings, a, "utils.py", "same")
    _put(settings, b, "utils.py", "same")
    _put(settings, a, "Notes.txt", "notes A")
    _put(settings, b, "notes.txt", "notes B")
    _put(settings, a, "data", "a file called data")
    _put(settings, b, "data/x.csv", "1,2")
    return a, b


def test_clashes_must_be_resolved_and_resolve_by_take_rename_or_leave_out(app_client, settings):
    c = app_client
    a, b = _two(c, settings)
    parents = [P(a), P(b)]
    plan = _plan(c, parents).json()
    by = {x["key"]: x for x in plan["clashes"]}
    assert set(by) == {"main.py", "src/model.py", "utils.py", "notes.txt", "data"}
    assert by["utils.py"]["identical"] and not by["src/model.py"]["identical"]
    assert by["main.py"]["main"] and not by["main.py"]["renamable"]
    assert by["data"]["folder_from"] == [b]
    assert by["src/model.py"]["options"][1]["suggest"] == "model-infonce.py"
    assert _fork(c, parents, digest=plan["digest"]).status_code == 422  # unresolved
    good = [
        {"path": "main.py", "take": a},
        {"path": "src/model.py", "take": a},
        {"path": "src/model.py", "rename": {"experiment_id": b, "to": "model-b.py"}},
        {"path": "Notes.txt", "leave_out": b},
        {"path": "data", "rename": {"experiment_id": a, "to": "a-data"}},
    ]
    for i, wrong in enumerate(
        (
            [
                *good[1:],
                {"path": "main.py", "rename": {"experiment_id": b, "to": "main2.py"}},
            ],  # main.py can't be renamed
            [*good[:2], {"path": "src/model.py", "rename": {"experiment_id": b, "to": "../x.py"}}, *good[3:]],
            [
                *good[:2],
                {"path": "src/model.py", "rename": {"experiment_id": b, "to": "sub/x.py"}},
                *good[3:],
            ],
            [
                *good[:2],
                {"path": "src/model.py", "rename": {"experiment_id": b, "to": "MODEL.py"}},
                *good[3:],
            ],  # case clash
            [
                *good[:2],
                {"path": "src/model.py", "rename": {"experiment_id": b, "to": ".x.py"}},
                *good[3:],
            ],  # a dot name
            [*good[:4]],  # the file "data" where B has a folder
        )
    ):
        assert _fork(c, parents, clashes=wrong, digest=plan["digest"]).status_code == 422, i
    r = _fork(c, parents, clashes=good, digest=plan["digest"])
    assert r.status_code == 200, r.text
    root = _root(settings, r.json()["id"])
    assert (root / "src/model.py").read_text() == "model A" and (
        root / "src/model-b.py"
    ).read_text() == "model B"
    assert (root / "utils.py").read_text() == "same" and (root / "Notes.txt").read_text() == "notes A"
    assert (root / "a-data").read_text() == "a file called data" and (
        root / "data/x.csv"
    ).read_text() == "1,2"
    assert (root / "main.py").read_text() == (_root(settings, a) / "main.py").read_text()
    with _db(settings) as db:
        src = dict(db.execute("SELECT path, source_experiment_id FROM experiment_file_sources WHERE experiment_id = ?",
                              (r.json()["id"],)).fetchall())  # fmt: skip
    assert src["src/model-b.py"] == b and src["src/model.py"] == a and src["utils.py"] == a


def test_no_main_py_gives_the_default_and_an_unticked_command_file_only_warns(app_client, settings):
    c = app_client
    a = _exp(c, "A", command="python train.py --epochs 1")
    _put(settings, a, "lib.py", "x")
    plan = _plan(c, [P(a, ["lib.py"])]).json()
    assert any("train.py" in w for w in plan["warnings"])
    r = _fork(c, [P(a, ["lib.py"])], title="Kid")
    assert r.status_code == 200
    root = _root(settings, r.json()["id"])
    assert "Kid" in (root / "main.py").read_text()
    assert c.get(f"/api/experiments/{r.json()['id']}").json()["command"] == "python train.py --epochs 1"


# ---- requirements ------------------------------------------------------------------------------------------
def test_requirements_one_parent_verbatim_and_conflicts_chosen(app_client, settings, tmp_path):
    c = app_client
    a, b = _exp(c, "A"), _exp(c, "B")
    text_a = "# mine\nnumpy\ntorch==2.5.1\nPillow\n--extra-index-url https://x/simple\n"
    _put(settings, a, "requirements.txt", text_a)
    _put(settings, b, "requirements.txt", "numpy\ntorch>=2.3\npillow\nx; python_version>'3'\n")
    one = _fork(c, [P(a, [])])
    assert (_root(settings, one.json()["id"]) / "requirements.txt").read_text() == text_a
    parents = [P(a, []), P(b, [])]
    plan = _plan(c, parents).json()
    rq = plan["requirements"]
    assert [x["name"] for x in rq["conflicts"]] == ["torch"]
    assert [x["line"] for x in rq["installed"]] == ["x; python_version>'3'"]
    assert [x["line"] for x in rq["never_installed"]] == ["--extra-index-url https://x/simple"]
    assert _fork(c, parents, digest=plan["digest"]).status_code == 422
    for bad in ("--index-url x", "numpy==1", "torch @ https://x"):
        assert _fork(c, parents, reqs={"torch": bad}, digest=plan["digest"]).status_code == 422
    r = _fork(c, parents, reqs={"torch": "torch>=2.3"}, digest=plan["digest"])
    assert r.status_code == 200
    lines = (_root(settings, r.json()["id"]) / "requirements.txt").read_text().splitlines()
    assert lines.count("torch>=2.3") == 1 and "torch==2.5.1" not in lines
    assert sum(ln.lower() == "pillow" for ln in lines) == 1 and "# mine" not in lines
    # a linked requirements.txt counts as missing
    (_root(settings, b) / "requirements.txt").unlink()
    (tmp_path / "r.txt").write_text("evil==1\n")
    os.symlink(tmp_path / "r.txt", _root(settings, b) / "requirements.txt")
    plan = _plan(c, [P(b, [])]).json()
    assert not plan["parents"][0]["requirements"]
    r = _fork(c, [P(b, [])])
    assert (_root(settings, r.json()["id"]) / "requirements.txt").read_text() == ex.REQUIREMENTS


# ---- volumes -----------------------------------------------------------------------------------------------
def test_inherited_volumes_start_read_only_and_stay_inside_the_union(app_client, settings):
    c = app_client
    a, b = _exp(c, "A"), _exp(c, "B")
    v1 = c.post("/api/volumes", json={"name": "ckpts"}).json()["id"]
    v2 = c.post("/api/volumes", json={"name": "data"}).json()["id"]
    v3 = c.post("/api/volumes", json={"name": "other"}).json()["id"]
    gone = c.post("/api/volumes", json={"name": "gone"}).json()["id"]
    c.put(
        f"/api/experiments/{a}/volumes",
        json={"volumes": [{"volume_id": v1, "mode": "rw"}, {"volume_id": v2, "mode": "ro"}]},
    )
    c.put(
        f"/api/experiments/{b}/volumes",
        json={"volumes": [{"volume_id": v1, "mode": "ro"}, {"volume_id": gone, "mode": "ro"}]},
    )
    assert c.delete(f"/api/volumes/{gone}").status_code == 200  # archived: skipped
    parents = [P(a, []), P(b, [])]
    plan = _plan(c, parents).json()
    assert {v["volume_id"] for v in plan["volumes"]["items"]} == {v1, v2} and plan["volumes"][
        "conflicts"
    ] == [v1]
    r = _fork(c, parents)
    got = {v["volume_id"]: v["mode"] for v in c.get(f"/api/experiments/{r.json()['id']}").json()["volumes"]}
    assert got == {v1: "ro", v2: "ro"}
    assert _fork(c, parents, volumes=[{"volume_id": v3, "mode": "ro"}]).status_code == 422
    r = _fork(c, parents, volumes=[{"volume_id": v1, "mode": "rw"}])
    got = {v["volume_id"]: v["mode"] for v in c.get(f"/api/experiments/{r.json()['id']}").json()["volumes"]}
    assert got == {v1: "rw"}
    # archived between plan and create: 409 with the fresh plan
    plan = _plan(c, parents).json()
    c.delete(f"/api/volumes/{v2}")
    r = _fork(c, parents, digest=plan["digest"])
    assert r.status_code == 409 and r.json()["detail"]["plan"]["digest"] != plan["digest"]


# ---- notebooks ---------------------------------------------------------------------------------------------
def test_notebooks_keep_outputs_by_default_and_clear_them_on_request(app_client, settings):
    c = app_client
    a = _exp(c, "A")
    nbp = _put(settings, a, "train.ipynb", _nb([("print(1)", "1\n"), ("print(2)", "2\n")]))
    _put(settings, a, "deep/a/b/c/x.ipynb", _nb([("print(3)", "3\n")]))
    _put(settings, a, "broken.ipynb", "{not json")
    nbs._written[str(nbp)] = "parent-hash"
    kept = _fork(c, [P(a)])
    nb = json.loads((_root(settings, kept.json()["id"]) / "train.ipynb").read_text())
    assert ["".join(x["outputs"][0]["text"]) for x in nb["cells"]] == ["1\n", "2\n"]
    assert "paperpath" not in nb["metadata"] and all("paperpath" not in x["metadata"] for x in nb["cells"])
    assert [x["id"] for x in nb["cells"]] == ["cell0", "cell1"]
    plan = _plan(c, [P(a)], clear=True).json()
    why = {x["path"]: x["why"] for x in plan["notebooks"]["byte_cloned"]}
    assert set(why) == {"deep/a/b/c/x.ipynb", "broken.ipynb"}
    cleared = _fork(c, [P(a)], clear=True)
    croot = _root(settings, cleared.json()["id"])
    nb = json.loads((croot / "train.ipynb").read_text())
    assert all(x["outputs"] == [] and x["execution_count"] is None for x in nb["cells"])
    assert [x["id"] for x in nb["cells"]] == ["cell0", "cell1"]
    assert (croot / "deep/a/b/c/x.ipynb").read_bytes() == (
        _root(settings, a) / "deep/a/b/c/x.ipynb"
    ).read_bytes()
    assert (croot / "broken.ipynb").read_text() == "{not json"
    assert nbs._written[str(nbp)] == "parent-hash"  # the parent's entry is untouched
    assert (
        c.get(f"/api/experiments/{cleared.json()['id']}/notebook", params={"path": "train.ipynb"}).json()[
            "rev"
        ]
        >= 0
    )


# ---- provenance --------------------------------------------------------------------------------------------
def _src(c, e, path):
    return c.get(f"/api/experiments/{e}/entry", params={"path": path}).json()["entry"]["source"]


def _rows(settings, e):
    with _db(settings) as db:
        return dict(
            db.execute(
                "SELECT path, mtime_ns FROM experiment_file_sources WHERE experiment_id = ?", (e,)
            ).fetchall()
        )


def test_provenance_follows_changes_renames_and_deletes(app_client, settings):
    c = app_client
    a = _exp(c, "A")
    for rel in ("src/model.py", "src/old.py", "gone.py", "redo.py", "nb.ipynb", "nb2.ipynb", "keep.py"):
        _put(settings, a, rel, _nb([("x", "y")]).decode() if rel.endswith(".ipynb") else f"# {rel}\n")
    child = _fork(c, [P(a)]).json()["id"]
    root = _root(settings, child)
    s = _src(c, child, "src/model.py")
    assert s["experiment_id"] == a and s["path"] == "src/model.py" and not s["changed"] and s["available"]
    tree = c.get(f"/api/experiments/{child}/tree", params={"dir": "src"}).json()["entries"]
    assert all(x["source"]["experiment_id"] == a for x in tree)
    # mtime moved, bytes the same: unchanged, and the stored mtime follows
    os.utime(root / "keep.py", ns=(1_000_000_000, 1_000_000_000))
    assert not _src(c, child, "keep.py")["changed"] and _rows(settings, child)["keep.py"] == 1_000_000_000
    # edited: changed since fork
    assert (
        c.put(f"/api/experiments/{child}/file", json={"path": "src/model.py", "text": "edited\n"}).status_code
        == 200
    )
    assert _src(c, child, "src/model.py")["changed"]
    # rename (a plain file and a notebook) keeps provenance
    assert (
        c.post(
            f"/api/experiments/{child}/file/rename", json={"path": "src/model.py", "name": "net.py"}
        ).json()["path"]
        == "src/net.py"
    )
    assert _src(c, child, "src/net.py")["path"] == "src/model.py"
    assert (
        c.post(f"/api/experiments/{child}/file/rename", json={"path": "nb.ipynb", "name": "nb3"}).status_code
        == 200
    )
    assert _src(c, child, "nb3.ipynb")["path"] == "nb.ipynb"
    # a rename onto a path holding a stale row replaces that row
    with _db(settings) as db:
        db.execute(
            "INSERT INTO experiment_file_sources VALUES (?, 'src/x.py', ?, 'zzz.py', 'h', 1, 1, 'now')",
            (child, a),
        )
    assert (
        c.post(
            f"/api/experiments/{child}/file/rename", json={"path": "src/old.py", "name": "x.py"}
        ).status_code
        == 200
    )
    assert _src(c, child, "src/x.py")["path"] == "src/old.py"
    # both delete routes drop the row
    c.delete(f"/api/experiments/{child}/file", params={"path": "keep.py"})
    c.delete(f"/api/experiments/{child}/notebook", params={"path": "nb2.ipynb"})
    rows = _rows(settings, child)
    assert "keep.py" not in rows and "nb2.ipynb" not in rows
    # a listing that finds no file drops the row; a file made anew at a copied path isn't the copied file
    (root / "gone.py").unlink()
    c.get(f"/api/experiments/{child}/tree")
    assert "gone.py" not in _rows(settings, child)
    (root / "redo.py").unlink()
    c.put(f"/api/experiments/{child}/file", json={"path": "redo.py", "text": "new\n"})
    assert "redo.py" not in _rows(settings, child)
    # the source removed: still shown, not available
    c.delete(f"/api/experiments/{a}")
    s = _src(c, child, "src/net.py")
    assert s["deleted"] and not s["available"]


# ---- the graph ---------------------------------------------------------------------------------------------
def test_graph_edges_lineage_and_removed_parents(app_client, settings):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    lone = _exp(c, "Lone")
    b = _fork(c, [P(a)], title="B").json()["id"]
    cc = _fork(c, [P(b, [])], title="C").json()["id"]
    d = _fork(c, [P(a, []), P(cc, [])], title="D").json()["id"]
    with _db(settings) as db:
        edges = db.execute(
            "SELECT parent_id, position, files FROM experiment_parents WHERE child_id = ? ORDER BY position",
            (d,),
        ).fetchall()
    assert edges == [(a, 0, 0), (cc, 1, 0)]
    with _db(settings) as db:
        assert db.execute("SELECT files FROM experiment_parents WHERE child_id = ?", (b,)).fetchone()[0] == 2
    g = c.get(f"/api/experiments/{lone}").json()
    assert not g["in_graph"] and g["parents"] == [] and g["children"] == []
    ga = c.get(f"/api/experiments/{a}").json()
    assert ga["in_graph"] and {x["id"] for x in ga["children"]} == {b, d}
    lst = c.get("/api/experiments").json()
    assert next(x for x in lst["experiments"] if x["id"] == d)["parents"] == [a, cc]
    edges = lst["lineage"]["edges"]
    assert len(edges) == len({tuple(e) for e in edges}) == 4
    assert all("created_at" in n for n in lst["lineage"]["nodes"]) and lone not in {
        n["id"] for n in lst["lineage"]["nodes"]
    }
    # A (live) → B (removed) → C (live): B stays a node, A's page still has a graph
    c.delete(f"/api/experiments/{b}")
    assert (_root(settings, cc)).is_dir()
    gc = c.get(f"/api/experiments/{cc}").json()
    assert gc["parents"] == [{"id": b, "title": "B", "deleted": True, "files": 0}]
    nodes = {n["id"]: n for n in c.get("/api/experiments").json()["lineage"]["nodes"]}
    assert nodes[b]["deleted"] and c.get(f"/api/experiments/{a}").json()["in_graph"]
    # removed A → removed B → live C (and D gone): A and B are nodes while C lives, dropped once nothing below lives
    c.delete(f"/api/experiments/{d}")
    c.delete(f"/api/experiments/{a}")
    nodes = {n["id"] for n in c.get("/api/experiments").json()["lineage"]["nodes"]}
    assert {a, b, cc} <= nodes and d not in nodes
    c.delete(f"/api/experiments/{cc}")
    assert c.get("/api/experiments").json()["lineage"] == {"nodes": [], "edges": []}


# ---- failures leave nothing ------------------------------------------------------------------------------
def _nothing_left(c, settings, known: set[str]) -> None:
    assert _ids(c) == known and _staging_empty(settings)
    exps = Path(settings.home) / "experiments"
    with _db(settings) as db:
        rows = {r[0] for r in db.execute("SELECT id FROM experiments")}
    live_dirs = {p.name for p in exps.iterdir() if ".trash-" not in p.name}
    assert live_dirs <= rows


def test_a_copy_failing_midway_leaves_nothing(app_client, settings, monkeypatch):
    c = app_client
    a = _exp(c, "A")
    for i in range(5):
        _put(settings, a, f"f{i}.txt", str(i))
    known = _ids(c)
    real, n = vol.clone_file, {"i": 0}

    def flaky(src, dst, on_chunk=None):
        n["i"] += 1
        if n["i"] == 3:
            raise OSError(5, "Input/output error")
        return real(src, dst, on_chunk)

    monkeypatch.setattr(forks.vol, "clone_file", flaky)
    r = _fork(c, [P(a)])
    assert r.status_code == 500 and isinstance(r.json()["detail"], str)
    _nothing_left(c, settings, known)


def test_a_parent_removed_mid_way_answers_409_and_leaves_nothing(app_client, settings, monkeypatch):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    known = _ids(c)
    real = forks.record

    def removing(db, home, eid, staged):
        db.execute("UPDATE experiments SET deleted_at = 'now' WHERE id = ?", (a,))
        return real(db, home, eid, staged)

    monkeypatch.setattr(forks, "record", removing)
    r = _fork(c, [P(a)])
    assert r.status_code == 409 and r.json()["detail"]["removed"] == [a]
    _nothing_left(c, settings, known)


def test_a_failure_after_the_move_sets_the_folder_aside(app_client, settings, monkeypatch):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    known = _ids(c)
    real = forks.record
    seen = {}

    def failing(db, home, eid, staged):
        real(db, home, eid, staged)
        seen["eid"] = eid
        raise RuntimeError("commit failed")

    monkeypatch.setattr(forks, "record", failing)
    with pytest.raises(RuntimeError):
        _fork(c, [P(a)])
    exps = Path(settings.home) / "experiments"
    assert not (exps / seen["eid"]).exists()
    assert [p for p in exps.iterdir() if p.name.startswith(seen["eid"] + ".trash-")]
    _nothing_left(c, settings, known)


def test_volume_errors_keep_their_status_and_another_disk_is_refused(app_client, settings, monkeypatch):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    known = _ids(c)

    def full(home, nbytes):
        raise vol.VolumeError("Not enough free disk.", 409)

    monkeypatch.setattr(forks.vol, "can_clone", lambda home: False)
    monkeypatch.setattr(forks.vol, "_room_for", full)
    r = _fork(c, [P(a)])
    assert r.status_code == 409
    _nothing_left(c, settings, known)
    monkeypatch.undo()
    disks = iter(range(100))
    monkeypatch.setattr(forks, "_disk", lambda p: next(disks))
    r = _fork(c, [P(a)])
    assert r.status_code == 409 and "disk" in r.json()["detail"]
    _nothing_left(c, settings, known)


def test_a_changed_plan_answers_409_with_a_fresh_plan(app_client, settings, tmp_path):
    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    _put(settings, a, "y.py", "y")
    known = _ids(c)
    plan = _plan(c, [P(a)]).json()
    (_root(settings, a) / "y.py").unlink()
    r = _fork(c, [P(a)], digest=plan["digest"])
    assert (
        r.status_code == 409 and r.json()["detail"]["plan"]["totals"]["files"] == plan["totals"]["files"] - 1
    )
    assert _fork(c, [P(a)], digest="stale").status_code == 409
    # a source swapped for a link is never followed
    plan = _plan(c, [P(a)]).json()
    (tmp_path / "secret.py").write_text("secret")
    (_root(settings, a) / "x.py").unlink()
    os.symlink(tmp_path / "secret.py", _root(settings, a) / "x.py")
    assert _fork(c, [P(a)], digest=plan["digest"]).status_code == 409
    _nothing_left(c, settings, known)


def test_cancelling_mid_copy_leaves_nothing(app_client, settings, monkeypatch):
    import threading

    from paperpath.api import journal

    c = app_client
    a = _exp(c, "A")
    _put(settings, a, "x.py", "x")
    known = _ids(c)
    rt = c.app.app.state.runtime  # type: ignore[attr-defined]
    started, go = threading.Event(), threading.Event()
    real = forks.stage

    def slow(*args):
        started.set()
        go.wait(5)
        return real(*args)

    monkeypatch.setattr(forks, "stage", slow)
    digest = _plan(c, [P(a)]).json()["digest"]
    body = journal.NewExperiment(
        title="C",
        fork=journal.ForkIn(parents=[journal.ForkParent(experiment_id=a, include=[""])], digest=digest),
    )

    async def cancel() -> None:
        t = asyncio.ensure_future(journal._create_fork(rt, body, body.fork))
        while not started.is_set():
            await asyncio.sleep(0.01)
        t.cancel()
        go.set()
        with pytest.raises(asyncio.CancelledError):
            await t

    c.portal.call(cancel)  # type: ignore[union-attr]
    _nothing_left(c, settings, known)


def test_caps_refuse_with_the_numbers(app_client, settings, monkeypatch):
    c = app_client
    a = _exp(c, "A")
    for i in range(3):
        _put(settings, a, f"f{i}.txt", "x" * 10)
    monkeypatch.setattr(forks, "MAX_FILES", 2)
    assert _plan(c, [P(a)]).status_code == 422
    monkeypatch.setattr(forks, "MAX_FILES", 5000)
    monkeypatch.setattr(forks, "MAX_BYTES", 20)
    assert _plan(c, [P(a)]).status_code == 422
