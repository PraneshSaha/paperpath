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

from paperpath.runners import _pp_kcli as kcli

SRC = Path(kcli.__file__).parent
pytest.importorskip("ipykernel")


def start(tmp: Path, **cfg) -> Path:
    k = tmp / "k"
    k.mkdir()
    for f in ("_pp_kernel.py", "_pp_kcli.py"):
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


# ---- pip guards (docs/phases/M9b.md §9b.12) -----------------------------------------------------------
def _stderr(out: list[dict]) -> str:
    return "".join(o.get("text", "") for o in out if o.get("t") == "stream")


def _says_requirements(out: list[dict]) -> bool:
    t = _stderr(out)
    return "requirements.txt" in t and "stop" in t


def test_pip_in_the_kernel_says_to_use_requirements_and_installs_nothing(tmp_path, monkeypatch):
    """Under zsh (whose ~/.zshenv may reorder PATH): `!pip`, `!pip3`, `!pip3.N`, `!python -m pip`, `x = !pip`,
    `%pip` and `%uv` each say the sentence; nothing is installed; the kernel lives on."""
    monkeypatch.setenv("SHELL", "/bin/zsh")
    k = start(tmp_path)
    try:
        minor = sys.version_info.minor
        cmds = [
            "!pip install pp-not-a-real-package",
            "!pip3 install pp-not-a-real-package",
            f"!pip3.{minor} install pp-not-a-real-package",
            "!python -m pip install pp-not-a-real-package",
            "out = !pip install pp-not-a-real-package",
            "%pip install pp-not-a-real-package",
            "%uv pip install pp-not-a-real-package",
        ]
        for i, code in enumerate(cmds):
            ex(k, i, code)
            out = done(k, 0, i)
            assert out[-1]["status"] == "ok", (code, out)
            assert _says_requirements(out), (code, out)
            assert "Collecting" not in _stderr(out) and "Successfully installed" not in _stderr(out)
        n = len(cmds)
        # a command that isn't pip still runs, and so does the kernel's own code
        ex(k, n, "!echo still-a-shell\nimport json\nprint(json.dumps({'ok': 1}))")
        out = done(k, 0, n)
        assert "still-a-shell" in _stderr(out) and '{"ok": 1}' in _stderr(out)
        # a subprocess (no IPython in between) meets the PATH shim
        ex(
            k,
            n + 1,
            "import subprocess\nr = subprocess.run(['pip3', 'install', 'x'], capture_output=True, text=True)\nprint(r.returncode, 'requirements.txt' in r.stderr)",
        )
        assert "1 True" in _stderr(done(k, 0, n + 1))
    finally:
        stop(k)


def test_guards_are_written_once_first_on_path_and_survive_restart(tmp_path):
    k = start(tmp_path)
    try:
        names = {"pip", "pip3", f"pip3.{sys.version_info.minor}"}
        assert names <= {p.name for p in (k / "bin").iterdir()}
        for n in names:
            assert (k / "bin" / n).stat().st_mode & 0o777 == 0o755
        before = (k / "bin" / "pip").stat().st_mtime_ns
        ex(k, 0, "import os\nprint(os.environ['PATH'].split(os.pathsep)[0])")
        assert str(k / "bin") in _stderr(done(k, 0, 0))
        kcli.ctl(str(k), "restart")
        assert wait(lambda: (s := kcli.state(str(k))) and s["gen"] == 1 and s["ready"], 60)
        assert (k / "bin" / "pip").stat().st_mtime_ns == before  # not rewritten per generation
        ex(k, 0, "%pip install x", gen=1)
        assert _says_requirements(done(k, 1, 0))  # the startup file runs in every generation
    finally:
        stop(k)
