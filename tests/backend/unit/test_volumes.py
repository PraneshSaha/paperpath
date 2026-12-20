"""M9c-1 (docs/phases/M9c.md §c.10, unit): names, manifests, clone versions that in-place writes can't
corrupt, pruning that keeps pinned and in-use versions, read-only clones, checkpoints for Continue from,
one writer per volume, and deletion confined to the trash."""

from __future__ import annotations

import sqlite3
import time

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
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


def new(c, home, name="ckpts", src=None):
    return vol.create(c, home, name, vol.prepare_tree(home, src))


def test_names_and_env_names():
    assert vol.env_name("gridpool-ckpts") == "PP_VOL_GRIDPOOL_CKPTS"
    for bad in ("", "Ckpts", "1abc", "a b", "a/b", "../x", "a" * 41):
        with pytest.raises(vol.VolumeError):
            vol.check_name(bad)
    for bad in ("vol-xyz", "../vol-0123456789ab", "vol-0123456789ab/.."):
        with pytest.raises(vol.VolumeError):
            vol.check_id(bad)


def test_name_and_env_name_are_unique_among_live_volumes(c, home):
    v = new(c, home, "a-b")
    with pytest.raises(vol.VolumeError, match="exists"):
        new(c, home, "a-b")
    vol.remove(c, home, v["id"])
    assert new(c, home, "a-b")["id"] != v["id"]  # archived names are free again


def test_manifest_skips_symlinks_and_rehashes_only_changed_files(tmp_path):
    t = tmp_path / "t"
    (t / "d").mkdir(parents=True)
    (t / "d" / "a.bin").write_bytes(b"aaa")
    (t / "b.txt").write_text("b")
    (t / "link").symlink_to(t / "b.txt")
    m = vol.manifest(t)
    assert [f["path"] for f in m["files"]] == ["b.txt", "d/a.bin"] and m["bytes"] == 4
    fake = {"files": [{**f, "sha256": "kept"} if f["path"] == "b.txt" else f for f in m["files"]]}
    m2 = vol.manifest(t, fake)  # unchanged size and mtime: the old hash is reused
    assert next(f for f in m2["files"] if f["path"] == "b.txt")["sha256"] == "kept"
    time.sleep(0.01)
    (t / "b.txt").write_text("B")
    m3 = vol.manifest(t, fake)
    assert next(f for f in m3["files"] if f["path"] == "b.txt")["sha256"] != "kept"


def test_a_clone_overwritten_in_place_leaves_the_version_byte_identical(c, home, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "model.pt").write_bytes(b"v1" * 1000)
    (src / "evil").symlink_to("/etc/hosts")
    v = new(c, home, "w", src)
    v1 = vol.version_dir(home, v["id"], 1)
    assert not (v1 / "evil").exists() and not (v1 / "evil").is_symlink()  # symlinks never enter a volume
    work = vol.work_dir(home, v["id"], "run-0123456789ab")
    vol.clone_tree(home, v1, work)
    with (work / "model.pt").open("r+b") as f:  # an in-place write, the way torch.save over a file does
        f.write(b"XX")
    assert (v1 / "model.pt").read_bytes() == b"v1" * 1000


def test_read_only_clone_refuses_writes_and_can_still_be_dropped(home, tmp_path):
    src = tmp_path / "s"
    (src / "d").mkdir(parents=True)
    (src / "d" / "x").write_text("x")
    w = home / "volumes" / "vol-0123456789ab" / "work" / "run-0123456789ab"
    vol.clone_tree(home, src, w)
    vol.set_read_only(w, True)
    with pytest.raises(PermissionError):
        (w / "d" / "x").write_text("y")
    with pytest.raises(PermissionError):
        (w / "d" / "new").write_text("y")
    vol.discard(home, w, "vol-0123456789ab-work-run-0123456789ab")
    assert not w.exists()


def test_pruning_keeps_the_newest_pinned_and_in_use_versions(c, home):
    v = new(c, home, "p")
    vid = v["id"]
    for _ in range(5):  # v2..v6
        vol.commit_version(c, home, vid, *vol.prepare_tree(home, None))
    c.execute("UPDATE volume_versions SET pinned = 1 WHERE volume_id = ? AND n = 2", (vid,))
    eid = ex.create(c, home, title="E")
    c.execute("INSERT INTO impl_runs(id, kind, status, runner_id, experiment_id, created_at) VALUES ('run-0123456789ab','command','running','local',?, 'x')", (eid,))  # fmt: skip
    c.execute(
        "INSERT INTO volume_attachments(id, run_id, volume_id, mount_name, mode, version_in, created_at) "
        "VALUES ('va-1','run-0123456789ab',?,'p','rw',3,'x')",
        (vid,),
    )
    dropped = vol.prune(c, home, vid)  # keep 3: v6 v5 v4; v2 pinned; v3 a live run started from it
    assert dropped == [1]
    assert not vol.version_dir(home, vid, 1).exists() and vol.version_dir(home, vid, 3).is_dir()
    assert not any((home / "volumes" / ".trash").iterdir())  # the trash entry was removed after the move


