"""M5 runner pieces: path validation, env hashing and review, the scrubbed environment, timeouts and Stop
killing the whole process group, the JSON reporter, dataset subsets and estimates, and points once
(docs/phases/M5.md §4)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from paperpath.runners import datasets as ds
from paperpath.runners import envs, proc, workspace
from paperpath.runners.pytest_plugin import PLUGIN_NAME


@pytest.mark.parametrize(
    "bad",
    ["../x.py", "/etc/passwd", "a/../../b.py", "tests/test_x.py", "a/b/c/d.py", "x.sh", ".env", "a/.git/x.py",
     "", "x y.py", "conftest.py", "paperpath_data.py", "C:\\x.py"],
)  # fmt: skip
def test_workspace_refuses_unsafe_paths(bad):
    with pytest.raises(workspace.PathRefused):
        workspace.safe_rel(bad)


def test_workspace_paths_that_are_fine(tmp_path):
    assert workspace.safe_rel("ops.py") == "ops.py"
    assert workspace.safe_rel("model/head.py") == "model/head.py"
    assert workspace.safe_rel("tests/test_ops.py", allow_tests=True) == "tests/test_ops.py"
    workspace.write_file(tmp_path, "model/head.py", "x = 1\n")
    assert workspace.list_files(tmp_path) == ["model/head.py"]
    with pytest.raises(workspace.PathRefused):
        workspace.write_file(tmp_path, "big.py", "x" * (workspace.MAX_BYTES + 1))


def test_workspace_refuses_a_symlink_out(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "ws"
    root.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(workspace.PathRefused):
        workspace.write_file(root, "link/x.py", "pwned")
    assert not (outside / "x.py").exists()


def test_run_dirs_must_look_like_run_dirs(tmp_path):
    with pytest.raises(ValueError):
        workspace.make_run_dir(tmp_path / "somewhere", user_files={}, tests={})
    with pytest.raises(ValueError):
        workspace.make_run_dir(tmp_path / "runs" / "..", user_files={}, tests={})
    with pytest.raises(ValueError):
        workspace.make_run_dir(tmp_path / "runs" / "run-0123456789AB", user_files={"x.py": "1"}, tests={})
    assert list(tmp_path.iterdir()) == []  # refused before anything was created (or wiped)


def test_env_hash_is_order_and_spacing_insensitive_and_adds_pytest():
    a = envs.env_hash(["numpy==2.5.5", "torch==2.15.0"])
    b = envs.env_hash(["torch==2.15.0 ", "numpy==2.5.5"])
    assert a == b and len(a) == 16
    assert envs.env_hash(["numpy==2.5.4"]) != envs.env_hash(["numpy==2.5.5"])
    assert envs.normalise(["numpy==2.5.5"]) == ["numpy==2.5.5", envs.PYTEST_PIN]
    assert envs.env_hash(["numpy==2.5.5"]) == envs.env_hash(["numpy==2.5.5", envs.PYTEST_PIN])
    # options, URLs and paths never reach uv
    assert envs.normalise(["--index-url http://evil", "git+https://x/y", "./local", "-e ."]) == [
        envs.PYTEST_PIN
    ]


def test_env_review_flags_unknown_and_unpinned_packages():
    r = {p["name"]: p for p in envs.review(["numpy==2.5.5", "leftpad", "Torch_Vision==0.29.2"])}
    assert r["numpy"]["allowlisted"] and r["numpy"]["pinned"]
    assert not r["leftpad"]["allowlisted"] and not r["leftpad"]["pinned"]
    assert r["torch-vision"]["allowlisted"] is False  # names are normalised, not guessed


def test_env_removal_only_touches_hash_folders(tmp_path):
    (tmp_path / "envs" / "0123456789abcdef").mkdir(parents=True)
    (tmp_path / "envs" / "keep").mkdir()
    assert not envs.remove_env(tmp_path, tmp_path / "envs" / "keep")
    assert not envs.remove_env(tmp_path, tmp_path)
    assert envs.remove_env(tmp_path, tmp_path / "envs" / "0123456789abcdef")
    assert (tmp_path / "envs" / "keep").exists()
    with pytest.raises(ValueError):
        envs.env_dir(tmp_path, "../../etc")


def test_scrubbed_env_keeps_secrets_out(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake")
    monkeypatch.setenv("PAPERPATH_HOME", "/x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake")
    monkeypatch.setenv("HOME", "/Users/someone")
    env = proc.scrubbed_env(tmp_path / "venv", {"PP_REPORT": "r.json"})
    assert (
        "ANTHROPIC_API_KEY" not in env and "PAPERPATH_HOME" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    )
    assert env["PATH"].startswith(str(tmp_path / "venv" / "bin")) and env["HOME"] == "/Users/someone"
    assert env["PYTHONHASHSEED"] == "0" and env["PP_REPORT"] == "r.json"


def test_a_run_sees_only_the_scrubbed_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    out: list[str] = []
    r = asyncio.run(
        proc.Proc().run(
            [sys.executable, "-c", "import os; print(sorted(k for k in os.environ if 'KEY' in k))"],
            cwd=tmp_path, env=proc.scrubbed_env(None), timeout_s=30, on_line=out.append,
        )
    )  # fmt: skip
    assert r.ok and out == ["[]"]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


GRANDCHILD = (
    "import subprocess, sys, time\n"
    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(60)\n"
)


def test_timeout_kills_the_whole_process_group(tmp_path):
    out: list[str] = []
    t0 = time.monotonic()
    env = proc.scrubbed_env(None)
    r = asyncio.run(
        proc.Proc().run(
            [sys.executable, "-c", GRANDCHILD], cwd=tmp_path, env=env, timeout_s=1.5, on_line=out.append
        )
    )
    assert r.timed_out and not r.ok and time.monotonic() - t0 < 10
    gc = int(out[0])
    for _ in range(50):
        if not _alive(gc):
            break
        time.sleep(0.1)
    assert not _alive(gc), "the grandchild outlived the timeout"


def test_stop_cancels_a_run(tmp_path):
    async def go() -> proc.ProcResult:
        p = proc.Proc()
        task = asyncio.create_task(
            p.run(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                cwd=tmp_path,
                env=proc.scrubbed_env(None),
                timeout_s=60,
            )
        )
        await asyncio.sleep(0.5)
        p.cancel()
        return await asyncio.wait_for(task, 10)

    r = asyncio.run(go())
    assert r.cancelled and not r.timed_out and not r.ok


def test_json_reporter_maps_outcomes_docstrings_and_failures(tmp_path):
    rd = tmp_path / "runs" / "run-0123456789ab"
    tests = {
        "tests/test_x.py": (
            "def test_ok():\n    '''Adds up.'''\n    assert 1 + 1 == 2\n\n"
            "def test_bad():\n    '''Expected four.'''\n    assert 2 + 2 == 5, 'expected 5, got 4'\n\n"
            "import pytest\n@pytest.mark.skip(reason='later')\ndef test_skip():\n    pass\n"
        )
    }
    workspace.make_run_dir(rd, user_files={}, tests=tests)
    r = asyncio.run(
        proc.Proc().run(
            [sys.executable, "-m", "pytest", "-p", PLUGIN_NAME, "-p", "no:cacheprovider", "-q", "tests"],
            cwd=rd, env={**proc.scrubbed_env(None), "PP_REPORT": str(rd / "report.json"),
                         "PATH": os.environ["PATH"]}, timeout_s=60,
        )
    )  # fmt: skip
    assert r.returncode == 1
    rep = json.loads((rd / "report.json").read_text())
    by = {t["name"]: t for t in rep["tests"]}
    assert by["test_ok"]["outcome"] == "passed" and by["test_ok"]["doc"] == "Adds up."
    assert by["test_bad"]["outcome"] == "failed" and "expected 5, got 4" in by["test_bad"]["message"]
    assert by["test_skip"]["outcome"] == "skipped"
    assert [t["name"] for t in rep["tests"]] == ["test_ok", "test_bad", "test_skip"]


def _adapters() -> dict:
    ns: dict = {}
    exec(compile(ds.ADAPTERS_SOURCE, "paperpath_adapters", "exec"), ns)
    return ns


def test_subsets_are_deterministic_and_respect_classes():
    a = _adapters()
    e = ds.find("synthetic")
    assert e is not None
    spec = ds.run_spec(e, Path("/x"), Path("/x/i.json"), ds.SubsetParams())
    one = a["make_index"](spec, "train", 100, [], 7)
    two = a["make_index"](spec, "train", 100, [], 7)
    other = a["make_index"](spec, "train", 100, [], 8)
    assert one == two and one != other and len(one) == 100 and one == sorted(one)
    left = a["make_index"](spec, "train", 50, ["left"], 7)
    assert all(i % 2 == 0 for i in left)  # the blobs alternate labels, "left" is 0


def test_catalog_lookup_clamp_and_estimate():
    e = ds.find("cifar10")
    assert e is not None and ds.find("CIFAR-10") is e and ds.find("no such set") is None
    train = e.samples["train"]
    assert ds.clamp(e, ds.SubsetParams(n=10**9)).n == train  # never more than the split has
    assert ds.clamp(e, ds.SubsetParams(n=0)).n == 1 and ds.clamp(e, ds.SubsetParams(n=-5)).n == 1
    picked = ds.clamp(e, ds.SubsetParams(n=10, classes=(e.classes[1], e.classes[0])))
    assert picked.classes == tuple(sorted(e.classes[:2])) and picked.n == 10
    with pytest.raises(ValueError):
        ds.clamp(e, ds.SubsetParams(split="validation"))
    with pytest.raises(ValueError):
        ds.clamp(e, ds.SubsetParams(classes=("dragon",)))
    whole = ds.estimate(e, ds.SubsetParams(n=train))
    assert whole["fraction"] == 1.0 and whole["subset_bytes"] == whole["download_bytes"] > 0
    # a class filter can only shrink the subset: two classes out of all of them, whatever n asks for
    two = ds.estimate(e, ds.SubsetParams(n=train, classes=tuple(e.classes[:2])))
    assert two["fraction"] == round(2 / len(e.classes), 4) and two["subset_bytes"] < whole["subset_bytes"]
    assert two["download_bytes"] == whole["download_bytes"]  # the one-off download is the whole set
    gated = ds.find("ImageNet")
    assert gated is not None and gated.gated and ds.estimate(gated, ds.SubsetParams())["download_bytes"] == 0
    assert ds.SubsetParams(classes=("b", "a")).key() == ds.SubsetParams(classes=("a", "b")).key()
    assert ds.SubsetParams(seed=1).key() != ds.SubsetParams(seed=2).key()


def test_download_estimate_reads_pinned_wheels():
    async def fake(url: str) -> dict:
        assert url.startswith("https://pypi.org/pypi/")
        return {"urls": [{"filename": "x-1.0-py3-none-any.whl", "size": 1000}]}

    assert asyncio.run(envs.estimate_download(["numpy==2.5.5", "leftpad"], fake)) == 2000  # numpy + pytest

    async def down(url: str) -> dict:
        raise OSError("offline")

    assert asyncio.run(envs.estimate_download(["numpy==2.5.5"], down)) is None
