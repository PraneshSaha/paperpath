"""Live Modal smoke test (docs/phases/M9a.md §9.3 acceptance gate). Run it yourself, with your own token:

    uv run python scripts/modal_smoke.py

It uses the token saved in PaperPath (Preferences → Compute), or MODAL_TOKEN_ID / MODAL_TOKEN_SECRET if set.
CPU-only sandboxes, a few minutes in total: it costs cents. It uses a fresh, throwaway install id, so it can
never touch the sandboxes of your real PaperPath. It prints PASS/FAIL per rule and the cost; exit code 0
only if every check passed.

What it checks, through the same adapter and wrapper PaperPath uses:
  1. the token works (and names the workspace)
  2. a run: image → folder on the Volume → sandbox tagged at creation → log and state read from the Volume →
     exit code from state.json → outputs come back
  3. reattach: a fresh client finds a running sandbox by its tags alone and reads its log
  4. stop: SIGTERM to the wrapper → state "cancelled" (or, if the exec hangs, terminate) → ended within 45 s
  5. Modal's own timeout ends a sandbox at or before its deadline, leaving no state.json (→ timed_out)
  6. the sweep: listing by this install's tag finds only its own sandboxes; another install's is untouched
  7. nothing the run wrote contains the token
  8. M9a-4: a sandbox that reserves less than its limit (⅛ core, 1 GiB reserved; 0.5 core, 2 GiB at most) runs, and
     can use memory above what it reserved

With `--session` it runs the notebook-session check instead (scripts/modal_session_check.py; add `--fake` for
the dry run).
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from paperpath.runners import envs, machines, modal_client, remote  # noqa: E402
from paperpath.runners.modal_client import VOL, ModalClient, ModalError  # noqa: E402

results: list[tuple[str, bool, str]] = []
started: dict[str, float] = {}  # sandbox id → created at (for the cost line)


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""), flush=True)
    return ok


FAKE = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--fake" else None  # checks this script offline


def client(tid: str, sec: str) -> ModalClient:
    if FAKE:
        from paperpath.runners.fake_modal import FakeModal

        return FakeModal(Path(FAKE), tid, sec)  # type: ignore[return-value]
    return ModalClient(tid, sec)


def token() -> tuple[str, str]:
    if FAKE:
        from paperpath.runners import fake_modal

        return fake_modal.TOKEN_ID, fake_modal.TOKEN_SECRET
    tid, sec = os.environ.get("MODAL_TOKEN_ID"), os.environ.get("MODAL_TOKEN_SECRET")
    if tid and sec:
        return tid, sec
    from paperpath.services import remote_runs
    from paperpath.services import secrets as pp_secrets

    tid, sec = (
        pp_secrets.get_secret(remote_runs.SECRET_MODAL_ID),
        pp_secrets.get_secret(remote_runs.SECRET_MODAL_SECRET),
    )
    if not (tid and sec):
        sys.exit(
            "No Modal token: save one in PaperPath (Preferences → Compute) or set MODAL_TOKEN_ID / MODAL_TOKEN_SECRET."
        )
    return tid, sec


def run_dir(tmp: Path, rid: str, code: str, timeout_s: float) -> Path:
    d = tmp / rid
    d.mkdir()
    (d / "main.py").write_text(code)
    (d / remote.WRAPPER_NAME).write_text(remote.WRAPPER)
    cmd = [client_python(), "main.py"]
    (d / "run.json").write_text(
        json.dumps(remote.run_json(cmd, {"PATH": "/usr/local/bin:/usr/bin:/bin"}, timeout_s, None))
    )
    return d


def client_python() -> str:
    return sys.executable if FAKE else ModalClient.python


SMOKE_MACHINE = machines.modal_machine(
    {"gpu": "", "cpu": 0.5, "memory_gib": 2}
)  # the cheapest that shows request < limit


def start(cl: ModalClient, install: str, image: object, tmp: Path, code: str, *, wrapper_timeout: float,
          sandbox_timeout: int, other_install: str | None = None) -> tuple[str, str]:  # fmt: skip
    rid = "run-" + secrets.token_hex(6)
    d = run_dir(tmp, rid, code, wrapper_timeout)
    cl.upload(install, d, f"runs/{rid}")
    tags = {"paperpath": other_install or install, "run": rid}
    req = machines.modal_request(SMOKE_MACHINE)  # what PaperPath reserves for this machine
    sid = cl.create(install=install, image=image, args=[cl.python, f"{VOL}/runs/{rid}/{remote.WRAPPER_NAME}", "run.json"],
                    workdir=f"{VOL}/runs/{rid}", tags=tags, timeout=sandbox_timeout, gpu=None,
                    cpu=(req[0], SMOKE_MACHINE["cpu"]), memory=(req[1], SMOKE_MACHINE["memory_gib"] * 1024))  # fmt: skip
    started[sid] = time.time()
    return rid, sid


def state(cl: ModalClient, install: str, rid: str) -> dict | None:
    raw = cl.read(install, f"runs/{rid}/state.json")
    return json.loads(raw) if raw else None


def wait_state(cl: ModalClient, install: str, rid: str, limit: float) -> dict | None:
    t0 = time.time()
    while time.time() - t0 < limit:
        st = state(cl, install, rid)
        if st:
            return st
        time.sleep(2)
    return None


def main() -> int:
    import logging  # SDK error class names (never their text) show up here, for diagnosis

    logging.basicConfig(level=logging.WARNING, format="  (%(message)s)")
    logging.getLogger("paperpath.runners.modal_client").setLevel(logging.INFO)
    tid, sec = token()
    install = secrets.token_hex(6)  # throwaway: never your PaperPath's install id
    other = secrets.token_hex(6)
    print(f"Modal smoke test · throwaway install {install} · Volume paperpath-{install}\n", flush=True)
    cl = client(tid, sec)
    tmp = Path(tempfile.mkdtemp(prefix="pp-modal-smoke-"))
    sids: list[str] = []
    try:
        # 1
        try:
            ws = cl.hello()
            check("token works", True, f"workspace {ws}" if ws else "workspace name not readable")
        except ModalError as e:
            check("token works", False, str(e))
            return 1
        try:
            image = cl.build_image([])
            check(f"an image builds (debian_slim, Python {envs.PYTHON_VERSION})", True)
        except ModalError as e:
            check("an image builds", False, str(e))
            return 1

        # 2 a run end to end
        code = ("from pathlib import Path\nimport time\nfor i in range(3):\n    print('step', i, flush=True)\n    time.sleep(1)\n"
                "Path('outputs').mkdir(exist_ok=True)\nPath('outputs/result.txt').write_text('ok')\n")  # fmt: skip
        rid, sid = start(cl, install, image, tmp, code, wrapper_timeout=60, sandbox_timeout=180)
        sids.append(sid)
        st = wait_state(cl, install, rid, 150)
        check("a run finishes and its state is on the Volume", bool(st), json.dumps(st))
        check("exit code comes from state.json", bool(st) and st.get("returncode") == 0)
        log = (cl.read(install, f"runs/{rid}/log.txt") or b"").decode()
        check("its log is read from the Volume", "step 2" in log, log.strip().replace("\n", " | ")[:120])
        files = cl.listdir(install, f"runs/{rid}/outputs")
        check("outputs come back", any(p.endswith("outputs/result.txt") for p, _ in files), str(files))
        time.sleep(5)
        check("the sandbox ends with its main process", cl.poll(sid) is not None)
        check("os.setsid() didn't stop the wrapper (session leader)", "Operation not permitted" not in log)

        # 3 reattach by tags, 4 stop
        rid2, sid2 = start(cl, install, image, tmp, "import time\nprint('long', flush=True)\ntime.sleep(300)\n",
                           wrapper_timeout=240, sandbox_timeout=300)  # fmt: skip
        sids.append(sid2)
        time.sleep(15)
        fresh = client(tid, sec)
        found = fresh.find({"paperpath": install, "run": rid2})
        check(
            "reattach: a fresh client finds the sandbox by its tags",
            [x.id for x in found] == [sid2],
            str([x.id for x in found]),
        )
        # what Stop in PaperPath does: SIGTERM through an exec, given up on after EXEC_WAIT_S, and if it
        # didn't get through, end the sandbox through the API (the exec hung for the whole run once, M9a-4)
        t0 = time.time()
        delivered = modal_client.signal(fresh, sid2, modal_client.stop_argv(rid2))
        if not delivered:
            fresh.terminate(sid2)
        st2 = wait_state(fresh, install, rid2, 45) if delivered else None
        ended_at = None
        while time.time() - t0 < 60:
            if fresh.poll(sid2) is not None:
                ended_at = time.time() - t0
                break
            time.sleep(1)
        how = (f"SIGTERM delivered, state {json.dumps(st2)}" if delivered
               else f"the exec didn't return within {modal_client.EXEC_WAIT_S:.0f} s, so the sandbox was terminated")  # fmt: skip
        check("stop: the run ends within 45 s", ended_at is not None and ended_at < 45
              and (not delivered or bool(st2 and st2.get("cancelled"))),
              f"{how}; sandbox ended after {ended_at if ended_at is None else round(ended_at)} s")  # fmt: skip
        fresh.terminate(sid2)
        check("stop: the sandbox is ended", fresh.poll(sid2) is not None)

        # 5 Modal's own timeout (the wrapper's is longer here on purpose)
        rid3, sid3 = start(
            cl, install, image, tmp, "import time\ntime.sleep(600)\n", wrapper_timeout=600, sandbox_timeout=30
        )
        sids.append(sid3)
        t0 = time.time()
        while cl.poll(sid3) is None and time.time() - t0 < 120:
            time.sleep(3)
        took = time.time() - started[sid3]
        check("Modal ends a sandbox at its timeout (at or before the deadline)", cl.poll(sid3) is not None and took < 30 + 60,
              f"ended after {took:.0f} s for a 30 s timeout")  # fmt: skip
        time.sleep(8)
        check("…leaving no state.json (PaperPath records timed_out)", state(cl, install, rid3) is None)

        # 6 the sweep only sees this install's sandboxes
        _, mine = start(
            cl,
            install,
            image,
            tmp,
            "import time\ntime.sleep(120)\n",
            wrapper_timeout=110,
            sandbox_timeout=150,
        )
        _, theirs = start(cl, install, image, tmp, "import time\ntime.sleep(120)\n", wrapper_timeout=110, sandbox_timeout=150,
                          other_install=other)  # fmt: skip
        sids += [mine, theirs]
        time.sleep(10)
        ours = {x.id for x in cl.find({"paperpath": install}) if x.returncode is None}
        check("sweep: listing by this install's tag finds its sandbox, not another install's", mine in ours and theirs not in ours,
              f"ours={sorted(ours)}")  # fmt: skip
        for x in ours:
            cl.terminate(x)
        time.sleep(3)
        check("sweep: another install's sandbox is untouched", cl.poll(theirs) is None)

        # 8 request below the limit, and memory used above the request (Fable 7)
        mem = "b = bytearray(1536 * 1024 * 1024)\nb[::4096] = b'x' * len(b[::4096])\nprint('held 1.5 GiB', flush=True)\n"
        rid4, sid4 = start(cl, install, image, tmp, mem, wrapper_timeout=90, sandbox_timeout=150)
        sids.append(sid4)
        st4 = wait_state(cl, install, rid4, 140)
        log4 = (cl.read(install, f"runs/{rid4}/log.txt") or b"").decode()
        check("a sandbox reserving less than its limit runs and uses 1.5 GiB of its 2 GiB (1 GiB reserved)",
              bool(st4) and st4.get("returncode") == 0 and "held 1.5 GiB" in log4,
              f"{json.dumps(st4)} {log4.strip()[-120:]}")  # fmt: skip

        # 7 the token never lands in what a run writes
        blobs = [
            cl.read(install, f"runs/{r}/{f}") or b""
            for r in (rid, rid2, rid3, rid4)
            for f in ("log.txt", "run.json", "state.json")
        ]
        check(
            "nothing the runs wrote contains the token",
            not any(tid.encode() in b or sec.encode() in b for b in blobs),
        )
    finally:
        for s in sids:  # end everything this script started
            with contextlib.suppress(ModalError):
                cl.terminate(s)
        for r in [p.name for p in tmp.iterdir() if p.is_dir()]:
            cl.remove(install, f"runs/{r}")
    secs = sum(min(time.time(), t + 300) - t for t in started.values())
    print(
        f"\nAbout {secs:.0f} sandbox-seconds on CPU: at most ${secs * machines.modal_rates(SMOKE_MACHINE)['per_s']:.3f} at the published rates."
    )
    print(
        f"The empty Volume paperpath-{install} is left on your account; delete it with `modal volume delete paperpath-{install}` if you like."
    )
    failed = [n for n, ok, _ in results if not ok]
    print(
        f"\n{len(results) - len(failed)}/{len(results)} passed"
        + (f"; failed: {', '.join(failed)}" if failed else "")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    if "--session" in sys.argv:  # the notebook-session check (M9b-3): scripts/modal_session_check.py
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from modal_session_check import main as session_main

        sys.exit(session_main(fake="--fake" in sys.argv))
    sys.exit(main())
