"""M9b-1b units (docs/phases/M9b.md §9b.2, §9b.7): the kernel supervisor with a real ipykernel, driven only
through its files (_pp_kcli), as PaperPath drives it."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from tests.backend.fixtures import ppzq_wheels

from paperpath.runners import _pp_kcli as kcli
from paperpath.runners import _pp_pkgs as pkgs
from paperpath.services.kernels import KERNEL_FILES

SRC = Path(kcli.__file__).parent
pytest.importorskip("ipykernel")


def start(tmp: Path, **cfg) -> Path:
    k = tmp / "k"
    k.mkdir()
    for f in KERNEL_FILES:
        shutil.copy(SRC / f, k / f)
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    (k / "config.json").write_text(json.dumps({"cwd": str(work), "heartbeat_s": 1, **cfg}))
    subprocess.Popen([sys.executable, str(k / "_pp_kernel.py"), str(k)], cwd=work, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=(k / "stderr.txt").open("wb"))  # fmt: skip
    wait(
        lambda: (
            (kcli.state(str(k)) or {}).get("ready") or not (kcli.state(str(k)) or {"alive": 1}).get("alive")
        ),
        90,
    )
    assert (kcli.state(str(k)) or {}).get("ready"), (k / "stderr.txt").read_text()[-2000:]
    return k


def wait(f, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = f()
        if v:
            return v
        time.sleep(0.05)
    return None


def lines(k: Path, gen: int, seq: int) -> list[dict]:
    return [json.loads(x) for x in kcli.get(str(k), gen, seq).splitlines()]


def done(k: Path, gen: int, seq: int, timeout=30.0) -> list[dict]:
    got = wait(lambda: (ls := lines(k, gen, seq)) and ls[-1]["t"] == "done" and ls, timeout)
    assert got, f"no done for seq {seq}: {lines(k, gen, seq)}"
    return got


def ex(k: Path, seq: int, code: str, gen: int = 0, batch: str = "") -> None:
    kcli.put(str(k), gen, {"seq": seq, "batch": batch or f"b{seq}", "cell_id": f"c{seq}", "code": code})


def stop(k: Path) -> None:
    kcli.ctl(str(k), "shutdown")
    wait(lambda: (kcli.state(str(k)) or {}).get("alive") is False, 20)


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


def test_runs_cells_keeps_state_and_captures_every_kind_of_output(tmp_path):
    k = start(tmp_path)
    try:
        ex(k, 0, "x = 21\nprint('héllo')")
        out = done(k, 0, 0)
        assert out[-1]["status"] == "ok" and out[-1]["execution_count"] == 1
        assert any(
            o["t"] == "stream" and "héllo" in o["text"] for o in out
        )  # non-ASCII survives ensure_ascii
        ex(k, 1, "x * 2")
        out = done(k, 0, 1)
        assert any(o["t"] == "display" and o["data"]["text/plain"] == "42" for o in out)  # state persisted
        ex(k, 2, "!echo from-the-shell")
        assert any("from-the-shell" in o.get("text", "") for o in done(k, 0, 2))  # fd-level output captured
        ex(
            k,
            3,
            f"import base64\nfrom IPython.display import Image, display\ndisplay(Image(base64.b64decode('{PNG}')))",
        )
        assert any(o["t"] == "display" and "image/png" in o["data"] for o in done(k, 0, 3))
        ex(k, 4, "{}['missing']")
        out = done(k, 0, 4)
        assert out[-1]["status"] == "error" and any(
            o["t"] == "error" and o["ename"] == "KeyError" for o in out
        )
        ex(k, 5, "input('name? ')")
        out = done(k, 0, 5)
        assert out[-1]["status"] == "error"  # no stdin: input() is refused, not a hang
        assert all(o["seq"] == 5 and o["cell_id"] == "c5" for o in out)
    finally:
        stop(k)
    s = kcli.state(str(k))
    assert s["alive"] is False and s["end_reason"] == "stopped"


def test_a_batch_stops_at_its_first_error_and_interrupt_stops_a_cell(tmp_path):
    k = start(tmp_path)
    try:
        for i, code in enumerate(["a = 1", "1/0", "a = 2"]):
            ex(k, i, code, batch="run-all")
        assert done(k, 0, 1)[-1]["status"] == "error"
        assert done(k, 0, 2)[-1]["status"] == "aborted"
        ex(k, 3, "a")
        assert any(
            o.get("data", {}).get("text/plain") == "1" for o in done(k, 0, 3)
        )  # the aborted cell never ran
        ex(k, 4, "import time\nprint('start', flush=True)\ntime.sleep(60)")
        wait(lambda: any(o["t"] == "stream" for o in lines(k, 0, 4)), 15)
        kcli.ctl(str(k), "interrupt")
        out = done(k, 0, 4, 15)
        assert out[-1]["status"] == "error" and any(o.get("ename") == "KeyboardInterrupt" for o in out)
    finally:
        stop(k)


def test_restart_starts_a_fresh_kernel_in_a_new_generation(tmp_path):
    k = start(tmp_path)
    try:
        ex(k, 0, "y = 5")
        done(k, 0, 0)
        kcli.ctl(str(k), "restart")
        assert wait(lambda: (s := kcli.state(str(k))) and s["gen"] == 1 and s["ready"], 60)
        ex(k, 0, "y", gen=1)
        out = done(k, 1, 0)
        assert out[-1]["status"] == "error" and any(o.get("ename") == "NameError" for o in out)
    finally:
        stop(k)


def test_idle_ends_the_kernel_and_keepalive_postpones_it(tmp_path):
    k = start(tmp_path, idle_s=3)
    time.sleep(2)
    kcli.ctl(str(k), "keepalive")
    time.sleep(2)
    assert kcli.state(str(k))["alive"]  # 4 s in, but kept alive at 2 s
    assert wait(lambda: kcli.state(str(k))["alive"] is False, 15)
    assert kcli.state(str(k))["end_reason"] == "idle"


def test_the_deadline_ends_a_running_cell(tmp_path):
    k = start(tmp_path, deadline_at=time.time() + 6)
    ex(k, 0, "import time\ntime.sleep(60)")
    out = done(k, 0, 0, 30)
    assert out[-1]["status"] == "aborted"
    assert wait(lambda: kcli.state(str(k))["end_reason"] == "deadline", 10)


def test_output_is_capped_but_the_cell_finishes(tmp_path):
    k = start(tmp_path, cell_cap=20_000)
    try:
        ex(k, 0, "for i in range(5000): print('x' * 50)\nprint('end')\nz = 1")
        out = done(k, 0, 0)
        assert out[-1]["status"] == "ok" and sum(len(json.dumps(o)) for o in out) < 25_000
        assert any("over the cap" in o.get("text", "") for o in out)
        ex(k, 1, "z")
        assert any(o.get("data", {}).get("text/plain") == "1" for o in done(k, 0, 1))
    finally:
        stop(k)


def test_kcli_reads_only_whole_lines_and_checks_numbers(tmp_path):
    out = tmp_path / "gen-0" / "out"
    out.mkdir(parents=True)
    (out / "3.jsonl").write_bytes(b'{"t":"stream"}\n{"t":"do')
    assert kcli.get(str(tmp_path), 0, 3) == b'{"t":"stream"}\n'
    assert kcli.get(str(tmp_path), 0, 3, 15) == b""
    with pytest.raises(ValueError):
        kcli.get(str(tmp_path), 0, -1)
    with pytest.raises(ValueError):
        kcli.put(str(tmp_path), 0, {"seq": 1, "code": "x" * (kcli.MAX_REQUEST + 1)})
    with pytest.raises(ValueError):
        kcli.ctl(str(tmp_path), "rm")


def test_kcli_poll_is_state_plus_new_bytes_in_one_call(tmp_path, monkeypatch):
    """§9b.4: a follower's one call per tick; offsets checked, a budget per poll, the first request whole."""
    import base64
    import io
    import subprocess
    import sys

    k = str(tmp_path)
    kcli.atomic_write(str(tmp_path / "state.json"), b'{"alive": true, "gen": 0}')
    out = tmp_path / "gen-0" / "out"
    out.mkdir(parents=True)
    (out / "0.jsonl").write_bytes(b'{"a":1}\n{"b":2}\n')
    (out / "1.jsonl").write_bytes(b'{"c":3}\n{"d"')
    r = kcli.poll(k, [[0, 0, 0], [0, 1, 0], [0, 2, 0]])
    assert r["state"]["alive"] and r["out"] == [[0, 0, 0, b'{"a":1}\n{"b":2}\n'], [0, 1, 0, b'{"c":3}\n']]
    assert kcli.poll(k, [[0, 0, 8]])["out"] == [[0, 0, 8, b'{"b":2}\n']]  # from the offset asked for
    monkeypatch.setattr(kcli, "POLL_BYTES", 10)
    assert [x[1] for x in kcli.poll(k, [[0, 0, 0], [0, 1, 0]])["out"]] == [0]  # the rest next time
    for bad in ([[0, -1, 0]], [[0, 0]], [["0", 0, 0]], "x", [[0, 0, 0]] * (kcli.POLL_WANTS + 1)):
        with pytest.raises(ValueError):
            kcli.poll(k, bad)  # type: ignore[arg-type]

    # the same over the CLI (as ssh runs it): a list put on stdin, poll's bytes as base64
    cli = [sys.executable, kcli.__file__]
    reqs = [
        {"seq": 5, "batch": "b", "cell_id": "c5", "code": "1"},
        {"seq": 6, "batch": "b", "cell_id": "c6", "code": "2"},
    ]
    assert subprocess.run([*cli, "put", k, "0"], input=json.dumps(reqs).encode()).returncode == 0
    assert sorted(p.name for p in (tmp_path / "gen-0" / "in").iterdir()) == ["5.json", "6.json"]
    p = subprocess.run([*cli, "poll", k], input=b"[[0, 0, 8]]", capture_output=True)
    v = json.load(io.BytesIO(p.stdout))
    assert v["state"]["gen"] == 0 and base64.b64decode(v["out"][0][3]) == b'{"b":2}\n'
    assert subprocess.run([*cli, "poll", k], input=b"[[0, 0, -1]]", capture_output=True).returncode != 0


