"""The Modal notebook-session check (docs/phases/M9b.md §9b.4a, §9b.7, M9b-3), run from modal_smoke.py:

    uv run python scripts/modal_smoke.py --session          # live: ONE small CPU sandbox for about 10 minutes
    uv run python scripts/modal_smoke.py --session --fake   # dry run: FakeModal, nothing leaves this Mac

It starts PaperPath itself (in-process, on a scratch data folder, so your library and your sandboxes are never
touched: the sandbox is tagged with that folder's own install id), using the Modal token saved in PaperPath.
Then: a session on a small CPU machine (15 min idle limit, 30 min deadline: a few cents at most); a cell that
prints a timestamped line every 0.5 s for 20 s, and the time from each print in the sandbox to PaperPath
applying it to the notebook (p50 / p95 / max; Modal's clocks are NTP-synced, not corrected); how long one
read of state.json and one listing of the session folder take from here; Push files and Pull outputs;
PaperPath restarting mid-session (a fresh stdin writer, whose index must jump past the old one's, spike F5);
Stop. The numbers are printed and saved to ~/.paperpath/spikes/ (the dry run's into its scratch folder).
Every sandbox of the scratch install is ended in every case.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TICKS = 40
CELL = (
    "import time\n"
    f"for i in range({TICKS}):\n"
    "    print(f'tick {i} {time.time():.6f}', flush=True)\n"
    "    time.sleep(0.5)\n"
)
TICK = re.compile(r"tick (\d+) (\d+\.\d+)")
MACHINE = {"gpu": "", "cpu": 1, "memory_gib": 2}
SESSION = {"idle_minutes": 15, "deadline_minutes": 30}

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def _wait(f: Any, timeout: float, every: float = 0.5) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = f()
        if v:
            return v
        time.sleep(every)
    return None


def _stats(xs: list[float]) -> dict[str, Any]:
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    q = statistics.quantiles(xs, n=20) if len(xs) >= 2 else xs
    return {
        "n": len(xs),
        "p50": round(statistics.median(xs), 3),
        "p95": round(q[-1], 3),
        "max": round(xs[-1], 3),
    }


def main(fake: bool) -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT / "scripts"))
    work = Path(tempfile.mkdtemp(prefix="pp-modal-session-"))
    print(
        f"Modal notebook-session check{' (dry run: FakeModal)' if fake else ''}\nscratch folder: {work}\n",
        flush=True,
    )
    if fake:
        import keyring
        from runpod_session_check import _MemoryKeyring

        keyring.set_keyring(_MemoryKeyring().k)
        (work / "fake-modal").mkdir()
        os.environ.update(PAPERPATH_DEV="1", PAPERPATH_MODAL_FAKE=str(work / "fake-modal"))

    from fastapi.testclient import TestClient

    from paperpath.app import create_guarded_app
    from paperpath.config import Settings
    from paperpath.runners import base
    from paperpath.services import notebooks as nbs
    from paperpath.services import remote_runs, secrets

    if not fake and not secrets.get_secret(remote_runs.SECRET_MODAL_ID):
        sys.exit("No Modal token: save one in PaperPath (Preferences → Compute) first.")
    home = work / "home"
    settings = Settings(home=home, port=7878)
    install = base.install_id(home)
    print(f"scratch install id {install} (your PaperPath's sandboxes are never touched)\n", flush=True)

    applied: dict[int, float] = {}  # tick → seconds from its print in the sandbox to PaperPath applying it
    orig = nbs.set_outputs

    def recording(*a: Any, **kw: Any) -> Any:
        out = orig(*a, **kw)
        now = time.time()
        for o in a[4] if len(a) > 4 else kw.get("outputs", []):
            txt = o.get("text") if isinstance(o, dict) else None
            txt = "".join(txt) if isinstance(txt, list) else (txt or "")
            for m in TICK.finditer(txt):
                applied.setdefault(int(m.group(1)), now - float(m.group(2)))
        return out

    nbs.set_outputs = recording
    report: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "fake": fake, "install": install}
    sid = None

    def app() -> Any:
        return TestClient(create_guarded_app(settings, token="tok"), base_url="http://127.0.0.1:7878",
                          headers={"x-paperpath-token": "tok"})  # fmt: skip

    def row() -> dict[str, Any]:
        with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            r = db.execute("SELECT * FROM notebook_sessions WHERE id = ?", (sid,)).fetchone()
        out = dict(r) if r else {}
        out["ref"] = json.loads(out.get("ref_json") or "{}")
        return out

    try:
        c = app().__enter__()
        body: dict[str, Any] = {"budget": 1, "monthly_cap": 5}
        if fake:
            from paperpath.runners import fake_modal

            body.update(token_id=fake_modal.TOKEN_ID, token_secret=fake_modal.TOKEN_SECRET)
        assert c.put("/api/runners/modal", json=body).status_code == 200
        e = c.post(
            "/api/experiments", json={"title": "Modal session", "hypothesis": "", "paper_ids": []}
        ).json()["id"]
        c.put(f"/api/experiments/{e}/file", json={"path": "requirements.txt", "text": ""})
        c.put(f"/api/experiments/{e}/file", json={"path": "data.txt", "text": "first"})
        rel = c.post(f"/api/experiments/{e}/notebooks", json={"name": "latency"}).json()["path"]
        first = c.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()["cells"][0]["id"]
        cells = {"ticks": first, "read": "c-read", "write": "c-write", "count": "c-count"}
        ops = [{"op": "set_source", "id": first, "source": CELL}]
        prev = first
        for cid, src in (("c-read", "print('data:', open('data.txt').read())"),
                         ("c-write", "import pathlib\npathlib.Path('outputs/r.txt').write_text('from modal')\nn = 1\nprint('wrote')"),
                         ("c-count", "n += 1\nprint('n is', n)")):  # fmt: skip
            ops.append({"op": "insert", "after": prev, "type": "code", "id": cid, "source": src})
            prev = cid
        c.patch(f"/api/experiments/{e}/notebook", params={"path": rel}, json={"ops": ops})

        def nb(cl: Any) -> dict[str, Any]:
            return cl.get(f"/api/experiments/{e}/notebook", params={"path": rel}).json()

        def out(cl: Any, cid: str) -> str:
            cell = next(x for x in nb(cl)["cells"] if x["id"] == cid)
            return "".join(o.get("text", "") for o in cell.get("outputs") or [])

        def run(cl: Any, cid: str) -> None:
            r = cl.post(f"/api/experiments/{e}/notebook/run", params={"path": rel}, json={"cells": [cid]})
            assert r.status_code == 200, r.text

        est = c.post("/api/runs/estimate", json={"owner": {"kind": "experiment", "id": e}, "provider": "modal",
                                                 "machine": MACHINE, "session": SESSION}).json()  # fmt: skip
        if not check("the session estimate is ok", bool(est.get("ok")), f"{est.get('machine_name')}, "
                     f"${est.get('price_per_hr')}/hr, at most ${est.get('total')}" if est.get("ok") else str(est)):  # fmt: skip
            return 1
        r = c.post(f"/api/experiments/{e}/notebook/kernel", params={"path": rel}, json={
            "runner_id": "modal", "confirm": {"machine": est["machine"], "budget": est["budget"], "total": est["total"],
                                              "session": SESSION}})  # fmt: skip
        if not check("the kernel starts", r.status_code == 200, r.text[:300]):
            return 1
        sid = r.json()["id"]
        last = [""]

        def ready() -> bool:
            k = nb(c)["kernel"] or {}
            if k.get("step") and k["step"] != last[0]:
                last[0] = k["step"]
                print(f"      … {k['step']}", flush=True)
            return k.get("status") in ("idle", "failed", "lost")

        t0 = time.monotonic()
        _wait(ready, 20 * 60, 1.0)
        k = nb(c)["kernel"] or {}
        if not check("the kernel is ready in the sandbox", k.get("status") == "idle",
                     f"{time.monotonic() - t0:.0f} s to start (image build included), sandbox {row()['ref'].get('sandbox_id')}"
                     if k.get("status") == "idle" else str(k)):  # fmt: skip
            return 1
        report["start_s"] = round(time.monotonic() - t0, 1)

        run(c, cells["ticks"])
        _wait(lambda: len(applied) >= TICKS, 180, 0.25)
        report["output_latency_s"] = st = {**_stats(list(applied.values())), "of": TICKS}
        check("every printed line reached the notebook", len(applied) == TICKS, f"{len(applied)} of {TICKS}")
        print(f"      output latency (print in the sandbox → applied in PaperPath): p50 {st.get('p50')} s · "
              f"p95 {st.get('p95')} s · max {st.get('max')} s", flush=True)  # fmt: skip

        # what one poll costs from here: a read of state.json vs one listing of the session folder
        cl = remote_runs.modal_adapter()
        vol = f"{install}-sessions"
        reads, lists = [], []
        for _ in range(8):
            t = time.monotonic()
            cl.read(vol, f"{sid}/state.json", 64 * 1024)
            reads.append(time.monotonic() - t)
            t = time.monotonic()
            cl.top(vol, sid)
            lists.append(time.monotonic() - t)
        report["state_read_s"], report["folder_list_s"] = _stats(reads), _stats(lists)
        print(f"      one read of state.json: p50 {report['state_read_s']['p50']} s · one listing: p50 "
              f"{report['folder_list_s']['p50']} s", flush=True)  # fmt: skip

        # Push files (over stdin) and Pull outputs (through the Volume)
        c.put(f"/api/experiments/{e}/file", json={"path": "data.txt", "text": "second"})
        t = time.monotonic()
        r = c.post(f"/api/experiments/{e}/notebook/kernel/push", params={"path": rel})
        check(
            "Push files sends what changed",
            r.status_code == 200 and "data.txt" in r.json().get("files", []),
            r.text[:200],
        )
        run(c, cells["read"])
        ok = _wait(lambda: "data: second" in out(c, cells["read"]), 120, 1.0)
        report["push_then_read_s"] = round(time.monotonic() - t, 1)
        check("the kernel sees the pushed file", bool(ok), out(c, cells["read"])[:200])
        run(c, cells["write"])
        _wait(lambda: "wrote" in out(c, cells["write"]), 120, 1.0)
        t = time.monotonic()
        r = c.post(f"/api/experiments/{e}/notebook/kernel/pull", params={"path": rel})
        report["pull_s"] = round(time.monotonic() - t, 1)
        got = home / "experiments" / e / "sessions" / sid / "outputs" / "r.txt"
        check("Pull outputs brings outputs/ home", r.status_code == 200 and got.is_file() and got.read_text() == "from modal",
              f"{r.text[:200]} in {report['pull_s']} s")  # fmt: skip

        # PaperPath restarts mid-session: a fresh stdin writer must still reach the same kernel
        before = row().get("stdin_index")
        c.__exit__(None, None, None)
        remote_runs._ADAPTERS.clear()
        c = app().__enter__()
        _wait(lambda: (nb(c)["kernel"] or {}).get("status") == "idle", 120, 1.0)
        t = time.monotonic()
        run(c, cells["count"])
        ok = _wait(lambda: "n is 2" in out(c, cells["count"]), 180, 1.0)
        report["after_restart_s"] = round(time.monotonic() - t, 1)
        check("after PaperPath restarts, the same kernel answers", bool(ok),
              f"stdin index {before} → {row().get('stdin_index')}, {report['after_restart_s']} s")  # fmt: skip

        t = time.monotonic()
        assert c.post(f"/api/experiments/{e}/notebook/kernel/stop", params={"path": rel}).status_code == 200
        done = _wait(lambda: row()["ref"].get("terminated"), 240, 1.0)
        report["stop_s"] = round(time.monotonic() - t, 1)
        s = row()
        check("Stop ends the kernel, brings outputs/ home and ends the sandbox",
              bool(done) and s.get("end_reason") == "stopped", f"{s.get('end_reason')}, pulled {s['ref'].get('pulled')}, "
              f"{report['stop_s']} s")  # fmt: skip
        report["cost_usd"] = s.get("cost_actual")
        print(f"      cost of the session: ${s.get('cost_actual') or 0:.4f}", flush=True)
        c.__exit__(None, None, None)
    finally:
        nbs.set_outputs = orig
        with contextlib.suppress(Exception):  # in every case: the scratch install's sandboxes go
            cl = remote_runs.modal_adapter()
            left = [x for x in cl.find({"paperpath": install}) if x.returncode is None]
            for x in left:
                cl.terminate(x.id)
            check("nothing is left running", True, f"{len(left)} ended now" if left else "none left")
        report["checks"] = [{"name": n, "ok": ok, "detail": d} for n, ok, d in results]
        where = work if fake else Path.home() / ".paperpath" / "spikes"
        where.mkdir(parents=True, exist_ok=True)
        dest = where / f"modal-session-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        dest.write_text(json.dumps(report, indent=2))
        failed = [n for n, ok, _ in results if not ok]
        print(
            f"\n{len(results) - len(failed)}/{len(results)} passed."
            + (f" Failed: {', '.join(failed)}" if failed else "")
        )
        print(f"Saved: {dest}")
    return 1 if [n for n, ok, _ in results if not ok] else 0
