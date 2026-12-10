"""SSH and RunPod runs (docs/phases/M6.md §1.2–1.3): runner records, RunPod settings and spend, and the
remote run lifecycle — provision (RunPod) → upload → env → start detached → follow → collect → terminate.

`follow()` only needs the run row (remote_ref_json), so a server restart reattaches to runs still going.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from paperpath.runners import envs, proc, remote, runpod, workspace
from paperpath.services import impl, secrets

log = logging.getLogger(__name__)

SECRET_RUNPOD = "runner:runpod"
RUNPOD_ID = "runpod"
LIVE = ("queued", "provisioning", "running")
POLL_S = 1.5
TB_SYNC_S = 30.0


class RunnerError(impl.ImplError):
    pass


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _j(v: str | None, d: Any = None) -> Any:
    return json.loads(v) if v else d


# ---- runner records -----------------------------------------------------------------------------------
def runner_row(c: sqlite3.Connection, rid: str) -> dict[str, Any]:
    r = c.execute(
        "SELECT id, kind, name, config_json, secret_ref, is_default, is_archived FROM runners WHERE id = ?",
        (rid,),
    ).fetchone()
    if r is None:
        raise RunnerError("That runner doesn't exist.", 404)
    return {"id": r[0], "kind": r[1], "name": r[2], "config": _j(r[3], {}), "secret_ref": r[4],
            "is_default": bool(r[5]), "is_archived": bool(r[6])}  # fmt: skip


def runner_list(c: sqlite3.Connection) -> list[dict[str, Any]]:
    ids = [
        r[0]
        for r in c.execute(
            "SELECT id FROM runners WHERE is_archived = 0 ORDER BY is_default DESC, kind, name"
        )
    ]
    out = []
    for i in ids:
        r = runner_row(c, i)
        r.pop("secret_ref")
        if r["kind"] == "runpod":
            r["has_key"] = secrets.get_secret(SECRET_RUNPOD) is not None
        out.append(r)
    return out


def _ssh_config(body: dict[str, Any]) -> dict[str, Any]:
    t = remote.Target(
        host=str(body.get("host") or "").strip(),
        user=(body.get("user") or "").strip() or None,
        port=int(body["port"]) if body.get("port") else None,
        key_path=(body.get("key_path") or "").strip() or None,
        remote_dir=(body.get("remote_dir") or ".paperpath-remote").strip(),
    )
    return {
        "host": t.host,
        "user": t.user,
        "port": t.port,
        "key_path": t.key_path,
        "remote_dir": t.remote_dir,
    }


def add_ssh(c: sqlite3.Connection, body: dict[str, Any]) -> str:
    try:
        cfg = _ssh_config(body)
    except remote.RemoteError as e:
        raise RunnerError(str(e), 422) from None
    rid = "ssh-" + uuid.uuid4().hex[:10]
    name = (body.get("name") or "").strip()[:80] or (f"{cfg['user']}@" if cfg["user"] else "") + cfg["host"]
    c.execute(
        "INSERT INTO runners(id, kind, name, config_json, is_default, created_at) VALUES (?,?,?,?,0,?)",
        (rid, "ssh", name, json.dumps(cfg), _now()),
    )
    return rid


def update_ssh(c: sqlite3.Connection, rid: str, body: dict[str, Any]) -> None:
    r = runner_row(c, rid)
    if r["kind"] != "ssh":
        raise RunnerError("Only SSH hosts are edited here.", 409)
    try:
        cfg = _ssh_config({**r["config"], **body})
    except remote.RemoteError as e:
        raise RunnerError(str(e), 422) from None
    cfg["last_test"] = None
    name = (body.get("name") or r["name"]).strip()[:80]
    c.execute("UPDATE runners SET name = ?, config_json = ? WHERE id = ?", (name, json.dumps(cfg), rid))


def remove_runner(c: sqlite3.Connection, rid: str) -> str:
    """Runners with runs are archived (their runs keep their history); others are deleted."""
    r = runner_row(c, rid)
    if r["kind"] == "local":
        raise RunnerError("The local runner can't be removed.", 409)
    if c.execute(
        "SELECT 1 FROM impl_runs WHERE runner_id = ? AND status IN ('queued','provisioning','running')",
        (rid,),
    ).fetchone():
        raise RunnerError("A run is going on this runner: stop it first.", 409)
    if r["is_default"]:
        c.execute("UPDATE runners SET is_default = 0 WHERE id = ?", (rid,))
        c.execute("UPDATE runners SET is_default = 1 WHERE id = 'local'")
    c.execute("UPDATE impl_workspaces SET runner_id = NULL WHERE runner_id = ?", (rid,))
    if c.execute("SELECT 1 FROM impl_runs WHERE runner_id = ? LIMIT 1", (rid,)).fetchone():
        c.execute("UPDATE runners SET is_archived = 1 WHERE id = ?", (rid,))
        out = "archived"
    else:
        c.execute("DELETE FROM runners WHERE id = ?", (rid,))
        out = "deleted"
    if r["kind"] == "runpod":
        secrets.delete_secret(SECRET_RUNPOD)
    return out


def set_default(c: sqlite3.Connection, rid: str) -> None:
    r = runner_row(c, rid)
    if r["is_archived"]:
        raise RunnerError("That runner was removed.", 409)
    c.execute("UPDATE runners SET is_default = 0 WHERE is_default = 1")
    c.execute("UPDATE runners SET is_default = 1 WHERE id = ?", (rid,))


def _save_config(c: sqlite3.Connection, rid: str, cfg: dict[str, Any]) -> None:
    c.execute("UPDATE runners SET config_json = ? WHERE id = ?", (json.dumps(cfg), rid))


def _probe_message(info: dict[str, Any]) -> str:
    """ "Connected: Linux x86_64 · Python 3.12.3 · uv 0.11.2 · 412 GB free. GPU: NVIDIA A100 80GB." """
    facts = [info.get("os"), info.get("python"), " ".join((info.get("uvv") or "").split()[:2]) or None]
    try:
        free = int(info.get("free_kb") or "")
        facts.append(f"{free / 1024**2:.0f} GB free" if free >= 1024**2 else f"{free / 1024:.0f} MB free")
    except ValueError:
        pass
    head = (
        "Connected: " if info["ok"] else "Connected, but " + "; ".join(info["problems"]) + ". Found: "
    ) + " · ".join(f for f in facts if f)
    gpus = f" GPU: {', '.join(info['gpus'])}." if info["gpus"] else " No NVIDIA GPU (CPU runs only)."
    return head + "." + gpus


async def test_runner(db: Any, home: Path, rid: str) -> dict[str, Any]:
    with db.read() as c:
        r = runner_row(c, rid)
    if r["kind"] == "ssh":
        try:
            info = await remote.probe(remote.Target.from_config(r["config"]))
            res = {"ok": info["ok"], "info": info, "message": _probe_message(info)}
        except remote.RemoteError as e:
            res = {"ok": False, "message": str(e)}
    elif r["kind"] == "runpod":
        try:
            async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
                gpus = await cl.gpus()
            res = {"ok": True, "message": f"RunPod accepted the key. {len(gpus)} GPU types are offered."}
        except runpod.RunPodError as e:
            res = {"ok": False, "message": str(e)}
    else:
        raise RunnerError("Test the local runner from its own card.", 409)
    async with db.write() as c:
        cfg = runner_row(c, rid)["config"]
        cfg["last_test"] = {**res, "at": _now()}
        _save_config(c, rid, cfg)
    return res


# ---- RunPod settings and spend ------------------------------------------------------------------------
RUNPOD_DEFAULTS = {
    "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE",
    "budget": runpod.DEFAULT_BUDGET, "monthly_cap": runpod.DEFAULT_MONTHLY_CAP,
}  # fmt: skip


def runpod_settings(c: sqlite3.Connection) -> dict[str, Any]:
    r = c.execute("SELECT config_json FROM runners WHERE id = ? AND is_archived = 0", (RUNPOD_ID,)).fetchone()
    cfg = {**RUNPOD_DEFAULTS, **(_j(r[0], {}) if r else {})}
    key = secrets.get_secret(SECRET_RUNPOD)
    return {**cfg, "enabled": r is not None, "has_key": key is not None, "key_hint": secrets.mask(key),
            "month": runpod.month_key(), "month_spent": month_spent(c), "public_key": None}  # fmt: skip


def save_runpod(c: sqlite3.Connection, body: dict[str, Any]) -> None:
    """Key (write-only) and defaults. The runner row appears with the first save."""
    if body.get("api_key"):
        k = str(body["api_key"]).strip()
        if len(k) < 8 or any(ch.isspace() for ch in k):
            raise RunnerError("That doesn't look like a RunPod API key.", 422)
        secrets.set_secret(SECRET_RUNPOD, k)
    cur = c.execute("SELECT config_json, is_archived FROM runners WHERE id = ?", (RUNPOD_ID,)).fetchone()
    cfg = {**RUNPOD_DEFAULTS, **(_j(cur[0], {}) if cur else {})}
    for k in ("gpu_id", "cloud"):
        if body.get(k):
            cfg[k] = str(body[k])
    if cfg["cloud"] not in ("SECURE", "COMMUNITY"):
        raise RunnerError("Cloud is SECURE or COMMUNITY.", 422)
    if body.get("count") is not None:
        cfg["count"] = max(1, min(8, int(body["count"])))
    for k, hi in (("budget", 500.0), ("monthly_cap", 5000.0)):
        if body.get(k) is not None:
            v = float(body[k])
            if not 0 < v <= hi:
                raise RunnerError(
                    f"The {'run budget' if k == 'budget' else 'monthly cap'} must be between $0 and ${hi:.0f}.",
                    422,
                )
            cfg[k] = round(v, 2)
    if cur is None:
        c.execute(
            "INSERT INTO runners(id, kind, name, config_json, secret_ref, is_default, created_at) VALUES (?,?,?,?,?,0,?)",
            (RUNPOD_ID, "runpod", "RunPod", json.dumps(cfg), SECRET_RUNPOD, _now()),
        )
    else:
        c.execute(
            "UPDATE runners SET config_json = ?, is_archived = 0 WHERE id = ?", (json.dumps(cfg), RUNPOD_ID)
        )
    if cfg["monthly_cap"]:
        c.execute(
            "INSERT INTO spend_ledger(month, runpod_usd, cap_usd) VALUES (?, 0, ?) ON CONFLICT(month) DO UPDATE SET cap_usd = excluded.cap_usd",
            (runpod.month_key(), cfg["monthly_cap"]),
        )


def month_spent(c: sqlite3.Connection) -> float:
    r = c.execute("SELECT runpod_usd FROM spend_ledger WHERE month = ?", (runpod.month_key(),)).fetchone()
    live = c.execute(
        "SELECT COALESCE(SUM(cost_actual), 0) FROM impl_runs WHERE status IN ('provisioning','running') AND runner_id = ?",
        (RUNPOD_ID,),
    ).fetchone()[0]
    return round((r[0] if r else 0.0) + float(live or 0), 4)


def add_spend(c: sqlite3.Connection, usd: float) -> None:
    c.execute(
        "INSERT INTO spend_ledger(month, runpod_usd) VALUES (?, ?) ON CONFLICT(month) DO UPDATE SET runpod_usd = runpod_usd + excluded.runpod_usd",
        (runpod.month_key(), round(usd, 4)),
    )


async def estimate(db: Any, level_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The confirmation's numbers for a RunPod run of this level (price from the live catalog)."""
    with db.read() as c:
        s = runpod_settings(c)
        lv = impl._ctx(c, level_id)
    gpu_id = str(body.get("gpu_id") or s["gpu_id"])
    count = max(1, min(8, int(body.get("count") or s["count"])))
    cloud = str(body.get("cloud") or s["cloud"]).upper()
    budget = float(body.get("budget") or s["budget"])
    if not s["has_key"]:
        raise RunnerError("Add your RunPod API key in Preferences → Compute first.", 409)
    try:
        async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
            gpus = await cl.gpus()
    except runpod.RunPodError as e:
        raise RunnerError(str(e), 502) from None
    g = next((x for x in gpus if x["id"] == gpu_id), None)
    if g is None:
        raise RunnerError(f"RunPod doesn't offer {gpu_id} right now.", 409)
    per = g["secure"] if cloud == "SECURE" else g["community"]
    timeout = min(impl.MAX_TIMEOUT, lv["timeout_s"] or impl.TIMEOUTS[lv["level"]])
    price, max_h, total, reason = runpod.plan_run(
        price_per_gpu=float(per or 0), count=count, run_timeout_s=timeout, budget=budget,
        month_spent=s["month_spent"], monthly_cap=float(s["monthly_cap"]),
    )  # fmt: skip
    return {"gpu_id": gpu_id, "gpu_name": g["name"], "count": count, "cloud": cloud, "price_per_hr": price,
            "max_minutes": round(max_h * 60), "total": total, "budget": budget, "month_spent": s["month_spent"],
            "monthly_cap": s["monthly_cap"], "ok": reason is None, "reason": reason, "gpus": gpus}  # fmt: skip


