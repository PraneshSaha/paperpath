"""Exercise files on disk (`~/.paperpath/workspaces/<id>/`) and per-run directories (`runs/<run>/`).

Every path that comes from the browser or from a model goes through `safe_rel` first: relative, no `..`,
no hidden parts, a short allowed extension list, at most three levels deep, 1 MB per file.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path, PurePosixPath

from paperpath.runners.datasets import ADAPTERS_SOURCE
from paperpath.runners.pytest_plugin import PLUGIN_NAME
from paperpath.runners.pytest_plugin import SOURCE as PLUGIN_SOURCE

EXTENSIONS = (".py", ".md", ".txt", ".json", ".yaml", ".yml", ".cfg", ".toml")
MAX_BYTES = 1_000_000
TESTS_DIR = "tests"  # reserved: the hidden tests live here in a run directory, never in your workspace
_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")


class PathRefused(ValueError):
    pass


def safe_rel(path: str, *, allow_tests: bool = False) -> str:
    """The normalised relative path, or PathRefused with a sentence."""
    p = PurePosixPath(path.replace("\\", "/"))
    parts = p.parts
    if not parts or p.is_absolute() or len(parts) > 3:
        raise PathRefused("File paths must be relative and at most three folders deep.")
    for part in parts:
        if part in (".", "..") or not _PART.match(part):
            raise PathRefused(f"“{path}” isn't an allowed file name (letters, digits, _ . - only; no ..).")
    if not p.name.endswith(EXTENSIONS):
        raise PathRefused(f"“{p.name}”: only {', '.join(EXTENSIONS)} files can be edited here.")
    if parts[0] == TESTS_DIR and not allow_tests:
        raise PathRefused("The tests folder is read-only: the tests come with the exercise.")
    if parts[0] in ("_pp_report.py", "paperpath_data.py", "paperpath_adapters.py", "conftest.py"):
        raise PathRefused("That name is reserved for PaperPath's own helper.")
    return str(p)


def workspace_dir(home: Path, ws_id: str) -> Path:
    if not re.fullmatch(r"ws-[0-9a-f]{12}", ws_id):
        raise ValueError("bad workspace id")
    return home / "workspaces" / ws_id


def read_file(root: Path, rel: str) -> str:
    rel = safe_rel(rel, allow_tests=True)
    return (root / rel).read_text(encoding="utf-8")


def write_file(root: Path, rel: str, text: str) -> None:
    rel = safe_rel(rel)
    if len(text.encode()) > MAX_BYTES:
        raise PathRefused("Files are limited to 1 MB.")
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.resolve().is_relative_to(root.resolve()):
        raise PathRefused("That path leaves the workspace.")
    target.write_text(text, encoding="utf-8")


def write_files(root: Path, files: dict[str, str], *, allow_tests: bool = False) -> None:
    for rel, text in files.items():
        rel = safe_rel(rel, allow_tests=allow_tests)
        t = root / rel
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(text, encoding="utf-8")


def list_files(root: Path) -> list[str]:
    if not root.exists():
        return []
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and not any(x.startswith((".", "__")) for x in p.relative_to(root).parts):
            rel = str(p.relative_to(root).as_posix())
            try:
                safe_rel(rel, allow_tests=True)
            except PathRefused:
                continue
            out.append(rel)
    return out


DATA_HELPER = '''"""PaperPath dataset helper (generated). `load(split)` returns the subset you picked, as
(inputs, targets) numpy arrays or a torchvision-style dataset, depending on the adapter."""
import json, os

def spec():
    p = os.environ.get("PP_DATASET")
    return json.load(open(p)) if p else None

def load(split="train"):
    s = spec()
    if s is None:
        raise RuntimeError("No dataset subset picked for this level: use the Dataset button first.")
    import importlib
    return importlib.import_module("paperpath_adapters").load(s, split)
'''


def make_run_dir(run_dir: Path, *, user_files: dict[str, str], tests: dict[str, str]) -> None:
    """A fresh copy for one run: your files (or the solution / skeleton), the hidden tests, our reporter."""
    if not re.fullmatch(r"(run|val)-[0-9a-f]{12}", run_dir.name) or run_dir.parent.name != "runs":
        raise ValueError("bad run directory")
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    write_files(run_dir, user_files)
    write_files(run_dir, tests, allow_tests=True)
    (run_dir / f"{PLUGIN_NAME}.py").write_text(PLUGIN_SOURCE)
    (run_dir / "paperpath_data.py").write_text(DATA_HELPER)
    (run_dir / "paperpath_adapters.py").write_text(ADAPTERS_SOURCE)
    # pytest imports the code under test from the run dir (rootdir conftest puts it on sys.path)
    if not (run_dir / "conftest.py").exists():
        (run_dir / "conftest.py").write_text(
            "import os, sys\n\nsys.path.insert(0, os.path.dirname(__file__))\n"
        )
