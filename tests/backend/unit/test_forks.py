"""Fork helpers (docs/phases/M17.md §17.1.4–§17.1.5): the requirements merge and the one pruning walker."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from paperpath.services import experiments as ex
from paperpath.services import forks


def test_within_one_parent_the_last_line_for_a_name_wins_and_same_meaning_lines_merge():
    m = forks.merge_requirements([("a", "x>=1\nnumpy\nnumpy==2\n"), ("b", "x >= 1\nNumPy==2\n")])
    assert m["conflicts"] == []
    text = forks.requirements_text(m, {})
    assert text.splitlines() == ["x>=1", "numpy==2"]


def test_conflicts_need_a_plain_line_for_that_package():
    m = forks.merge_requirements([("a", "torch==2.5.1\n"), ("b", "torch>=2.3\n")])
    assert [o["line"] for o in m["conflicts"][0]["options"]] == ["torch==2.5.1", "torch>=2.3"]
    with pytest.raises(forks.ForkError):
        forks.requirements_text(m, {})
    for bad in ("-e .", "numpy", "torch; python_version>'3'"):
        with pytest.raises(forks.ForkError):
            forks.requirements_text(m, {"torch": bad})
    with pytest.raises(forks.ForkError):
        forks.requirements_text(m, {"torch": "torch", "numpy": "numpy"})  # not a conflict
    assert forks.requirements_text(m, {"torch": "torch==2.6"}) == "torch==2.6\n"


def test_line_classes_and_the_default():
    m = forks.merge_requirements(
        [("a", "# c\nx; python_version>'3'\n--index-url https://x\n"), ("b", "x; python_version>'3'\n")]
    )
    assert [i["line"] for i in m["installed"]] == ["x; python_version>'3'"] and m["installed"][0]["from"] == [
        "a",
        "b",
    ]
    assert [i["line"] for i in m["never_installed"]] == ["--index-url https://x"]
    assert forks.merge_requirements([("a", None), ("b", None)])["verbatim"] == ex.REQUIREMENTS
    assert forks.merge_requirements([("a", "# keep me\nnumpy\n")])["verbatim"] == "# keep me\nnumpy\n"


def test_the_walker_prunes_before_descending(tmp_path: Path):
    root = tmp_path / "exp"
    for rel in ("a.py", "src/b.py", "src/.hid", "runs/x", "outputs/y", "sessions/z", "volumes/v", "src/runs/keep.py",
                ".paperpath/kernels/k/x", "__pycache__/c", "src/__pycache__/c"):  # fmt: skip
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    os.symlink(tmp_path, root / "loop")
    os.symlink(root / "a.py", root / "alias.py")
    got = [p.relative_to(root).as_posix() for p in ex.walk(root)]
    assert got == ["a.py", "src/b.py", "src/runs/keep.py"]
    assert [p.relative_to(root).as_posix() for p in ex.walk(root, ("src",))] == [
        "src/b.py",
        "src/runs/keep.py",
    ]
    assert ex.walk(root, ("runs",)) == []