# ---- choosing a runner --------------------------------------------------------------------------------
def set_workspace_runner(c: sqlite3.Connection, level_id: str, runner_id: str | None) -> None:
    lv = impl._ctx(c, level_id)
    if runner_id:
        r = runner_row(c, runner_id)
        if r["is_archived"]:
            raise RunnerError("That runner was removed.", 409)
    c.execute("UPDATE impl_workspaces SET runner_id = ? WHERE id = ?", (runner_id, lv["workspace_id"]))


def runner_for(c: sqlite3.Connection, workspace_id: str) -> dict[str, Any]:
    r = c.execute("SELECT runner_id FROM impl_workspaces WHERE id = ?", (workspace_id,)).fetchone()
    rid = r[0] if r and r[0] else None
    if rid:
        with contextlib.suppress(RunnerError):
            row = runner_row(c, rid)
            if not row["is_archived"]:
                return row
    d = c.execute("SELECT id FROM runners WHERE is_default = 1 AND is_archived = 0").fetchone()
    return runner_row(c, d[0] if d else "local")


# ---- the run ------------------------------------------------------------------------------------------
def _target(home: Path, ref: dict[str, Any]) -> remote.Target:
    if ref["kind"] == "ssh":
        return remote.Target.from_config(ref["target"])
    t = ref["target"]
    return remote.Target(
        host=t["host"], user=t["user"], port=t["port"], key_path=str(runpod.app_key(home)),
        remote_dir=t["remote_dir"], host_keys="accept-new", known_hosts=str(runpod.known_hosts(home, ref["pod_id"])),
    )  # fmt: skip