# ---- installs into the running kernel (docs/phases/M9b.md §9b.13) ------------------------------------------
UV = shutil.which("uv")
needs_uv = pytest.mark.skipif(not UV, reason="uv isn't installed")


def _text(out: list[dict]) -> str:
    return "".join(o.get("text", "") for o in out if o.get("t") == "stream")


def _results(out: list[dict]) -> list[dict]:
    """The live-install results a request emitted (not the "installing" ones)."""
    return [
        o["data"][pkgs.MIME]
        for o in out
        if o.get("t") == "display" and pkgs.MIME in o.get("data", {}) and "items" in o["data"][pkgs.MIME]
    ]


def _offline(tmp: Path) -> dict:
    wheels = ppzq_wheels.build(tmp / "wheels")
    return {"uv": UV, "uv_env": ppzq_wheels.offline_env(wheels, tmp / "uvcache")}


@needs_uv
def test_every_pip_spelling_installs_into_the_kernel_and_the_next_cell_imports_it(tmp_path, monkeypatch):
    """Under zsh (whose ~/.zshenv may reorder PATH): `%pip`, `!pip3`, `!python -m pip`, `!{sys.executable} -m
    pip`, `%uv pip` and `x = !pip` each install and report; a pip line mixed with shell operators is told to
    use `%pip`; the next request, a child python and the next generation all see what went in."""
    monkeypatch.setenv("SHELL", "/bin/zsh")
    k = start(tmp_path, **_offline(tmp_path))
    try:
        cmds = [
            ("%pip install ppzq-dep", "ppzq-dep"),
            ("!pip3 install ppzq-tool", "ppzq-tool"),
            ("!python -m pip install ppzq-reg", "ppzq-reg"),
            ("import sys\n!{sys.executable} -m pip install ppzq-new", "ppzq-new"),
            ("%uv pip install ppzq-sub", "ppzq-sub"),
        ]
        for i, (code, req) in enumerate(cmds):
            ex(k, i, code)
            out = done(k, 0, i, 120)
            assert out[-1]["status"] == "ok", (code, out)
            (res,) = _results(out)
            assert [(it["req"], it["status"]) for it in res["items"]] == [(req, "installed")], (code, res)
        n = len(cmds)
        ex(k, n, "x = !pip install ppzq-dep\nprint(type(x).__name__, _exit_code, len(x) >= 0)")
        out = done(k, 0, n, 120)
        assert _results(out)[0]["items"][0]["status"] == "already" and "SList 0 True" in _text(out)
        ex(k, n + 1, "!pip install ppzq-dep && echo echo-marker")
        out = done(k, 0, n + 1)
        assert "%pip install" in _text(out) and not _results(out) and "echo-marker" not in _text(out)
        code = "import ppzq_dep, ppzqreg.sub\nprint('in-kernel', ppzq_dep.OK)\n"
        code += "!python -c 'import ppzq_dep; print(\"child-ok\")'\n!ppzq-tool"
        ex(k, n + 2, code)
        t = _text(done(k, 0, n + 2))
        assert "in-kernel True" in t and "child-ok" in t and "ppzq-tool ran" in t
        assert not (tmp_path / "work" / "ppzq_dep").exists()  # nothing landed in the working folder
        kcli.ctl(str(k), "restart")
        assert wait(lambda: (s := kcli.state(str(k))) and s["gen"] == 1 and s["ready"], 60)
        ex(k, 0, "import os, ppzq_dep\nprint('gen1', ppzq_dep.OK, os.environ.get('PPZQ_PTH'))", gen=1)
        assert "gen1 True 1" in _text(done(k, 1, 0))  # the overlay stays, and its .pth ran at the start
        # a subprocess (no IPython in between) meets the PATH shim, which points at %pip
        code = "import subprocess\nr = subprocess.run(['pip3', 'install', 'x'], capture_output=True, text=True)\n"
        code += "print(r.returncode, '%pip install' in r.stderr)"
        ex(k, 1, code, gen=1)
        assert "1 True" in _text(done(k, 1, 1))
    finally:
        stop(k)


