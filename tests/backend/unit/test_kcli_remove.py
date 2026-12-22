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
