"""Renaming experiment files and notebooks (docs/phases/M9b.md §9b.11): the rules on names, collisions and
suffixes, the files PaperPath reads by name, and a notebook's sessions following it."""

from __future__ import annotations

import os

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
from paperpath.services import kernels
from paperpath.services import notebooks as nbs


@pytest.fixture()
def db(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture()
def eid(db, tmp_path):
    return ex.create(db, tmp_path, title="Smaller pooling grid")


def rename(home, eid, rel, name):
    src, dst, new = ex.plan_rename(home, eid, rel, name)
    if new != rel:
        ex.apply_rename(src, dst)
    return new


def names(home, eid):
    return {f["path"] for f in ex.files(home, eid)}


def add_session(db, eid, rel, sid, status):
    db.execute(
        "INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, "
        "idle_timeout_s, started_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, eid, rel, "local", "local", status, "h", 1800, "2026-12-25T10:00:00+00:00"),
    )


def test_a_plain_file_is_renamed_in_its_folder(tmp_path, eid):
    ex.write_file(tmp_path, eid, "lib/utils.py", "x = 1\n")
    assert rename(tmp_path, eid, "lib/utils.py", "helpers.py") == "lib/helpers.py"
    assert "lib/helpers.py" in names(tmp_path, eid) and "lib/utils.py" not in names(tmp_path, eid)
    assert (ex.folder(tmp_path, eid) / "lib/helpers.py").read_text() == "x = 1\n"


def test_an_editable_file_may_change_to_another_editable_suffix_only(tmp_path, eid):
    ex.write_file(tmp_path, eid, "notes.txt", "n")
    assert rename(tmp_path, eid, "notes.txt", "notes.md") == "notes.md"
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "notes.md", "notes.exe")


def test_a_non_editable_file_keeps_its_suffix(tmp_path, eid):
    (ex.folder(tmp_path, eid) / "weights.bin").write_bytes(b"\0" * 10)
    assert rename(tmp_path, eid, "weights.bin", "best.bin") == "best.bin"
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "best.bin", "best.py")


def test_a_notebook_keeps_ipynb_added_when_missing(tmp_path, eid):
    rel = nbs.create(tmp_path, eid)
    assert rename(tmp_path, eid, rel, "explore") == "explore.ipynb"
    assert rename(tmp_path, eid, "explore.ipynb", "explore.py").endswith(".ipynb")  # it stays a notebook


@pytest.mark.parametrize("bad", ["", "  ", "sub/x.py", "..", "a b.py", ".hidden.py", "x\\y.py"])
def test_bad_names_are_refused_and_nothing_moves(tmp_path, eid, bad):
    ex.write_file(tmp_path, eid, "utils.py", "")
    before = names(tmp_path, eid)
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "utils.py", bad)
    assert names(tmp_path, eid) == before


def test_a_name_that_exists_is_refused_without_overwriting(tmp_path, eid):
    ex.write_file(tmp_path, eid, "a.py", "A")
    ex.write_file(tmp_path, eid, "b.py", "B")
    with pytest.raises(ex.ExperimentError) as e:
        rename(tmp_path, eid, "a.py", "b.py")
    assert e.value.status == 409
    root = ex.folder(tmp_path, eid)
    assert (root / "b.py").read_text() == "B" and (root / "a.py").read_text() == "A"


def test_a_case_only_rename_works(tmp_path, eid):
    ex.write_file(tmp_path, eid, "model.py", "m")
    assert rename(tmp_path, eid, "model.py", "Model.py") == "Model.py"
    assert "Model.py" in names(tmp_path, eid) and "model.py" not in names(tmp_path, eid)


def test_the_same_name_changes_nothing(tmp_path, eid):
    ex.write_file(tmp_path, eid, "a.py", "A")
    assert rename(tmp_path, eid, "a.py", "a.py") == "a.py"