@needs_uv
def test_a_notice_install_runs_its_lines_and_a_queued_one_can_be_withdrawn(tmp_path):
    k = start(tmp_path, **_offline(tmp_path))
    try:
        kcli.put(
            str(k), 0, {"seq": 0, "batch": "i0", "cell_id": "pp:install", "code": "", "pkgs": ["ppzq-tool"]}
        )
        out = done(k, 0, 0, 120)
        assert out[-1]["status"] == "ok" and _results(out)[0]["items"][0]["status"] == "installed"
        assert json.loads((k / "pkgs-in" / "0-0.json").read_text()) == ["ppzq-tool"]  # the lines, never code
        # one behind a running cell, withdrawn while it waits
        ex(k, 1, "import time\ntime.sleep(4)\nprint('slept')")
        kcli.put(
            str(k), 0, {"seq": 2, "batch": "i2", "cell_id": "pp:install", "code": "", "pkgs": ["ppzq-dep"]}
        )
        time.sleep(0.5)
        kcli.ctl(str(k), "withdraw")
        out = done(k, 0, 2, 3)  # answered before the cell in front of it finishes
        assert out[-1]["status"] == "aborted"
        assert "slept" in _text(done(k, 0, 1))
        ex(k, 3, "import importlib.util\nprint('dep', importlib.util.find_spec('ppzq_dep') is None)")
        assert "dep True" in _text(done(k, 0, 3))  # never installed
        with pytest.raises(ValueError):
            kcli.put(
                str(k),
                0,
                {"seq": 4, "batch": "x", "cell_id": "pp:install", "code": "", "pkgs": ["x; touch pwned"]},
            )
    finally:
        stop(k)