def test_one_writer_per_volume_and_readers_alongside(c, home):
    v = new(c, home, "w1")
    eid = ex.create(c, home, title="E")
    for rid in ("run-000000000001", "run-000000000002", "run-000000000003"):
        c.execute("INSERT INTO impl_runs(id, kind, status, runner_id, experiment_id, created_at) VALUES (?,'command','running','local',?,'x')", (rid, eid))  # fmt: skip
    vol.set_experiment_volumes(c, eid, [{"volume_id": v["id"], "mode": "rw"}])
    a = vol.attach(c, home, run_id="run-000000000001", eid=eid)
    assert a[0]["mode"] == "rw" and a[0]["version_in"] == 1
    with pytest.raises(vol.VolumeError, match="being written"):
        vol.attach(c, home, run_id="run-000000000002", eid=eid)
    vol.set_experiment_volumes(c, eid, [{"volume_id": v["id"], "mode": "ro"}])
    assert vol.attach(c, home, run_id="run-000000000003", eid=eid)[0]["mode"] == "ro"
    with pytest.raises(vol.VolumeError, match="attached"):
        vol.remove(c, home, v["id"])


def test_continue_from_picks_the_newest_complete_checkpoint():
    def f(path, t):
        return {"path": path, "size": 1, "mtime_ns": t, "sha256": "x"}

    m = {"files": [f("ckpt/epoch1.pt", 1), f("ckpt/epoch2.pt", 2), f("ckpt/epoch3.pt.tmp", 9),
                   f("checkpoint-4/model.safetensors", 8),  # torn: no .complete
                   f("notes.txt", 10)]}  # fmt: skip
    assert vol.find_checkpoint(m) == "ckpt/epoch2.pt"
    m["files"] += [f("checkpoint-3/model.safetensors", 3), f("checkpoint-3/.complete", 4)]
    assert vol.find_checkpoint(m) == "checkpoint-3"
    assert vol.find_checkpoint(m, "*.txt") == "notes.txt"
    assert vol.find_checkpoint({"files": []}) is None


def test_deleting_is_confined_to_named_trash_entries(home, tmp_path):
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "f").write_text("keep")
    with pytest.raises(vol.VolumeError, match="Refusing"):
        vol._purge(home, outside)
    bad = home / "volumes" / ".trash" / "something-else"
    bad.mkdir(parents=True)
    with pytest.raises(vol.VolumeError, match="Refusing"):
        vol._purge(home, bad)
    with pytest.raises(vol.VolumeError, match="Refusing"):
        vol.discard_staging(home, outside)
    assert (outside / "f").read_text() == "keep" and bad.is_dir()


def test_quota_warns_but_never_refuses(c, home, monkeypatch):
    v = new(c, home, "q")
    eid = ex.create(c, home, title="E")
    monkeypatch.setattr(vol, "QUOTA_BYTES", -1)
    out = vol.set_experiment_volumes(c, eid, [{"volume_id": v["id"], "mode": "ro"}])
    assert out["warning"] and out["volumes"][0]["name"] == "q"


def test_bad_attachments_are_refused(c, home):
    eid = ex.create(c, home, title="E")
    with pytest.raises(vol.VolumeError):
        vol.set_experiment_volumes(c, eid, [{"volume_id": "vol-000000000000", "mode": "rw"}])
    v = new(c, home, "m")
    with pytest.raises(vol.VolumeError):
        vol.set_experiment_volumes(c, eid, [{"volume_id": v["id"], "mode": "rx"}])
    with pytest.raises(sqlite3.IntegrityError):  # the schema's own check: a run or a session, not both
        c.execute(
            "INSERT INTO volume_attachments(id, volume_id, mount_name, mode, version_in, created_at) VALUES ('va-x',?,'m','ro',1,'x')",
            (v["id"],),
        )


def test_a_hostile_listing_from_a_host_is_dropped(tmp_path):
    from paperpath.services import volume_sync as vs

    for bad in ("../x", "/etc/passwd", "a/../../b", "a\nb", "", "./a", "a\\b", None, 3):
        assert vs.safe_rel(bad) is None, bad
    assert vs.safe_rel("ckpt/epoch1.pt") == "ckpt/epoch1.pt"
    root = tmp_path / "staging"
    (root / "d").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (root / "d" / "up").symlink_to(tmp_path / "outside")
    with pytest.raises(vol.VolumeError):
        vs.inside(root, "d/up/x")  # through a link: still refused
    assert vs.inside(root, "d/f") == (root / "d" / "f").resolve()
