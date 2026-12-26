"""docs/phases/M9b.md §9b.13: how requirements.txt differs from what a live kernel has (`reqs_delta`), and
the lines a live install adds to requirements.txt (`add_requirements`)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from paperpath.runners import envs
from paperpath.services import experiments as ex
from paperpath.services import kernels

EID = "exp-aaaaaaaaaaaa"


@pytest.fixture
def world(tmp_path):
    folder = tmp_path / "experiments" / EID
    folder.mkdir(parents=True)
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE impl_envs (hash TEXT PRIMARY KEY, packages_json TEXT)")
    return tmp_path, folder, c


def started(world, reqs: str) -> dict:
    """A live session started from these requirements."""
    home, folder, c = world
    (folder / "requirements.txt").write_text(reqs)
    r = kernels.session_reqs(home, EID)
    h = envs.env_hash(r)
    c.execute("INSERT OR REPLACE INTO impl_envs VALUES (?, ?)", (h, json.dumps(r)))
    return {"status": "ready", "env_hash": h, "overlay_json": None}


def delta(world, s):
    home, _folder, c = world
    return kernels.reqs_delta(c, home, EID, s)


def test_adds_changes_and_removals_by_canonical_name(world):
    _home, folder, _c = world
    s = started(world, "numpy\nopencv-python\nruamel.yaml\n")
    assert delta(world, s) is None
    folder.joinpath("requirements.txt").write_text("numpy==1.26.4\nruamel_yaml\nscikit-image\n# a note\n\n")
    d = delta(world, s)
    assert d == {"add": ["scikit-image"], "change": ["numpy==1.26.4"], "remove": ["opencv-python"],
                 "installable": ["scikit-image"]}  # fmt: skip
    # ruamel_yaml is ruamel.yaml: another spelling is no change
    assert delta(world, {**s, "status": "ended"}) is None and delta(world, None) is None


def test_a_line_the_overlay_satisfies_is_there(world):
    _home, folder, _c = world
    s = started(world, "numpy\n")
    folder.joinpath("requirements.txt").write_text("numpy==1.26.4\nppzq-dep\n")
    ov = {"numpy": "numpy==1.26.4", "ppzq-dep": "ppzq-dep"}
    assert delta(world, {**s, "overlay_json": json.dumps(ov)}) is None
    ov2 = {"ppzq-dep": "ppzq-dep>=2"}  # another line for that name: still new
    assert delta(world, {**s, "overlay_json": json.dumps(ov2)})["add"] == ["ppzq-dep"]


def test_only_strict_lines_are_installable(world):
    _home, folder, _c = world
    s = started(world, "numpy\n")
    folder.joinpath("requirements.txt").write_text("numpy\nfoo; python_version < '3.13'\nbar[x]>=1\n")
    d = delta(world, s)
    assert d is not None and sorted(d["add"]) == ["bar[x]>=1", "foo; python_version < '3.13'"]
    assert d["installable"] == ["bar[x]>=1"]


def test_add_requirements_appends_replaces_and_keeps_the_rest(world):
    home, folder, _c = world
    f = folder / "requirements.txt"
    f.write_text("# my packages\nnumpy  # arrays\n\nPillow\n")
    assert ex.add_requirements(home, EID, ["ppzq-dep", "numpy==1.26.4", "pillow"]) == [
        "ppzq-dep",
        "numpy==1.26.4",
    ]  # pillow is Pillow
    assert f.read_text() == "# my packages\nnumpy==1.26.4\n\nPillow\nppzq-dep\n"
    assert ex.add_requirements(home, EID, ["ppzq-dep", "numpy==1.26.4"]) == []  # idempotent by name
    assert ex.add_requirements(home, EID, ["x @ https://e/x.whl", "-e .", "y; os_name == 'nt'"]) == []
    assert f.read_text().count("\n") == 5
    (folder / "requirements.txt").unlink()
    assert ex.add_requirements(home, EID, ["a.b"]) == ["a.b"]
    assert (folder / "requirements.txt").read_text() == "a.b\n"


def test_add_requirements_respects_the_size_limit(world, monkeypatch):
    home, folder, _c = world
    (folder / "requirements.txt").write_text("numpy\n")
    monkeypatch.setattr(ex, "MAX_FILE", 10)
    with pytest.raises(ex.ExperimentError):
        ex.add_requirements(home, EID, ["scikit-image"])
    assert (folder / "requirements.txt").read_text() == "numpy\n"


def test_a_result_is_believed_only_for_what_the_request_carried(world):
    home, folder, c = world
    (folder / "requirements.txt").write_text("numpy\n")
    c.execute("CREATE TABLE notebook_sessions (id TEXT PRIMARY KEY, overlay_json TEXT)")
    c.execute("INSERT INTO notebook_sessions VALUES ('nbs-000000000001', NULL)")
    payload = {"v": 1, "save": True, "items": [
        {"req": "ppzq-dep", "name": "ppzq-dep", "status": "installed", "version": "1.0"},
        {"req": "evil-pkg", "name": "evil-pkg", "status": "installed", "version": "6.6"},  # not asked for
        {"req": "x @ https://e/x.whl", "status": "installed"},  # not a requirement line
        {"req": "ppzq-nope", "status": "failed", "message": "not found"},
        {"req": "numpy==1.26.4", "status": "restart", "version": "1.26.4", "loaded": "2.1.3"},
    ]}  # fmt: skip
    res, added = kernels.apply_install(
        c, home, EID, "nbs-000000000001", payload, ["ppzq-dep", "ppzq-nope", "numpy==1.26.4"]
    )
    assert res is not None and [it["req"] for it in res["items"]] == [
        "ppzq-dep",
        "ppzq-nope",
        "numpy==1.26.4",
    ]
    assert added == ["numpy==1.26.4", "ppzq-dep"] or sorted(added) == ["numpy==1.26.4", "ppzq-dep"]
    assert (folder / "requirements.txt").read_text() == "numpy==1.26.4\nppzq-dep\n"
    (ov,) = c.execute("SELECT overlay_json FROM notebook_sessions").fetchone()
    assert json.loads(ov) == {"ppzq-dep": "ppzq-dep", "numpy": "numpy==1.26.4"}
    # nonsense from the kernel is ignored
    assert kernels.apply_install(c, home, EID, "nbs-000000000001", {"v": 2}, ["ppzq-dep"]) == (None, [])
    assert kernels.apply_install(c, home, EID, "nbs-000000000001", "junk", ["ppzq-dep"]) == (None, [])
    # --no-save: recorded as in the overlay, the file untouched
    res, added = kernels.apply_install(c, home, EID, "nbs-000000000001",
                                       {"v": 1, "save": False, "items": [{"req": "ppzq-tool", "status": "installed"}]},
                                       ["ppzq-tool"])  # fmt: skip
    assert added == [] and "ppzq-tool" not in (folder / "requirements.txt").read_text()
    assert "ppzq-tool" in json.loads(c.execute("SELECT overlay_json FROM notebook_sessions").fetchone()[0])
    toks = kernels.cell_reqs("%pip install 'numpy==1.26.4' ppzq-dep -q\n!pip3 install x")
    assert {"numpy==1.26.4", "ppzq-dep", "x"} <= set(toks) and "-q" not in toks
