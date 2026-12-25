"""§c.12 (docs/phases/M9c.md, unit): adding files to a volume. Versions are read-only on disk and clones of
them writable; the staged next version is the last one plus what was added; names the syncs would drop are
refused and reported; zips unzip safely; a replaced file is hashed again; Stop leaves nothing; the boot
sweep clears leftovers; read-write attaches and Remove wait for an add."""

from __future__ import annotations

import io
import os
import stat
import zipfile
from pathlib import Path

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
from paperpath.services import volume_add as add
from paperpath.services import volumes as vol


@pytest.fixture()
def c(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    vol.ADDS.clear()
    add.JOBS.clear()
    add.UPLOADS.clear()


def new(c, home, name="data", src=None):
    return vol.create(c, home, name, vol.prepare_tree(home, src))


def job() -> add._Job:
    return add._Job({"done": 0, "total": 10**12})


def files_of(tree: Path) -> dict[str, bytes]:
    return {p.relative_to(tree).as_posix(): p.read_bytes() for p in sorted(tree.rglob("*")) if p.is_file()}


def zip_bytes(
    entries: dict[str, bytes], links: dict[str, str] | None = None, encrypt_flag: bool = False
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(zipfile.ZipInfo(name), data)
        for name, target in (links or {}).items():
            zi = zipfile.ZipInfo(name)
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(zi, target)
    raw = bytearray(buf.getvalue())
    if encrypt_flag:  # mark every entry encrypted (the flag is what readers go by)
        for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            i = raw.find(sig)
            while i != -1:
                raw[i + off] |= 0x1
                i = raw.find(sig, i + 4)
    return bytes(raw)


# ---- read-only versions, writable clones ---------------------------------------------------------------
def test_versions_are_read_only_and_clones_of_them_are_writable(c, home, tmp_path):
    src = tmp_path / "s"
    (src / "d").mkdir(parents=True)
    (src / "d" / "x.bin").write_bytes(b"x")
    v = new(c, home, "w", src)
    v1 = vol.version_dir(home, v["id"], 1)
    with pytest.raises(PermissionError):
        (v1 / "d" / "x.bin").write_bytes(b"changed")
    with pytest.raises(PermissionError):
        (v1 / "new.txt").write_text("no")
    # a read-write run's clone (prepare_local) can be written all the way down
    lease = "run-0123456789ab"
    env = vol.prepare_local(
        home, lease, [{"volume_id": v["id"], "mode": "rw", "version_in": 1, "env_name": "PP_VOL_W"}]
    )
    w = Path(env["PP_VOL_W"])
    (w / "d" / "x.bin").write_bytes(b"run wrote")
    (w / "d" / "more.txt").write_text("ok")
    assert (v1 / "d" / "x.bin").read_bytes() == b"x"
    # and a version can still be pruned or the volume removed
    vol.remove(c, home, v["id"])
    assert not vol.vdir(home, v["id"]).exists()


def test_a_read_write_run_after_an_add_writes_its_clone_and_commits(c, home, tmp_path):
    v = new(c, home)
    pick = tmp_path / "pick"
    pick.mkdir()
    (pick / "a.txt").write_text("a")
    j = job()
    tree = add.stage(home, v["id"], 1, [pick / "a.txt"], [], "", False, j)
    vol.commit_version(c, home, v["id"], tree, vol.manifest(tree), note="Added from this Mac")
    lease = "run-abcdefabcdef"
    env = vol.prepare_local(
        home, lease, [{"volume_id": v["id"], "mode": "rw", "version_in": 2, "env_name": "E"}]
    )
    w = Path(env["E"])
    (w / "a.txt").write_text("rewritten by the run")
    vol.scrub(w)
    n = vol.commit_version(c, home, v["id"], w, vol.manifest(w), note="run end")
    assert n == 3 and (vol.version_dir(home, v["id"], 3) / "a.txt").read_text() == "rewritten by the run"
    assert (vol.version_dir(home, v["id"], 2) / "a.txt").read_text() == "a"


# ---- names ---------------------------------------------------------------------------------------------
def test_into_is_a_plain_folder_name_inside_the_volume():
    assert add.check_into("") == "" and add.check_into(" raw/kth/ ") == "raw/kth"
    for bad in ("../x", "/abs", "a/../b", "a/b/c/d", "a b", ".pp-partial", "./x"):
        with pytest.raises(vol.VolumeError):
            add.check_into(bad)


def test_names_the_remote_sync_would_drop_are_refused_and_reported(c, home, tmp_path):
    v = new(c, home)
    pick = tmp_path / "pick"
    (pick / "ok dir").mkdir(parents=True)
    (pick / "ok dir" / "clip 01.avi").write_bytes(b"v")  # spaces and non-ASCII are fine
    (pick / "ok dir" / "naïve.txt").write_text("n")
    (pick / "ok dir" / "bad\\name.txt").write_text("b")  # a backslash the sync would drop
    (pick / "ok dir" / ".DS_Store").write_text("finder")  # skipped, not refused
    item = add.describe(home, str(pick / "ok dir"))
    assert item["refused_count"] == 1 and "bad\\name.txt" in item["refused"][0]
    j = job()
    tree = add.stage(home, v["id"], 1, [pick / "ok dir"], [], "", False, j)
    got = files_of(tree)
    assert set(got) == {"ok dir/clip 01.avi", "ok dir/naïve.txt"}
    assert len(j.refused) == 1 and "bad\\name" in j.refused[0]


def test_sources_inside_paperpath_or_missing_are_refused(home, tmp_path):
    (home / "inside.txt").write_text("x")
    with pytest.raises(vol.VolumeError, match="PaperPath"):
        add.source(home, str(home / "inside.txt"))
    with pytest.raises(vol.VolumeError, match="isn't there"):
        add.source(home, str(tmp_path / "missing"))
    with pytest.raises(vol.VolumeError, match="full path"):
        add.source(home, "relative/path")
    # a picked symlink is followed to what it points at; one into PaperPath's folder is refused
    (tmp_path / "real.txt").write_text("r")
    (tmp_path / "link.txt").symlink_to(tmp_path / "real.txt")
    assert add.source(home, str(tmp_path / "link.txt")) == (tmp_path / "real.txt").resolve()
    (tmp_path / "sneaky").symlink_to(home)
    with pytest.raises(vol.VolumeError):
        add.source(home, str(tmp_path / "sneaky"))


# ---- staging the next version -------------------------------------------------------------------------
def test_the_next_version_is_the_last_one_plus_what_was_added_and_clashes_replace(c, home, tmp_path):
    src = tmp_path / "v1"
    src.mkdir()
    (src / "keep.txt").write_text("kept")
    (src / "labels.csv").write_text("old")
    v = new(c, home, "kth", src)
    pick = tmp_path / "pick"
    (pick / "clips").mkdir(parents=True)
    (pick / "clips" / "a.avi").write_bytes(b"A")
    (pick / "clips" / "link").symlink_to(src / "keep.txt")  # links in a picked folder are skipped
    (pick / "labels.csv").write_text("new")
    tree = add.stage(home, v["id"], 1, [pick / "clips", pick / "labels.csv"], [], "", False, job())
    assert files_of(tree) == {"keep.txt": b"kept", "labels.csv": b"new", "clips/a.avi": b"A"}
    n = vol.commit_version(c, home, v["id"], tree, vol.manifest(tree))
    assert (vol.version_dir(home, v["id"], 1) / "labels.csv").read_text() == "old"  # v1 untouched
    assert (vol.version_dir(home, v["id"], n) / "labels.csv").read_text() == "new"


def test_into_puts_everything_under_that_folder(c, home, tmp_path):
    v = new(c, home)
    (tmp_path / "f.txt").write_text("f")
    tree = add.stage(home, v["id"], 1, [tmp_path / "f.txt"], [], "raw/x", False, job())
    assert set(files_of(tree)) == {"raw/x/f.txt"}


def test_a_replaced_file_is_hashed_again_even_with_the_same_size_and_mtime(c, home, tmp_path):
    src = tmp_path / "v1"
    src.mkdir()
    (src / "w.bin").write_bytes(b"AAAA")
    v = new(c, home, "h", src)
    old = vol.read_manifest(home, v["id"], 1)
    pick = tmp_path / "pick"
    pick.mkdir()
    p = pick / "w.bin"
    p.write_bytes(b"BBBB")
    st = (vol.version_dir(home, v["id"], 1) / "w.bin").stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))  # same size, same mtime as the old one
    j = job()
    tree = add.stage(home, v["id"], 1, [p], [], "", False, j)
    prev = {**old, "files": [f for f in old["files"] if f["path"] not in j.added]}
    man = vol.manifest(tree, prev)
    new_sha = next(f["sha256"] for f in man["files"] if f["path"] == "w.bin")
    assert new_sha != old["files"][0]["sha256"]