def test_shims_and_startup_are_written_once_first_on_path_and_survive_restart(tmp_path):
    k = start(tmp_path)
    try:
        names = {"pip", "pip3", f"pip3.{sys.version_info.minor}"}
        assert names <= {p.name for p in (k / "bin").iterdir()}
        for n in names:
            assert (k / "bin" / n).stat().st_mode & 0o777 == 0o755
        before = (k / "bin" / "pip").stat().st_mtime_ns
        ex(k, 0, "import os\nprint(os.environ['PATH'].split(os.pathsep)[:2], os.environ['PYTHONPATH'])")
        t = _text(done(k, 0, 0))
        assert str(k / "bin") in t and str(k / "overlay" / "bin") in t and str(k / "overlay") in t
        assert json.loads((k / "pkgs.json").read_text())["overlay"] == str(k / "overlay")
        kcli.ctl(str(k), "restart")
        assert wait(lambda: (s := kcli.state(str(k))) and s["gen"] == 1 and s["ready"], 60)
        assert (k / "bin" / "pip").stat().st_mtime_ns == before  # not rewritten per generation
        ex(k, 0, "print('_pp_pkgs' in __import__('sys').modules)", gen=1)
        assert "True" in _text(done(k, 1, 0))  # the startup file runs in every generation
    finally:
        stop(k)