@pytest.mark.parametrize("fixed", ex.FIXED)
def test_files_paperpath_reads_by_name_are_never_renamed(tmp_path, eid, fixed):
    assert fixed in names(tmp_path, eid)
    assert not next(f for f in ex.files(tmp_path, eid) if f["path"] == fixed)["renamable"]
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, fixed, "other.txt" if fixed.endswith(".txt") else "other.py")


def test_nothing_is_renamed_onto_a_name_paperpath_reads(tmp_path, eid):
    (ex.folder(tmp_path, eid) / "main.py").unlink()
    ex.write_file(tmp_path, eid, "train.py", "")
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "train.py", "main.py")


def test_unlisted_and_run_folders_are_refused(tmp_path, eid):
    runs = ex.folder(tmp_path, eid) / "runs" / "r1"
    runs.mkdir(parents=True)
    (runs / "log.txt").write_text("x")
    with pytest.raises(ex.ExperimentError) as e:
        rename(tmp_path, eid, "runs/r1/log.txt", "other.txt")
    assert e.value.status == 404
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "nope.py", "x.py")


def test_a_file_too_deep_or_oddly_named_is_listed_but_not_renamable(tmp_path, eid):
    deep = ex.folder(tmp_path, eid) / "a" / "b" / "c"
    deep.mkdir(parents=True)
    (deep / "x.py").write_text("")
    (ex.folder(tmp_path, eid) / "odd name.py").write_text("")
    by = {f["path"]: f for f in ex.files(tmp_path, eid)}
    assert not by["a/b/c/x.py"]["renamable"] and not by["odd name.py"]["renamable"]
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "odd name.py", "odd.py")


def test_a_link_is_never_renamed(tmp_path, eid):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, ex.folder(tmp_path, eid) / "linked")
    (outside / "x.py").write_text("")
    with pytest.raises(ex.ExperimentError):
        rename(tmp_path, eid, "linked/x.py", "y.py")


def test_a_notebooks_sessions_follow_it_and_its_written_mark_moves(db, tmp_path, eid):
    rel = nbs.create(tmp_path, eid)
    add_session(db, eid, rel, "nbs-000000000001", "ended")
    old_key = str(nbs.path(tmp_path, eid, rel))
    assert old_key in nbs._written
    new = kernels.rename_notebook(db, tmp_path, eid, rel, "explore")
    assert new == "explore.ipynb"
    assert kernels.latest(db, eid, new)["id"] == "nbs-000000000001" and kernels.latest(db, eid, rel) is None
    assert old_key not in nbs._written and str(nbs.path(tmp_path, eid, new)) in nbs._written
    assert not nbs.view(tmp_path, eid, new)["external"]  # not "changed outside PaperPath"


def test_a_notebook_with_a_live_kernel_is_not_renamed(db, tmp_path, eid):
    rel = nbs.create(tmp_path, eid)
    add_session(db, eid, rel, "nbs-000000000002", "ready")
    with pytest.raises(ex.ExperimentError) as e:
        kernels.rename_notebook(db, tmp_path, eid, rel, "explore")
    assert e.value.status == 409
    assert rel in names(tmp_path, eid) and kernels.live(db, eid, rel)
    assert kernels.live_notebooks(db, eid) == {rel}


def test_a_failed_move_leaves_the_sessions_where_they_were(db, tmp_path, eid, monkeypatch):
    rel = nbs.create(tmp_path, eid)
    add_session(db, eid, rel, "nbs-000000000003", "ended")
    db.execute("BEGIN")

    def boom(src, dst):
        raise OSError("disk")

    monkeypatch.setattr(ex, "apply_rename", boom)
    with pytest.raises(OSError):
        kernels.rename_notebook(db, tmp_path, eid, rel, "explore")
    db.execute("ROLLBACK")  # what the app's write() does on an error
    assert kernels.latest(db, eid, rel)["id"] == "nbs-000000000003" and rel in names(tmp_path, eid)