def test_stop_leaves_no_version_and_no_staging(c, home, tmp_path):
    v = new(c, home)
    big = tmp_path / "pick"
    big.mkdir()
    for i in range(5):
        (big / f"{i}.bin").write_bytes(b"x" * 10)
    j = job()
    j.stop.set()
    with pytest.raises(add.Stopped):
        add.stage(home, v["id"], 1, [big], [], "", False, j)
    staging = vol.root(home) / ".staging"
    assert not staging.exists() or not any(staging.iterdir())
    assert vol.latest(c, v["id"]) == 1


# ---- unzip ------------------------------------------------------------------------------------------------
def test_unzip_skips_mac_litter_and_keeps_one_top_folder(c, home, tmp_path):
    v = new(c, home)
    z = tmp_path / "walking.zip"
    z.write_bytes(
        zip_bytes(
            {
                "walking/a.avi": b"a",
                "walking/b.avi": b"b",
                "__MACOSX/walking/._a.avi": b"x",
                "walking/.DS_Store": b"d",
            }
        )
    )
    tree = add.stage(home, v["id"], 1, [z], [], "", True, job())
    assert files_of(tree) == {"walking/a.avi": b"a", "walking/b.avi": b"b"}
    z2 = tmp_path / "loose.zip"
    z2.write_bytes(zip_bytes({"a.avi": b"a", "b.avi": b"b"}))
    tree2 = add.stage(home, v["id"], 1, [z2], [], "in", True, job())
    assert set(files_of(tree2)) == {"in/loose/a.avi", "in/loose/b.avi"}  # loose members get the zip's name
    tree3 = add.stage(home, v["id"], 1, [z2], [], "", False, job())
    assert set(files_of(tree3)) == {"loose.zip"}  # unzip off: the zip itself


