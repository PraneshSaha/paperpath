"""The experiment workspace's files (docs/phases/M9a.md §9.11): the pane's folder listing, the one path check,
text and image reads, which paths a run's copy holds, and a volume version's tree from its manifest."""

from __future__ import annotations

import os

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import exp_files as xf
from paperpath.services import experiments as ex
from paperpath.services import volumes as vol


@pytest.fixture()
def db(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture()
def eid(db, tmp_path):
    return ex.create(db, tmp_path, title="Smaller pooling grid")


def put(home, eid, rel, data: bytes | str):
    p = ex.folder(home, eid) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


def names(listing):
    return [e["name"] for e in listing["entries"]]


def test_a_folder_lists_folders_first_and_skips_dot_names_caches_and_links(tmp_path, eid):
    put(tmp_path, eid, "src/model.py", "m")
    put(tmp_path, eid, "outputs/loss.png", b"\x89PNG")
    put(tmp_path, eid, ".secret", "s")
    put(tmp_path, eid, "__pycache__/x.pyc", b"\x00")
    os.symlink("/etc", ex.folder(tmp_path, eid) / "etc-link")
    t = xf.exp_tree(tmp_path, eid)
    got = names(t)
    assert got.index("outputs") < got.index("main.py") and got.index("src") < got.index("main.py")
    assert ".secret" not in got and "__pycache__" not in got and "etc-link" not in got
    assert t["root"] == str(ex.folder(tmp_path, eid))
    sub = xf.exp_tree(tmp_path, eid, "src")
    assert names(sub) == ["model.py"] and sub["entries"][0]["path"] == "src/model.py"


def test_run_written_folders_are_read_only_and_not_renamable(tmp_path, eid):
    put(tmp_path, eid, "runs/r1/outputs/metrics.json", "{}")
    e = xf.exp_tree(tmp_path, eid, "runs/r1/outputs")["entries"][0]
    assert e["read_only"] and not e["editable"] and not e["renamable"] and e["kind"] == "text"
    main = next(x for x in xf.exp_tree(tmp_path, eid)["entries"] if x["name"] == "main.py")
    assert main["editable"] and not main["read_only"] and not main["renamable"]  # PaperPath reads it by name


@pytest.mark.parametrize(
    "bad", ["../x", "a/../b", ".git/config", "src/.hidden", "__pycache__/x", "/etc/passwd", "a//b", "a\\b"]
)
def test_the_one_check_refuses_traversal_dot_parts_and_caches(tmp_path, eid, bad):
    with pytest.raises(ex.ExperimentError):
        xf.exp_file(tmp_path, eid, bad)
    with pytest.raises(ex.ExperimentError):
        xf.exp_tree(tmp_path, eid, bad)


def test_a_link_or_a_file_under_a_linked_folder_is_never_read(tmp_path, eid):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    os.symlink(outside, ex.folder(tmp_path, eid) / "link.txt")
    os.symlink(tmp_path, ex.folder(tmp_path, eid) / "dirlink")
    for rel in ("link.txt", "dirlink/outside.txt"):
        with pytest.raises(ex.ExperimentError):
            xf.exp_file(tmp_path, eid, rel)


def test_a_folder_is_not_a_file_and_a_missing_path_is_404(tmp_path, eid):
    put(tmp_path, eid, "src/a.py", "a")
    with pytest.raises(ex.ExperimentError) as e:
        xf.exp_file(tmp_path, eid, "src")
    assert e.value.status == 404
    with pytest.raises(ex.ExperimentError) as e:
        xf.exp_file(tmp_path, eid, "nope.py")
    assert e.value.status == 404


def test_text_is_strict_utf8_without_nuls_and_capped(tmp_path, eid):
    assert xf.read_text(put(tmp_path, eid, "a.log", "héllo\n"), ex.ExperimentError) == "héllo\n"
    for rel, data in (("b.bin", b"abc\x00def"), ("c.txt", b"\xff\xfe broken")):
        with pytest.raises(ex.ExperimentError) as e:
            xf.read_text(put(tmp_path, eid, rel, data), ex.ExperimentError)
        assert e.value.status == 415
    with pytest.raises(ex.ExperimentError) as e:
        xf.read_text(put(tmp_path, eid, "big.txt", "x" * (ex.MAX_FILE + 1)), ex.ExperimentError)
    assert e.value.status == 413


def test_images_only_by_their_suffix(tmp_path, eid):
    data, media = xf.read_image(put(tmp_path, eid, "outputs/loss.png", b"\x89PNG..."), ex.ExperimentError)
    assert media == "image/png" and data.startswith(b"\x89PNG")
    with pytest.raises(ex.ExperimentError) as e:
        xf.read_image(put(tmp_path, eid, "plot.svg", "<svg/>"), ex.ExperimentError)  # never shown as an image
    assert e.value.status == 415


def test_pages_have_an_offset_so_every_entry_can_be_reached(tmp_path, eid):
    for i in range(7):
        put(tmp_path, eid, f"data/f{i}.csv", "1")
    p1 = xf.exp_tree(tmp_path, eid, "data", 0, 3)
    p3 = xf.exp_tree(tmp_path, eid, "data", 6, 3)
    assert len(p1["entries"]) == 3 and p1["more"] == 4 and p1["total"] == 7
    assert names(p3) == ["f6.csv"] and p3["more"] == 0
    assert set(names(p1)) | set(names(xf.exp_tree(tmp_path, eid, "data", 3, 3))) | set(names(p3)) == {
        f"f{i}.csv" for i in range(7)
    }


def test_which_paths_a_runs_copy_holds(tmp_path, eid):
    put(tmp_path, eid, "src/model.py", "m")
    put(tmp_path, eid, "outputs/r.txt", "r")
    put(tmp_path, eid, "big.ipynb", "{" + " " * (ex.MAX_SNAPSHOT_NOTEBOOK + 1) + "}")
    put(tmp_path, eid, "small.ipynb", "{}")
    snap = {e["path"]: e["in_snapshot"] for e in xf.exp_tree(tmp_path, eid)["entries"]}
    assert snap["src"] and snap["main.py"] and snap["small.ipynb"]
    assert not snap["outputs"] and not snap["big.ipynb"]
    assert not xf.exp_tree(tmp_path, eid, "outputs")["entries"][0]["in_snapshot"]
    # the same rule as the copy itself
    dst = tmp_path / "copy"
    ex.snapshot(ex.folder(tmp_path, eid), dst)
    assert (
        (dst / "small.ipynb").exists() and not (dst / "big.ipynb").exists() and not (dst / "outputs").exists()
    )


def test_a_live_kernel_shows_on_its_notebook_row(tmp_path, eid):
    put(tmp_path, eid, "a.ipynb", "{}")
    rows = {e["path"]: e for e in xf.exp_tree(tmp_path, eid, live={"a.ipynb"})["entries"]}
    assert rows["a.ipynb"]["kernel_live"] and rows["a.ipynb"]["kind"] == "notebook"
    assert not rows["main.py"]["kernel_live"]


# ---- a volume's version ---------------------------------------------------------------------------------
@pytest.fixture()
def vid(db, tmp_path):
    src = tmp_path / "src"
    (src / "walking").mkdir(parents=True)
    for i in range(3):
        (src / "walking" / f"p{i}.avi").write_bytes(b"\x00\x01" * (i + 1))
    (src / "labels.csv").write_text("clip,person\np0,1\n")
    (src / "walking" / "notes.txt").write_text("ok")
    staged = vol.prepare_tree(tmp_path, src)
    return vol.create(db, tmp_path, "kth-walking", staged)["id"]


def test_a_versions_tree_comes_from_its_manifest(db, tmp_path, vid):
    t = xf.vol_tree(db, tmp_path, vid)
    assert names(t) == ["walking", "labels.csv"] and t["n"] == 1 and t["env_name"] == "PP_VOL_KTH_WALKING"
    assert t["root"] == str(vol.version_dir(tmp_path, vid, 1))
    w = xf.vol_tree(db, tmp_path, vid, "walking")
    assert names(w) == ["notes.txt", "p0.avi", "p1.avi", "p2.avi"]
    assert all(e["read_only"] and not e["renamable"] for e in w["entries"])
    assert t["entries"][0]["files"] == 4
    with pytest.raises(vol.VolumeError):
        xf.vol_tree(db, tmp_path, vid, "nope")


def test_the_versions_index_is_built_once(db, tmp_path, vid, monkeypatch):
    xf._index.cache_clear()
    calls = []
    real = vol.read_manifest
    monkeypatch.setattr(vol, "read_manifest", lambda *a: (calls.append(a), real(*a))[1])
    xf.vol_tree(db, tmp_path, vid)
    xf.vol_tree(db, tmp_path, vid, "walking")
    xf.vol_entry(db, tmp_path, vid, "labels.csv")
    assert len(calls) == 1


def test_a_versions_file_is_read_only_when_its_manifest_lists_it(db, tmp_path, vid):
    p = xf.vol_file(db, tmp_path, vid, "labels.csv", 1)
    assert xf.read_text(p, vol.VolumeError).startswith("clip,person")
    with pytest.raises(vol.VolumeError) as e:
        xf.read_text(xf.vol_file(db, tmp_path, vid, "walking/p0.avi", 1), vol.VolumeError)
    assert e.value.status == 415
    for bad in ("../x", "walking/../labels.csv", "missing.csv", ".hidden"):
        with pytest.raises(vol.VolumeError):
            xf.vol_file(db, tmp_path, vid, bad, 1)
    with pytest.raises(vol.VolumeError) as e:
        xf.vol_file(db, tmp_path, vid, "labels.csv", 9)
    assert e.value.status == 404


def test_a_volume_entry_tells_a_folder_from_a_file(db, tmp_path, vid):
    assert xf.vol_entry(db, tmp_path, vid, "walking")["entry"]["kind"] == "dir"
    f = xf.vol_entry(db, tmp_path, vid, "walking/p1.avi")["entry"]
    assert f["kind"] == "other" and f["size"] == 4