async def _set_ref(db: Any, rid: str, ref: dict[str, Any], **cols: Any) -> None:
    sets = ", ".join(f"{k} = ?" for k in cols)
    async with db.write() as c:
        c.execute(
            f"UPDATE impl_runs SET remote_ref_json = ?{', ' + sets if sets else ''} WHERE id = ?",
            (json.dumps(ref), *cols.values(), rid),
        )


def _pytest_cmd(py: str) -> list[str]:
    return [
        py,
        "-m",
        "pytest",
        "-p",
        "_pp_report",
        "-p",
        "no:cacheprovider",
        "-q",
        "--color=no",
        "-rN",
        "tests",
    ]


class Remote:
    """Remote runs for impl.Manager (one instance, in Manager.remote)."""

    def __init__(self, mgr: impl.Manager) -> None:
        self.mgr = mgr
        self.stops: dict[str, asyncio.Event] = {}

    @property
    def rt(self) -> Any:
        return self.mgr.rt

    @property
    def home(self) -> Path:
        return self.mgr.home

    def line(self, rid: str, s: str) -> None:
        p = self.home / "runs" / rid / "log.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(s + "\n")
        self.mgr._line(rid, "run_id", s)

    # -- start --------------------------------------------------------------------------------------
    async def run(
        self, rid: str, level_id: str, kind: str, runner: dict[str, Any], confirm: dict[str, Any] | None
    ) -> str:
        db, bus = self.rt.db, self.rt.bus
        stop = self.stops.setdefault(rid, asyncio.Event())
        ref: dict[str, Any] = {"kind": runner["kind"], "runner_id": runner["id"], "run_id": rid}
        try:
            with db.read() as c:
                lv = impl._ctx(c, level_id)
                spec = impl.dataset_spec(c, self.home, lv)
            if lv["level"] == 3 and spec is None:
                raise impl.ImplError("Pick a dataset subset first (the Dataset button).")
            files = {
                rel: workspace.read_file(lv["ws_dir"], rel)
                for rel in workspace.list_files(lv["ws_dir"])
                if not rel.startswith("tests/")
            }
            tests = impl._j(lv["tests_json"], {}) if kind == "tests" else {}
            rdir = self.home / "runs" / rid
            workspace.make_run_dir(rdir, user_files=files, tests=tests)
            timeout = float(min(impl.MAX_TIMEOUT, lv["timeout_s"] or impl.TIMEOUTS[lv["level"]]))

            if runner["kind"] == "ssh":
                ref["target"] = runner["config"]
                await _set_ref(db, rid, ref, status="running", started_at=_now())
                bus.publish("impl.changed", level_id=level_id, run_id=rid, status="running")
                t = _target(self.home, ref)
                self.line(rid, f"Connecting to {t.dest}…")
            else:
                _pod, t = await self._provision(rid, level_id, ref, timeout, confirm or {}, stop)
            if stop.is_set():
                raise asyncio.CancelledError
            await self._setup(rid, t, lv, ref)
            h = lv["env_hash"]
            py = f"{{run}}/../../envs/{h}/bin/python"
            device = await remote.env_python_device(t, h, proc.DEVICE_PROBE)
            self.line(rid, f"Device on {t.host}: {device}")
            if spec:
                (rdir / "dataset.json").write_text(
                    json.dumps(await remote.push_dataset(t, spec, lambda s: self.line(rid, s)))
                )
            if kind == "train" and not (rdir / "train.py").exists():
                raise impl.ImplError("There's no train.py in this workspace to run.")
            cmd = _pytest_cmd(py) if kind == "tests" else [py, "train.py"]
            env = {
                "PATH": f"{{run}}/../../envs/{h}/bin:/usr/local/bin:/usr/bin:/bin", "VIRTUAL_ENV": f"{{run}}/../../envs/{h}",
                "PP_REPORT": "{run}/report.json", "PAPERPATH_DEVICE": device, "TB_LOGDIR": "{run}/tb",
                "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg",
            }  # fmt: skip
            if spec:
                env["PP_DATASET"] = "{run}/dataset.json"
            (rdir / "run.json").write_text(json.dumps(remote.run_json(cmd, env, timeout, None)))
            await remote.push_run(t, rdir, rid)
            if stop.is_set():
                raise asyncio.CancelledError
            await remote.start_run(t, rid, remote.qbase(t) + f"/envs/{h}/bin/python")
            ref["started"] = True
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET remote_ref_json = ?, cmd_json = ? WHERE id = ?",
                    (json.dumps(ref), json.dumps(cmd), rid),
                )
            self.line(rid, f"Running on {t.host}. You can close PaperPath: the run keeps going there.")
            return await self.follow(rid)
        except (asyncio.CancelledError, remote.RemoteError, runpod.RunPodError, impl.ImplError, OSError) as e:
            if isinstance(e, asyncio.CancelledError) and self.mgr.closing and not stop.is_set():
                raise  # PaperPath is closing: the run stays live and is reattached (or torn down) at the next start
            cancelled = isinstance(e, asyncio.CancelledError) or stop.is_set()
            msg = "Stopped." if cancelled else str(e)
            self.line(rid, msg)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET status = ?, result_json = ?, ended_at = ? WHERE id = ? AND status IN ('queued','provisioning','running')",
                    (
                        "cancelled" if cancelled else "failed",
                        json.dumps({"error": msg[:1000], "tests": []}),
                        _now(),
                        rid,
                    ),
                )
            if runner["kind"] == "runpod":
                await self._teardown(rid)
            return "cancelled" if cancelled else "failed"
        finally:
            self.stops.pop(rid, None)

    async def _setup(self, rid: str, t: remote.Target, lv: dict[str, Any], ref: dict[str, Any]) -> None:
        log_ = lambda s: self.line(rid, s)  # noqa: E731
        if ref["kind"] == "runpod":
            await remote.touch_heartbeat(t)
            await remote.ensure_uv(t, log_)
        else:
            info = await remote.probe(t)
            if not info["ok"]:
                raise remote.RemoteError(f"{t.host} isn't ready: " + "; ".join(info["problems"]) + ".")
        h = lv["env_hash"]
        if not await remote.env_ready(t, h):
            with self.rt.db.read() as c:
                pk = c.execute("SELECT packages_json FROM impl_envs WHERE hash = ?", (h,)).fetchone()
            reqs = _j(pk[0] if pk else None, []) or impl._j(lv["requirements_json"], [])
            self.line(rid, f"Installing the environment on {t.host} ({', '.join(reqs)})…")
            await remote.install_env(t, h, reqs, envs.PYTHON_VERSION, log_)
            self.line(rid, "Environment ready.")

    # -- RunPod: create the pod and wait for SSH ------------------------------------------------------
    async def _provision(
        self,
        rid: str,
        level_id: str,
        ref: dict[str, Any],
        timeout: float,
        confirm: dict[str, Any],
        stop: asyncio.Event,
    ) -> tuple[str, remote.Target]:
        db, bus = self.rt.db, self.rt.bus
        est = await estimate(db, level_id, confirm)
        if not est["ok"]:
            raise impl.ImplError(est["reason"])
        # the confirmation must have seen at least this total (prices can move between showing and starting)
        if float(confirm.get("total") or -1) + 1e-6 < est["total"]:
            raise impl.ImplError(f"The estimate changed to ${est['total']:.2f}. Check it and start again.")
        name = runpod.pod_name(rid)
        deadline = runpod.deadline_for(est["max_minutes"] / 60)
        ref.update(
            name=name,
            gpu=est["gpu_name"],
            cloud=est["cloud"],
            deadline=deadline.isoformat(),
            budget=est["budget"],
        )
        # (1) the name is saved before anything exists on RunPod
        await _set_ref(db, rid, ref, status="provisioning", started_at=_now(), price_per_hr=est["price_per_hr"],
                       cost_estimate=est["total"], budget_cap=est["budget"], deadman_deadline=deadline.isoformat(), cost_actual=0)  # fmt: skip
        bus.publish("impl.changed", level_id=level_id, run_id=rid, status="provisioning")
        self.line(rid, f"Starting a {est['gpu_name']} pod on RunPod ({est['cloud'].lower()} cloud, ${est['price_per_hr']:.2f}/hr, "
                       f"at most {est['max_minutes']} min, at most ${est['total']:.2f}).")  # fmt: skip
        env = {
            "PUBLIC_KEY": runpod.public_key(self.home), "PP_DEADMAN": runpod.DEADMAN,
            "PP_DEADLINE": str(deadline.timestamp()), "PP_IDLE_S": str(runpod.IDLE_S), "PP_GRACE_S": str(runpod.GRACE_S),
        }  # fmt: skip
        async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
            pod = await cl.create(name=name, gpu_id=est["gpu_id"], count=est["count"], cloud=est["cloud"],
                                  stop_at=deadline, env=env, args=runpod.pod_args())  # fmt: skip
            pod_id = str(pod["id"])
            ref["pod_id"] = pod_id
            await _set_ref(db, rid, ref)
            self.line(rid, f"Pod {pod_id} created; waiting for it to boot…")
            for _ in range(240):
                if stop.is_set():
                    raise asyncio.CancelledError
                pod = await cl.get(pod_id) or {}
                st = pod.get("status")
                ssh = runpod.ssh_of(pod) if st == "RUNNING" else None
                if ssh:
                    break
                if st in ("EXITED", "ERROR", "TERMINATED"):
                    raise runpod.RunPodError(f"The pod ended before it was ready ({st}).")
                await asyncio.sleep(2.5)
            else:
                raise runpod.RunPodError("The pod didn't become reachable within 10 minutes.")
        host, port, user = ssh
        ref["target"] = {"host": host, "port": port, "user": user, "remote_dir": runpod.remote_dir(pod_id)}
        await _set_ref(db, rid, ref, status="running")
        bus.publish("impl.changed", level_id=level_id, run_id=rid, status="running")
        t = _target(self.home, ref)
        for i in range(60):  # sshd inside the pod may come up a little after RUNNING
            try:
                await remote.touch_heartbeat(t)
                break
            except remote.RemoteError:
                if i == 59:
                    raise
                await asyncio.sleep(3)
        self.line(rid, f"Connected to the pod ({host}:{port}).")
        return pod_id, t

    # -- follow (also after a restart) ---------------------------------------------------------------
    async def follow(self, rid: str) -> str:
        db = self.rt.db
        with db.read() as c:
            run = impl.run_row(c, rid)
            ref = _j(
                c.execute("SELECT remote_ref_json FROM impl_runs WHERE id = ?", (rid,)).fetchone()[0], {}
            )
            price = c.execute(
                "SELECT price_per_hr, started_at FROM impl_runs WHERE id = ?", (rid,)
            ).fetchone()
        stop = self.stops.setdefault(rid, asyncio.Event())
        t = _target(self.home, ref)
        rdir = self.home / "runs" / rid
        rdir.mkdir(parents=True, exist_ok=True)
        logp = rdir / "log.txt"
        offset = int(ref.get("offset", 0))
        partial = ""
        last_tb = 0.0
        stop_sent = False
        lost_since: float | None = None
        loop = asyncio.get_running_loop()
        while True:
            if stop.is_set() and not stop_sent:
                with contextlib.suppress(remote.RemoteError):
                    await remote.stop_run(t, rid)
                    stop_sent = True
                    self.line(rid, "Stopping…")
            try:
                if ref["kind"] == "runpod":
                    await remote.touch_heartbeat(t)
                p = await remote.poll(t, rid, offset)
                if lost_since is not None:
                    self.line(rid, "Reconnected.")
                    lost_since = None
            except remote.RemoteError as e:
                if lost_since is None:
                    lost_since = loop.time()
                    self.line(rid, f"Lost the connection ({e}). The run keeps going there; retrying…")
                if stop.is_set() and loop.time() - lost_since > 30:
                    return await self._end(rid, run, t, ref, {"returncode": None, "cancelled": True, "seconds": 0},
                                           note=f"Couldn't reach {t.host} to stop the run.")  # fmt: skip
                if ref["kind"] == "runpod" and self._past_deadline(ref):
                    return await self._end(rid, run, t, ref, {"returncode": None, "timed_out": True, "seconds": 0},
                                           note="The pod reached its deadline.")  # fmt: skip
                await asyncio.sleep(min(30.0, 3 + (loop.time() - lost_since) / 4))
                continue
            if p.text:
                with logp.open("a", encoding="utf-8") as f:
                    f.write(p.text)
                chunk = partial + p.text
                lines = chunk.split("\n")
                partial = lines.pop()
                for ln in lines:
                    self.mgr._line(rid, "run_id", ln)
            offset = p.size
            if run["kind"] == "train" and loop.time() - last_tb > TB_SYNC_S:
                last_tb = loop.time()
                await self._pull_tb(t, rid, run)
            if ref["kind"] == "runpod" and price and price[0]:
                cost = runpod.cost_of(
                    float(price[0]),
                    datetime.fromisoformat(price[1].replace("Z", "+00:00")),
                    datetime.now(UTC),
                )
                async with db.write() as c:
                    c.execute("UPDATE impl_runs SET cost_actual = ? WHERE id = ?", (cost, rid))
                if cost >= float(ref.get("budget") or 1e9) and not stop.is_set():
                    self.line(rid, f"This run reached its ${ref['budget']:.2f} budget: stopping it.")
                    stop.set()
            if p.state is not None:
                if partial:
                    self.mgr._line(rid, "run_id", partial)
                return await self._end(rid, run, t, ref, p.state)
            if not p.alive and p.state is None and offset > 0:
                # the wrapper is gone without a state file (host rebooted?)
                await asyncio.sleep(3)
                p2 = await remote.poll(t, rid, offset)
                if p2.state is None and not p2.alive:
                    return await self._end(rid, run, t, ref, {"returncode": None, "seconds": 0},
                                           note=f"The run stopped on {t.host} without finishing (was the host restarted?).")  # fmt: skip
            async with db.write() as c:
                ref["offset"] = offset
                c.execute("UPDATE impl_runs SET remote_ref_json = ? WHERE id = ?", (json.dumps(ref), rid))
            if stop.is_set():
                await asyncio.sleep(POLL_S)
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), POLL_S)

    def _past_deadline(self, ref: dict[str, Any]) -> bool:
        d = ref.get("deadline")
        return isinstance(d, str) and datetime.now(UTC) > datetime.fromisoformat(d)

    async def _pull_tb(self, t: remote.Target, rid: str, run: dict[str, Any]) -> None:
        if not run.get("tb_logdir"):
            return
        dst = Path(run["tb_logdir"])
        dst.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(remote.RemoteError):
            await remote.pull(t, rid, "tb/", dst)

    async def _end(
        self,
        rid: str,
        run: dict[str, Any],
        t: remote.Target,
        ref: dict[str, Any],
        state: dict[str, Any],
        note: str | None = None,
    ) -> str:
        db, bus = self.rt.db, self.rt.bus
        rep = None
        if state.get("returncode") is not None or state.get("cancelled") or state.get("timed_out"):
            with contextlib.suppress(remote.RemoteError, OSError, ValueError):
                if await remote.pull(t, rid, "report.json", self.home / "runs" / rid / "report.json"):
                    rep = json.loads((self.home / "runs" / rid / "report.json").read_text())
            await self._pull_tb(t, rid, run)
        if state.get("missing"):
            note = note or f"The run's folder is gone from {t.host}."
        if note:
            self.line(rid, note)
        rc = state.get("returncode")
        r = proc.ProcResult(
            returncode=rc if isinstance(rc, int) else -1,
            timed_out=bool(state.get("timed_out")),
            cancelled=bool(state.get("cancelled"))
            or (self.stops.get(rid) is not None and self.stops[rid].is_set()),
            seconds=float(state.get("seconds") or 0),
        )
        status = await impl.finish_run(db, rid, r, rep)
        if note and status == "failed":
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET result_json = json_set(result_json, '$.error', ?) WHERE id = ?",
                    (note, rid),
                )
        if run["kind"] == "tests":
            await self.mgr.award_if_passed(run["level_id"], r, rep)
        if ref["kind"] == "runpod":
            await self._teardown(rid)
        self.mgr._flush_now()
        bus.publish("impl.changed", level_id=run["level_id"], run_id=rid, status=status)
        return status

    async def _teardown(self, rid: str) -> None:
        """(3) Terminate the pod; record what it cost."""
        db = self.rt.db
        with db.read() as c:
            row = c.execute(
                "SELECT remote_ref_json, price_per_hr, started_at FROM impl_runs WHERE id = ?", (rid,)
            ).fetchone()
        ref = _j(row[0], {})
        pod_id = ref.get("pod_id")
        if pod_id and not ref.get("terminated"):
            for i in range(3):
                try:
                    async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
                        await cl.terminate(pod_id)
                    ref["terminated"] = _now()
                    self.line(rid, f"Pod {pod_id} terminated.")
                    break
                except runpod.RunPodError as e:
                    if i == 2:
                        self.line(rid, f"Couldn't terminate pod {pod_id} ({e}). It stops itself by {ref.get('deadline')}, "
                                       "and PaperPath retries at its next start.")  # fmt: skip
                    await asyncio.sleep(2)
        cost = 0.0
        if row[1] and row[2]:
            cost = runpod.cost_of(
                float(row[1]), datetime.fromisoformat(row[2].replace("Z", "+00:00")), datetime.now(UTC)
            )
        async with db.write() as c:
            prev = c.execute("SELECT remote_ref_json FROM impl_runs WHERE id = ?", (rid,)).fetchone()
            billed = _j(prev[0], {}).get("billed")
            if not billed and pod_id:
                add_spend(c, cost)
                ref["billed"] = cost
            c.execute(
                "UPDATE impl_runs SET remote_ref_json = ?, cost_actual = ? WHERE id = ?",
                (json.dumps(ref), cost, rid),
            )

    # -- stop, reattach, orphans ------------------------------------------------------------------------
    def stop(self, rid: str) -> bool:
        ev = self.stops.get(rid)
        if ev is None:
            return False
        ev.set()
        return True

    async def reattach(self) -> int:
        """At start: follow remote runs that were going; tear down pods caught mid-provisioning."""
        with self.rt.db.read() as c:
            rows = c.execute(
                "SELECT r.id, r.status, r.remote_ref_json, w.id FROM impl_runs r JOIN impl_workspaces w ON w.id = r.workspace_id "
                "WHERE r.status IN ('queued','provisioning','running') AND r.runner_id != 'local'"
            ).fetchall()
        n = 0
        for rid, _status, refj, ws in rows:
            ref = _j(refj, {})
            if ref.get("started") and ref.get("target"):
                self.mgr.tasks[f"ws:{ws}"] = asyncio.create_task(self._reattached(rid))
                n += 1
            else:
                async with self.rt.db.write() as c:
                    c.execute("UPDATE impl_runs SET status = 'failed', ended_at = ?, result_json = ? WHERE id = ?",
                              (_now(), json.dumps({"error": "Interrupted while it was being set up.", "tests": []}), rid))  # fmt: skip
                if ref.get("kind") == "runpod":
                    await self._teardown(rid)
        return n

    async def _reattached(self, rid: str) -> None:
        self.line(rid, "Reattached after PaperPath restarted.")
        try:
            await self.follow(rid)
        except Exception:
            log.warning("reattach %s failed", rid, exc_info=True)

    async def sweep_orphans(self) -> dict[str, Any]:
        """(4) Terminate `paperpath-*` pods that no live run owns. Recorded on the RunPod runner for the notice."""
        key = secrets.get_secret(SECRET_RUNPOD)
        if not key:
            return {"checked": False, "terminated": []}
        with self.rt.db.read() as c:
            live = {
                _j(r[0], {}).get("name")
                for r in c.execute("SELECT remote_ref_json FROM impl_runs WHERE runner_id = ? AND status IN ('queued','provisioning','running')", (RUNPOD_ID,))
            }  # fmt: skip
        done: list[dict[str, Any]] = []
        try:
            async with runpod.Client(key) as cl:
                for p in await cl.list():
                    if (
                        runpod.is_ours(p.get("name"))
                        and p.get("name") not in live
                        and p.get("status") != "TERMINATED"
                    ):
                        await cl.terminate(str(p["id"]))
                        done.append({"id": p["id"], "name": p["name"], "status": p.get("status")})
        except runpod.RunPodError as e:
            return {"checked": False, "error": str(e), "terminated": done}
        res = {"checked": True, "terminated": done, "at": _now()}
        async with self.rt.db.write() as c:
            r = c.execute("SELECT config_json FROM runners WHERE id = ?", (RUNPOD_ID,)).fetchone()
            if r:
                cfg = _j(r[0], {})
                cfg["last_sweep"] = res
                _save_config(c, RUNPOD_ID, cfg)
        if done:
            self.rt.bus.publish("compute.changed", orphans=len(done))
        return res
