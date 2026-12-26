"""docs/phases/M9b.md §9b.13: installing into a running kernel (`_pp_pkgs`), against a real uv and an env made
from hand-built wheels, offline (UV_OFFLINE, a fresh cache, the wheel folder as the only source). Each case
runs `install` in the env's own python, as the kernel does, with the overlay first on PYTHONPATH."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from tests.backend.fixtures import ppzq_wheels

from paperpath.runners import _pp_pkgs as pkgs

UV = shutil.which("uv") or os.environ.get("PAPERPATH_UV")
SRC = Path(pkgs.__file__).parent
pytestmark = pytest.mark.skipif(not UV, reason="uv isn't installed")

DRIVER = """\
import json, sys
sys.path.insert(0, sys.argv[1])
import _pp_pkgs as p
p.configure(sys.argv[2])
for m in json.loads(sys.argv[4]):
    __import__(m)
r = p.install(json.loads(sys.argv[3]), on_line=lambda s: print("LINE " + s, flush=True))
print("RESULT " + json.dumps(r), flush=True)
"""


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("ppzq")
    wheels = ppzq_wheels.build(root / "wheels")
    assert UV
    py = ppzq_wheels.make_env(UV, root / "env", wheels, root / "cache", ["ppzq-base==1.0", "ppzq-reg==1.0"])
    (root / "driver.py").write_text(DRIVER)
    return {"root": root, "wheels": wheels, "py": py, "env": root / "env"}


def env_files(env: Path) -> dict[str, int]:
    return {str(p.relative_to(env)): p.stat().st_size for p in env.rglob("*") if p.is_file()}


def kernel(tmp: Path, world, uv: str | None = None) -> Path:
    """A kernel folder inside an experiment-like folder (with uv config uv must not read)."""
    exp = tmp / "exp"
    exp.mkdir(parents=True, exist_ok=True)
    (exp / "uv.toml").write_text("this is [not toml\n")  # read by uv → it fails to parse
    (exp / "pyproject.toml").write_text("[tool.uv\nbroken = \n")
    k = exp / ".paperpath" / "kernels" / "nbs-000000000001"
    (k / "overlay").mkdir(parents=True)
    env = ppzq_wheels.offline_env(world["wheels"], tmp / "uvcache")
    (k / "pkgs.json").write_text(json.dumps({"uv": uv or UV, "overlay": str(k / "overlay"), "env": env}))
    return k


def run_env(world, k: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(k),
        "PYTHONPATH": str(k / "overlay"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def install(world, k: Path, args: list[str], preload: list[str] | None = None) -> tuple[dict, list[str]]:
    before = env_files(world["env"])
    r = subprocess.run(
        [str(world["py"]), str(world["root"] / "driver.py"), str(SRC), str(k), json.dumps(args), json.dumps(preload or [])],
        capture_output=True, text=True, cwd=k.parent.parent.parent, env=run_env(world, k), timeout=120,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr[-3000:]
    assert env_files(world["env"]) == before  # the shared env is never written
    out = r.stdout.splitlines()
    res = json.loads(next(x for x in out if x.startswith("RESULT "))[7:])
    return res, [x[5:] for x in out if x.startswith("LINE ")]


def overlay(k: Path) -> set[str]:
    return {p.name for p in (k / "overlay").iterdir() if p.name not in (".lock", "bin")}


def fresh(world, k: Path, code: str) -> str:
    r = subprocess.run([str(world["py"]), "-c", code], capture_output=True, text=True, env=run_env(world, k))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_package_with_its_dependency_already_here_adds_only_itself(tmp_path, world):
    k = kernel(tmp_path, world)
    res, _lines = install(world, k, ["install", "ppzq-dep"])
    (it,) = res["items"]
    assert it["status"] == "installed" and it["version"] == "1.0" and res["save"] is True
    assert overlay(k) == {"ppzq_dep", "ppzq_dep-1.0.dist-info", "ppzq_dep_hook.pth"}
    assert (
        fresh(world, k, "import ppzq_dep, ppzq_base; print(ppzq_dep.OK, ppzq_base.__version__)") == "True 1.0"
    )
    # a second time: nothing new
    res, _ = install(world, k, ["install", "ppzq-dep", "--no-save"])
    assert res["items"][0]["status"] == "already" and res["save"] is False


def test_another_version_of_an_installed_package_goes_into_the_overlay(tmp_path, world):
    k = kernel(tmp_path, world)
    res, _ = install(world, k, ["install", "ppzq-base==2.0"], preload=["ppzq_base"])
    (it,) = res["items"]
    assert it["status"] == "restart" and it["version"] == "2.0" and it["loaded"] == "1.0"
    assert fresh(world, k, "import ppzq_base; print(ppzq_base.__version__)") == "2.0"  # overlay first wins

    k2 = kernel(tmp_path / "b", world)
    res, _ = install(world, k2, ["install", "ppzq-base==2.0"])
    assert res["items"][0]["status"] == "installed"


def test_what_would_move_something_not_asked_for_fails_and_changes_nothing(tmp_path, world):
    k = kernel(tmp_path, world)
    res, lines = install(world, k, ["install", "ppzq-new"])
    (it,) = res["items"]
    assert it["status"] == "failed" and "ppzq-base" in it["message"]
    assert any("ppzq-base" in ln for ln in lines)  # uv's own reason streamed into the cell
    assert overlay(k) == set()


def test_an_installed_package_is_already_here_and_an_unknown_one_fails(tmp_path, world):
    k = kernel(tmp_path, world)
    res, _ = install(world, k, ["install", "ppzq-base"])
    assert res["items"][0]["status"] == "already" and res["items"][0]["version"] == "1.0"
    res, _ = install(world, k, ["install", "ppzq-not-there"])
    assert res["items"][0]["status"] == "failed"
    assert overlay(k) == set()


@pytest.mark.parametrize(
    "args",
    [
        ["uninstall", "ppzq-base"],
        ["show", "ppzq-base"],
        ["install", "-e", "."],
        ["install", "https://example.com/x.whl"],
        ["install", "-r", "requirements.txt"],
        ["install", "ppzq-dep", "@", "https://example.com/x.whl"],
        ["install", "./local"],
        ["install", "--index-url", "https://example.com", "x"],
        ["install", "--user", "x"],
        ["install", "-t", "/tmp", "x"],
    ],
)
def test_anything_but_named_packages_is_refused(args):
    assert isinstance(pkgs.parse(args), str)
    res = pkgs.install(args, on_line=lambda _s: None)
    assert res is not None and [it["status"] for it in res["items"]] == ["refused"]


def test_a_console_script_runs_from_the_overlay(tmp_path, world):
    k = kernel(tmp_path, world)
    res, _ = install(world, k, ["install", "ppzq-tool"])
    assert res["items"][0]["status"] == "installed"
    r = subprocess.run(
        [str(k / "overlay" / "bin" / "ppzq-tool")], capture_output=True, text=True, env=run_env(world, k)
    )
    assert r.returncode == 0 and "ppzq-tool ran" in r.stdout


def test_a_part_of_a_package_from_the_env_needs_a_fresh_kernel(tmp_path, world):
    k = kernel(tmp_path, world)
    res, _ = install(world, k, ["install", "ppzq-sub"])
    assert res["items"][0]["status"] == "stop_start"


def test_ctrl_c_stops_uv_and_the_result_says_what_landed(tmp_path, world):
    """uv is stood in for by a script that installs, then hangs: Ctrl-C during the hang."""
    wrapper = tmp_path / "slow-uv"
    wrapper.write_text(
        f'#!/bin/sh\n"{UV}" "$@"\nrc=$?\nif [ "$2" = install ]; then exec sleep 60; fi\nexit $rc\n'
    )
    wrapper.chmod(0o755)
    k = kernel(tmp_path, world, uv=str(wrapper))
    p = subprocess.Popen(
        [str(world["py"]), str(world["root"] / "driver.py"), str(SRC), str(k), json.dumps(["install", "ppzq-dep"]), "[]"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=run_env(world, k),
    )  # fmt: skip
    assert p.stdout is not None
    seen = []
    end = time.monotonic() + 60
    for line in p.stdout:
        seen.append(line)
        if "ppzq-dep==1.0" in line and line.startswith("LINE"):
            break
        assert time.monotonic() < end
    time.sleep(0.3)
    p.send_signal(signal.SIGINT)
    out, _err = p.communicate(timeout=30)
    res = json.loads(next(x for x in out.splitlines() if x.startswith("RESULT "))[7:])
    (it,) = res["items"]
    assert it["status"] == "failed" and "ppzq-dep 1.0" in it["message"]
    assert "ppzq_dep" in overlay(k)


def test_a_missing_uv_fails_with_a_sentence(tmp_path, world):
    k = kernel(tmp_path, world, uv="/nonexistent/uv")
    res, _ = install(world, k, ["install", "ppzq-dep"])  # PATH has no uv either
    assert res["items"][0]["status"] == "failed" and overlay(k) == set()


def test_the_rules_shared_with_the_server():
    assert pkgs.canon("A.b_C--d") == "a-b-c-d" == pkgs.canon("a-b-c-d")
    for ok in ("numpy", "numpy==1.26.4", "scikit-learn>=1.2,<2", "torch[cuda]", "a.b", "x ~= 1.0"):
        assert pkgs.is_req(ok), ok
    for bad in (
        "x @ https://e/x.whl",
        "x; python_version<'3'",
        "x # c",
        "-e .",
        "./p",
        "/abs",
        "https://e/x",
        "",
    ):
        assert not pkgs.is_req(bad), bad
    env = pkgs.uv_env_from(
        {
            "UV_OFFLINE": "1",
            "UV_INDEX_URL": "https://u:p@host/simple",
            "SECRET": "x",
            "UV_INDEX_X_PASSWORD": "p",
        }
    )
    assert env == {"UV_OFFLINE": "1"}  # credentials and anything off the list stay out
