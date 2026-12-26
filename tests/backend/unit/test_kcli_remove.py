"""`_pp_kcli remove` (an ended SSH session's folder on its host): it deletes only `<kernels>/<session id>`,
refusing anything else, and never follows a link out of that folder."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from paperpath.runners import _pp_kcli as kcli

SID = "nbs-0123456789ab"


def make(tmp_path: Path) -> tuple[Path, Path]:
    kernels = tmp_path / "runner" / "kernels"
    k = kernels / SID / "work" / "outputs"
    k.mkdir(parents=True)
    (k / "r.txt").write_text("result")
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    return kernels, outside


def test_removes_the_session_folder_and_only_it(tmp_path):
    kernels, outside = make(tmp_path)
    other = kernels / "nbs-ffffffffffff"
    other.mkdir()
    (kernels / SID / "work" / "volumes").symlink_to(outside)  # a link inside is removed, not followed
    assert kcli.remove(str(kernels), SID) == "removed"
    assert not (kernels / SID).exists()
    assert other.is_dir() and (outside / "keep.txt").read_text() == "keep"
    assert kcli.remove(str(kernels), SID) == "gone"


@pytest.mark.parametrize(
    "sid", ["", "..", "nbs-0123", "nbs-0123456789AB", "nbs-0123456789ab/..", "../kernels", "*"]
)
def test_refuses_anything_but_a_session_id(tmp_path, sid):
    kernels, _ = make(tmp_path)
    with pytest.raises(ValueError):
        kcli.remove(str(kernels), sid)
    assert (kernels / SID / "work" / "outputs" / "r.txt").is_file()


def test_refuses_a_folder_not_named_kernels_or_missing(tmp_path):
    kernels, _ = make(tmp_path)
    for bad in ["", str(kernels.parent), str(kernels / SID), "/", str(tmp_path / "nowhere" / "kernels")]:
        with pytest.raises(ValueError):
            kcli.remove(bad, SID)
    assert (kernels / SID).is_dir()


def test_refuses_a_session_entry_that_links_elsewhere(tmp_path):
    kernels, outside = make(tmp_path)
    link = kernels / "nbs-aaaaaaaaaaaa"
    link.symlink_to(outside)
    with pytest.raises(ValueError):
        kcli.remove(str(kernels), "nbs-aaaaaaaaaaaa")
    assert (outside / "keep.txt").is_file() and link.is_symlink()
    (kernels / "nbs-bbbbbbbbbbbb").write_text("a file, not a folder")
    with pytest.raises(ValueError):
        kcli.remove(str(kernels), "nbs-bbbbbbbbbbbb")


def test_the_cli_as_a_host_runs_it_from_stdin(tmp_path):
    """As PaperPath sends it: the helper's source on stdin; exit 0 removed, 3 refused (nothing touched)."""
    kernels, _ = make(tmp_path)
    src = Path(kcli.__file__).read_bytes()
    r = subprocess.run(
        [sys.executable, "-", "remove", str(kernels), "nbs-zzzzzzzzzzzz"], input=src, capture_output=True
    )
    assert r.returncode == kcli.REFUSED and b"refused" in r.stderr and (kernels / SID).is_dir()
    r = subprocess.run([sys.executable, "-", "remove", str(kernels), SID], input=src, capture_output=True)
    assert r.returncode == 0 and r.stdout == b"removed" and not (kernels / SID).exists()
    assert os.listdir(kernels) == []


# ---- remove_overlay (docs/phases/M9b.md §9b.13): an ended session's overlay on this Mac -----------------------
def test_remove_overlay_removes_only_the_overlay(tmp_path):
    kernels, outside = make(tmp_path)
    ov = kernels / SID / "overlay" / "pkg"
    ov.mkdir(parents=True)
    (ov / "__init__.py").write_text("")
    (kernels / SID / "overlay" / "out").symlink_to(outside)  # a link inside is removed, not followed
    assert kcli.remove_overlay(str(kernels), SID) == "removed"
    assert not (kernels / SID / "overlay").exists()
    assert (kernels / SID / "work" / "outputs" / "r.txt").read_text() == "result"  # the rest stays
    assert (outside / "keep.txt").read_text() == "keep"
    assert kcli.remove_overlay(str(kernels), SID) == "gone"


def test_remove_overlay_refuses_a_planted_link_a_bad_id_and_a_fake_parent(tmp_path):
    kernels, outside = make(tmp_path)
    (kernels / SID / "overlay").symlink_to(outside)  # overlay → somewhere precious
    with pytest.raises(ValueError):
        kcli.remove_overlay(str(kernels), SID)
    assert (outside / "keep.txt").read_text() == "keep"
    for bad in ("nbs-XYZ", "../x", "nbs-0123456789ab/..", ""):
        with pytest.raises(ValueError):
            kcli.remove_overlay(str(kernels), bad)
    fake = tmp_path / "notkernels"
    (fake / SID / "overlay").mkdir(parents=True)
    with pytest.raises(ValueError):
        kcli.remove_overlay(str(fake), SID)
    linked = tmp_path / "elsewhere" / "kernels"
    linked.parent.mkdir()
    linked.symlink_to(fake)  # named kernels, but really another folder
    with pytest.raises(ValueError):
        kcli.remove_overlay(str(linked), SID)
    assert (fake / SID / "overlay").is_dir()