def test_unzip_refuses_traversal_absolute_names_and_links(c, home, tmp_path):
    v = new(c, home)
    z = tmp_path / "evil.zip"
    z.write_bytes(
        zip_bytes(
            {"../escape.txt": b"e", "/etc/abs.txt": b"a", "ok/fine.txt": b"f"},
            links={"ok/link": "/etc/passwd"},
        )
    )
    j = job()
    tree = add.stage(home, v["id"], 1, [z], [], "", True, j)
    assert set(files_of(tree)) == {"evil/ok/fine.txt"}
    assert not (tmp_path / "escape.txt").exists() and not any(p.is_symlink() for p in tree.rglob("*"))
    assert len(j.refused) == 3


def test_unzip_counts_bytes_written_not_header_sizes(c, home, tmp_path, monkeypatch):
    v = new(c, home)
    z = tmp_path / "bomb.zip"
    with zipfile.ZipFile(z, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb/zeros.bin", b"\0" * (4 << 20))
    # lie in the header: the real stream is what counts
    monkeypatch.setattr(vol, "MAX_FILE", 1 << 20)
    with pytest.raises(vol.VolumeError, match="over"):
        add.stage(home, v["id"], 1, [z], [], "", True, job())
    staging = vol.root(home) / ".staging"
    assert not any(staging.iterdir())


def test_unzip_stops_before_filling_the_disk(c, home, tmp_path, monkeypatch):
    v = new(c, home)
    z = tmp_path / "big.zip"
    z.write_bytes(zip_bytes({"big/a.bin": b"a" * (3 << 20)}))
    real = add.shutil.disk_usage
    monkeypatch.setattr(
        add.shutil, "disk_usage", lambda p: real(p)._replace(free=vol.DISK_MARGIN + (1 << 20))
    )
    with pytest.raises(vol.VolumeError, match="fill the disk"):
        add.stage(home, v["id"], 1, [z], [], "", True, job())


def test_an_encrypted_zip_says_so(c, home, tmp_path):
    v = new(c, home)
    z = tmp_path / "locked.zip"
    z.write_bytes(zip_bytes({"a.txt": b"a"}, encrypt_flag=True))
    with pytest.raises(vol.VolumeError, match="password"):
        add.stage(home, v["id"], 1, [z], [], "", True, job())


# ---- one add at a time, and what waits for it ---------------------------------------------------------
def test_read_write_attach_and_remove_wait_for_an_add(c, home):
    v = new(c, home)
    vol.ADDS[str(vol.vdir(home, v["id"]))] = {"state": "running"}
    with pytest.raises(vol.VolumeError, match="being added"):
        vol.remove(c, home, v["id"])
    cont = {"volume_id": v["id"], "version": 1}  # Continue from attaches read-write
    with pytest.raises(vol.VolumeError, match="being added"):
        vol.attach(c, home, run_id="run-0123456789ab", eid="exp-none", continue_from=cont)
    assert vol.view(c, home, v["id"])["adding"]["state"] == "running"
    vol.ADDS[str(vol.vdir(home, v["id"]))] = {"state": "done"}
    vol.remove(c, home, v["id"])  # once it's finished, fine


def test_the_boot_sweep_clears_staging_and_trash_but_nothing_else(c, home, tmp_path):
    v = new(c, home)
    st = vol.root(home) / ".staging"
    left = st / "0123456789ab"
    (left / "d").mkdir(parents=True)
    (left / "d" / "f").write_text("x")
    vol.set_read_only(left, True)  # a half-made clone of a read-only version
    odd = st / "not-ours"
    odd.mkdir()
    tr = vol.root(home) / ".trash" / f"{v['id']}-v9-20260101T000000-abcdef"
    tr.mkdir(parents=True)
    assert vol.sweep(home) == 2
    assert not left.exists() and not tr.exists() and odd.exists()
    assert vol.version_dir(home, v["id"], 1).is_dir()


def test_open_folder_and_reveal_share_one_helper(c, home, monkeypatch, tmp_path):
    from paperpath.services import desktop

    log = tmp_path / "opened.log"
    monkeypatch.setenv("PAPERPATH_DEV", "1")
    monkeypatch.setenv("PAPERPATH_FAKE_OPEN", str(log))
    v = new(c, home)
    vol.reveal(c, home, v["id"])
    assert log.read_text().strip() == str(vol.version_dir(home, v["id"], 1))
    monkeypatch.setattr(desktop, "_fake", lambda name: "")
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    with pytest.raises(vol.VolumeError, match="Open it yourself"):
        vol.reveal(c, home, v["id"])
    with pytest.raises(ex.ExperimentError):
        ex.open_folder(home, "exp-missing00000")
