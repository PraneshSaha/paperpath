"""SSH, RunPod and Modal runs (docs/phases/M6.md §1.2–1.3, M9a.md §9.3): runner records, paid-provider
settings and spend, and the remote run lifecycle — acquire → upload → env → start detached → follow →
collect → release.

`follow()` only needs the run row (remote_ref_json), so a server restart reattaches to runs still going.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from paperpath.runners import base, envs, machines, modal_client, proc, remote, runpod
from paperpath.services import impl, milestones, secrets, volume_sync, volumes

log = logging.getLogger(__name__)

SECRET_RUNPOD = "runner:runpod"
RUNPOD_ID = "runpod"
SECRET_MODAL_ID = "runner:modal:id"  # the token is two keyring entries, both write-only
SECRET_MODAL_SECRET = "runner:modal:secret"
MODAL_ID = "modal"
LIVE = ("queued", "provisioning", "running")
POLL_S = 1.5
TB_SYNC_S = 30.0
BEAT_S = 45.0  # a pod's heartbeat during transfers (its dead-man waits runpod.FRESH_S)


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
        if r["kind"] == "modal":
            r["has_key"] = _modal_token() is not None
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
    if c.execute(
        "SELECT 1 FROM notebook_sessions WHERE runner_id = ? AND status != 'ended'", (rid,)
    ).fetchone():
        raise RunnerError("A notebook kernel is running on this runner: stop it first.", 409)
    if r["is_default"]:
        c.execute("UPDATE runners SET is_default = 0 WHERE id = ?", (rid,))
        c.execute("UPDATE runners SET is_default = 1 WHERE id = 'local'")
    c.execute("UPDATE impl_workspaces SET runner_id = NULL WHERE runner_id = ?", (rid,))
    if c.execute(  # its history (runs or notebook sessions) keeps it as an archived row
        "SELECT 1 FROM impl_runs WHERE runner_id = ? UNION ALL SELECT 1 FROM notebook_sessions WHERE runner_id = ? LIMIT 1",
        (rid, rid),
    ).fetchone():
        c.execute("UPDATE runners SET is_archived = 1 WHERE id = ?", (rid,))
        out = "archived"
    else:
        c.execute("DELETE FROM runners WHERE id = ?", (rid,))
        out = "deleted"
    if r["kind"] == "runpod":
        secrets.delete_secret(SECRET_RUNPOD)
    if r["kind"] == "modal":
        secrets.delete_secret(SECRET_MODAL_ID)
        secrets.delete_secret(SECRET_MODAL_SECRET)
        _ADAPTERS.clear()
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
    elif r["kind"] == "modal":
        try:
            ws = await asyncio.to_thread(lambda: modal_adapter().hello())
            res = {
                "ok": True,
                "workspace": ws,
                "message": "Token works" + (f" · workspace {ws}" if ws else "") + ".",
            }
        except (modal_client.ModalError, RunnerError) as e:
            res = {"ok": False, "message": str(e)}
    else:
        raise RunnerError("Test the local runner from its own card.", 409)
    async with db.write() as c:
        cfg = runner_row(c, rid)["config"]
        cfg["last_test"] = {**res, "at": _now()}
        if res.get("workspace"):
            cfg["workspace"] = res["workspace"]
        _save_config(c, rid, cfg)
    return res


# ---- RunPod settings and spend ------------------------------------------------------------------------
RUNPOD_DEFAULTS = {
    "kind": "gpu", "gpu_id": "NVIDIA RTX A4000", "count": 1, "cloud": "SECURE", "cpu_id": "cpu3c", "vcpu": 2,
    "budget": runpod.DEFAULT_BUDGET, "monthly_cap": runpod.DEFAULT_MONTHLY_CAP,
}  # fmt: skip


def runpod_settings(c: sqlite3.Connection) -> dict[str, Any]:
    r = c.execute("SELECT config_json FROM runners WHERE id = ? AND is_archived = 0", (RUNPOD_ID,)).fetchone()
    cfg = {**RUNPOD_DEFAULTS, **(_j(r[0], {}) if r else {})}
    key = secrets.get_secret(SECRET_RUNPOD)
    return {**cfg, "enabled": r is not None, "has_key": key is not None, "key_hint": secrets.mask(key),
            "month": runpod.month_key(), "month_spent": month_spent(c), "public_key": None,
            "machine": _runpod_default(cfg), "vcpus": list(machines.RUNPOD_VCPUS)}  # fmt: skip


def _runpod_default(cfg: dict[str, Any]) -> dict[str, Any]:
    if cfg.get("kind") == "cpu":
        return machines.runpod_machine({"kind": "cpu", "cpu_id": cfg["cpu_id"], "vcpu": cfg["vcpu"]})
    return machines.runpod_machine(
        {"kind": "gpu", "gpu_id": cfg["gpu_id"], "count": cfg["count"], "cloud": cfg["cloud"]}
    )


def save_runpod(c: sqlite3.Connection, body: dict[str, Any]) -> None:
    """Key (write-only) and defaults. The runner row appears with the first save."""
    if body.get("api_key"):
        k = str(body["api_key"]).strip()
        if len(k) < 8 or any(ch.isspace() for ch in k):
            raise RunnerError("That doesn't look like a RunPod API key.", 422)
        secrets.set_secret(SECRET_RUNPOD, k)
    cur = c.execute("SELECT config_json, is_archived FROM runners WHERE id = ?", (RUNPOD_ID,)).fetchone()
    cfg = {**RUNPOD_DEFAULTS, **(_j(cur[0], {}) if cur else {})}
    for k in ("gpu_id", "cloud", "kind", "cpu_id"):
        if body.get(k):
            cfg[k] = str(body[k])
    if cfg["cloud"] not in ("SECURE", "COMMUNITY"):
        raise RunnerError("Cloud is SECURE or COMMUNITY.", 422)
    if body.get("count") is not None:
        cfg["count"] = max(1, min(8, int(body["count"])))
    if body.get("vcpu") is not None:
        cfg["vcpu"] = int(body["vcpu"])
    try:
        _runpod_default(cfg)  # the default machine must be a valid one
    except machines.MachineError as e:
        raise RunnerError(str(e), 422) from None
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


# ---- Modal settings ---------------------------------------------------------------------------------
MODAL_DEFAULTS: dict[str, Any] = {
    "gpu": machines.MODAL_DEFAULT["gpu"],
    "cpu": machines.MODAL_DEFAULT["cpu"],
    "memory_gib": machines.MODAL_DEFAULT["memory_gib"],
    "budget": runpod.DEFAULT_BUDGET,
    "monthly_cap": runpod.DEFAULT_MONTHLY_CAP,
}
_ADAPTERS: dict[tuple[str, str, str], modal_client.Adapter] = {}


def _modal_token() -> tuple[str, str] | None:
    tid, sec = secrets.get_secret(SECRET_MODAL_ID), secrets.get_secret(SECRET_MODAL_SECRET)
    return (tid, sec) if tid and sec else None


def modal_adapter() -> modal_client.Adapter:
    """The one adapter for your token (FakeModal in dev mode with PAPERPATH_MODAL_FAKE=<folder>)."""
    tok = _modal_token()
    if tok is None:
        raise RunnerError("Add your Modal token in Preferences → Compute first.", 409)
    fake = os.environ.get("PAPERPATH_MODAL_FAKE", "") if os.environ.get("PAPERPATH_DEV") == "1" else ""
    key = (*tok, fake)
    if key not in _ADAPTERS:
        if fake:
            from paperpath.runners.fake_modal import FakeModal

            _ADAPTERS[key] = FakeModal(Path(fake), *tok)
        else:
            _ADAPTERS[key] = modal_client.ModalClient(*tok)
    return _ADAPTERS[key]


def modal_settings(c: sqlite3.Connection) -> dict[str, Any]:
    r = c.execute("SELECT config_json FROM runners WHERE id = ? AND is_archived = 0", (MODAL_ID,)).fetchone()
    cfg = {**MODAL_DEFAULTS, **(_j(r[0], {}) if r else {})}
    tok = _modal_token()
    return {"gpu": cfg["gpu"], "cpu": cfg["cpu"], "memory_gib": cfg["memory_gib"], "machine": _modal_default(cfg),
            "cores": list(machines.MODAL_CORES), "memory": list(machines.MODAL_MEMORY_GIB),
            "budget": cfg["budget"], "monthly_cap": cfg["monthly_cap"], "enabled": r is not None,
            "has_token": tok is not None, "token_hint": secrets.mask(tok[0]) if tok else None,
            "workspace": cfg.get("workspace"), "last_test": cfg.get("last_test"), "last_sweep": cfg.get("last_sweep"),
            "month": runpod.month_key(), "month_spent": month_spent(c, MODAL_ID), "gpus": modal_client.gpu_options(),
            "rates_as_of": modal_client.MODAL_RATES["as_of"]}  # fmt: skip


def _modal_default(cfg: dict[str, Any]) -> dict[str, Any]:
    return machines.modal_machine({"gpu": cfg["gpu"], "cpu": cfg["cpu"], "memory_gib": cfg["memory_gib"]})


def save_modal(c: sqlite3.Connection, body: dict[str, Any]) -> None:
    """Token (both parts, write-only) and defaults. The runner row appears with the first save."""
    tid, sec = (str(body.get("token_id") or "").strip(), str(body.get("token_secret") or "").strip())
    if tid or sec:
        if not (tid and sec):
            raise RunnerError("Enter both the token ID and the token secret.", 422)
        for part, what in ((tid, "token ID"), (sec, "token secret")):
            if len(part) < 8 or any(ch.isspace() for ch in part):
                raise RunnerError(f"That doesn't look like a Modal {what}.", 422)
        secrets.set_secret(SECRET_MODAL_ID, tid)
        secrets.set_secret(SECRET_MODAL_SECRET, sec)
        _ADAPTERS.clear()
    cur = c.execute("SELECT config_json FROM runners WHERE id = ?", (MODAL_ID,)).fetchone()
    cfg = {**MODAL_DEFAULTS, **(_j(cur[0], {}) if cur else {})}
    if tid:
        cfg.pop("workspace", None)
        cfg["last_test"] = None
    for k in ("gpu", "cpu", "memory_gib"):
        if body.get(k) is not None:
            cfg[k] = body[k]
    try:
        cfg.update(_modal_default(cfg))  # validated, normalised (Fable 9: no fixed sizes anywhere)
    except machines.MachineError as e:
        raise RunnerError(str(e), 422) from None
    for k, hi in (("budget", 500.0), ("monthly_cap", 5000.0)):
        if body.get(k) is not None:
            v = float(body[k])
            if not 0 < v <= hi:
                raise RunnerError(
                    f"The {'most a run may cost' if k == 'budget' else 'monthly cap'} must be between $0 and ${hi:.0f}.",
                    422,
                )
            cfg[k] = round(v, 2)
    if cur is None:
        c.execute(
            "INSERT INTO runners(id, kind, name, config_json, secret_ref, is_default, created_at) VALUES (?,?,?,?,?,0,?)",
            (MODAL_ID, "modal", "Modal", json.dumps(cfg), SECRET_MODAL_ID, _now()),
        )
    else:
        c.execute(
            "UPDATE runners SET config_json = ?, is_archived = 0 WHERE id = ?", (json.dumps(cfg), MODAL_ID)
        )


PROVIDER_NAMES = {"modal": "Modal", "runpod": "RunPod"}
PROVIDERS = (RUNPOD_ID, MODAL_ID)  # paid providers; each is a runner row whose id is the provider


def month_spent(c: sqlite3.Connection, provider: str = RUNPOD_ID) -> float:
    """Billed this month plus what live runs on this provider have cost so far. Caps live in runner config."""
    r = c.execute(
        "SELECT usd FROM spend WHERE month = ? AND provider = ?", (runpod.month_key(), provider)
    ).fetchone()
    live = c.execute(
        "SELECT COALESCE(SUM(cost_actual), 0) FROM impl_runs WHERE status IN ('provisioning','running') AND runner_id = ?",
        (provider,),
    ).fetchone()[0]
    sessions = c.execute(  # live notebook sessions on this provider (M9b-2a)
        "SELECT COALESCE(SUM(cost_actual), 0) FROM notebook_sessions WHERE status != 'ended' AND runner_id = ?",
        (provider,),
    ).fetchone()[0]
    return round((r[0] if r else 0.0) + float(live or 0) + float(sessions or 0), 4)


LIVE = ("queued", "provisioning", "running")


def committed(c: sqlite3.Connection, provider: str, exclude: str | None = None) -> float:
    """What the monthly cap is checked against: billed this month plus the most each live run on this provider
    could still cost (its confirmed estimate, or what it has cost if that's more). A run only counts its cost
    so far once it ends. `exclude`: the run being checked itself (docs/phases/M9a.md §9.10.7, Fable 1)."""
    r = c.execute(
        "SELECT usd FROM spend WHERE month = ? AND provider = ?", (runpod.month_key(), provider)
    ).fetchone()
    live = c.execute(
        f"SELECT COALESCE(SUM(MAX(COALESCE(cost_estimate, 0), COALESCE(cost_actual, 0))), 0) FROM impl_runs "
        f"WHERE status IN ({','.join('?' * len(LIVE))}) AND runner_id = ? AND id != ?",
        (*LIVE, provider, exclude or ""),
    ).fetchone()[0]
    sessions = c.execute(  # a live notebook session holds its confirmed worst case too (M9b-2a)
        "SELECT COALESCE(SUM(MAX(COALESCE(cost_estimate, 0), COALESCE(cost_actual, 0))), 0) FROM notebook_sessions "
        "WHERE status != 'ended' AND runner_id = ? AND id != ?",
        (provider, exclude or ""),
    ).fetchone()[0]
    return round((r[0] if r else 0.0) + float(live or 0) + float(sessions or 0), 4)


def monthly_cap(c: sqlite3.Connection, provider: str) -> float:
    return float((modal_settings(c) if provider == MODAL_ID else runpod_settings(c))["monthly_cap"])


def reserve(c: sqlite3.Connection, provider: str, rid: str, confirm: dict[str, Any]) -> None:
    """In the transaction that inserts a paid run: refuse if its confirmed total could take the month over the
    cap, counting what the other live runs could still cost; record the total on the run at once, so a
    second start right after this one sees it."""
    total = float(confirm.get("total") or 0)
    cap, used = monthly_cap(c, provider), committed(c, provider, exclude=rid)
    if used + total > cap + 1e-9:
        raise RunnerError(
            f"This {'session' if lease_table(rid)[0] == 'notebook_sessions' else 'run'} could cost up to ${total:.2f}, "
            f"and ${used:.2f} of this month's ${cap:.2f} cap is spent or held by live runs and notebook sessions. "
            "Wait for them to finish, or raise the monthly cap in Preferences → Compute.",
            409,
        )
    table, _col = lease_table(rid)
    c.execute(f"UPDATE {table} SET cost_estimate = ? WHERE id = ?", (round(total, 4), rid))


def spent_by_provider(c: sqlite3.Connection) -> dict[str, float]:
    return {p: month_spent(c, p) for p in PROVIDERS}


def add_spend(c: sqlite3.Connection, provider: str, usd: float) -> None:
    c.execute(
        "INSERT INTO spend(month, provider, usd) VALUES (?, ?, ?) ON CONFLICT(month, provider) DO UPDATE SET usd = usd + excluded.usd",
        (runpod.month_key(), provider, round(usd, 4)),
    )


def owner_timeout(c: sqlite3.Connection, owner: base.Owner) -> float:
    """The run's own time limit: the level's, or the experiment's."""
    if owner.kind == "level":
        lv = impl._ctx(c, owner.id)
        return float(min(impl.MAX_TIMEOUT, lv["timeout_s"] or impl.TIMEOUTS[lv["level"]]))
    r = c.execute(
        "SELECT timeout_s FROM experiments WHERE id = ? AND deleted_at IS NULL", (owner.id,)
    ).fetchone()
    if r is None:
        raise RunnerError("That experiment doesn't exist.", 404)
    return float(min(impl.MAX_TIMEOUT * 3, r[0]))


# ---- the machine and the one estimate (docs/phases/M9a.md §9.10) -------------------------------------
def default_machine(c: sqlite3.Connection, provider: str) -> dict[str, Any]:
    """The provider's defaults from Compute, as a complete machine."""
    r = c.execute("SELECT config_json FROM runners WHERE id = ?", (provider,)).fetchone()
    if provider == MODAL_ID:
        return _modal_default({**MODAL_DEFAULTS, **(_j(r[0], {}) if r else {})})
    if provider == RUNPOD_ID:
        return _runpod_default({**RUNPOD_DEFAULTS, **(_j(r[0], {}) if r else {})})
    raise RunnerError("That runner doesn't charge, so it has no machine to choose.", 409)


def experiment_machines(c: sqlite3.Connection, eid: str) -> dict[str, Any]:
    r = c.execute("SELECT machine_json FROM experiments WHERE id = ?", (eid,)).fetchone()
    v = _j(r[0], {}) if r else {}
    return v if isinstance(v, dict) else {}


def legacy_machine(provider: str, body: dict[str, Any]) -> dict[str, Any] | None:
    """A confirmation from before machines (gpu_id/count/cloud) as a machine."""
    if body.get("gpu_id") is None:
        return None
    if provider == MODAL_ID:
        return {"gpu": body["gpu_id"]}
    return {"kind": "gpu", "gpu_id": body["gpu_id"], "count": body.get("count") or 1,
            "cloud": body.get("cloud") or "SECURE"}  # fmt: skip


def resolve_machine(
    c: sqlite3.Connection, owner: base.Owner, provider: str, raw: dict[str, Any] | None
) -> tuple[dict[str, Any], str]:
    """(machine, where it came from: "chosen" | "saved" | "defaults"). A partial machine fills in from the
    provider's defaults; an experiment's saved machine is only ever this provider's (Fable 5)."""
    dflt = default_machine(c, provider)
    try:
        if raw:
            return machines.validate(provider, raw, dflt), "chosen"
        saved = (
            machines.saved_for(experiment_machines(c, owner.id), provider)
            if owner.kind == "experiment"
            else None
        )
        if saved:
            return machines.validate(provider, saved, dflt), "saved"
    except machines.MachineError as e:
        raise RunnerError(str(e), 422) from None
    return dflt, "defaults"


def _store_machine(c: sqlite3.Connection, eid: str, provider: str, m: dict[str, Any]) -> None:
    allm = experiment_machines(c, eid)
    allm[provider] = m
    c.execute(
        "UPDATE experiments SET machine_json = ?, updated_at = ? WHERE id = ?",
        (json.dumps(allm), _now(), eid),
    )


def set_experiment_machine(
    c: sqlite3.Connection, eid: str, provider: str, raw: dict[str, Any] | None
) -> None:
    """The Run card's Change: save (or, with None, forget) this provider's machine. Not while a run is going:
    a run keeps the machine it started with (Fable 4)."""
    if c.execute("SELECT 1 FROM experiments WHERE id = ? AND deleted_at IS NULL", (eid,)).fetchone() is None:
        raise RunnerError("That experiment doesn't exist.", 404)
    live = c.execute(
        f"SELECT 1 FROM impl_runs WHERE experiment_id = ? AND status IN ({','.join('?' * len(LIVE))})",
        (eid, *LIVE),
    ).fetchone()
    if live:
        raise RunnerError("A run is going: the machine can change once it ends.", 409)
    if raw is None:
        allm = experiment_machines(c, eid)
        allm.pop(provider, None)
        c.execute(
            "UPDATE experiments SET machine_json = ? WHERE id = ?", (json.dumps(allm) if allm else None, eid)
        )
        return
    m, _ = resolve_machine(c, base.Owner.experiment(eid), provider, raw)
    _store_machine(c, eid, provider, m)


def admit(
    c: sqlite3.Connection, owner: base.Owner, runner: dict[str, Any], rid: str, confirm: dict[str, Any]
) -> dict[str, Any]:
    """In the transaction that inserts a paid run: resolve the confirmed machine (it is what runs: the run
    keeps it, Fable 3/4), save it to the experiment (pressing Start is what saves a change made in the
    confirmation, Fable 12; exercises never save), and hold its total against the monthly cap."""
    provider = runner["id"]
    raw = confirm.get("machine") or legacy_machine(provider, confirm)
    m, _ = resolve_machine(c, owner, provider, raw)
    if owner.kind == "experiment" and confirm.get("machine"):
        _store_machine(c, owner.id, provider, m)
    reserve(c, provider, rid, confirm)
    return {**confirm, "machine": m}


async def quote(provider: str, m: dict[str, Any]) -> dict[str, Any]:
    """A machine's price and the options to choose from: the one pricing step, for the picker and for
    estimate_for (Fable 9). `reason` is set when the provider doesn't offer this machine right now."""
    out: dict[str, Any] = {"provider": provider, "machine": m, "reason": None}
    if provider == MODAL_ID:
        rt = machines.modal_rates(m)
        rc, rm = machines.modal_request(m)
        out.update(machine_name=machines.modal_name(m), price_per_hr=round(rt["per_s"] * 3600, 4),
                   gpu_hr=round(rt["gpu_s"] * 3600, 4), rest_hr=round(rt["rest_s"] * 3600, 4),
                   least_hr=round(rt["least_s"] * 3600, 4), rate_s=round(rt["per_s"], 7),
                   request={"cpu": rc, "memory_gib": round(rm / 1024, 3)}, setup_s=float(modal_client.MARGIN_S),
                   gpus=modal_client.gpu_options(), cores=list(machines.MODAL_CORES),
                   memory=list(machines.MODAL_MEMORY_GIB), rates_as_of=modal_client.MODAL_RATES["as_of"])  # fmt: skip
        return out
    try:
        async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
            gpus = await cl.gpus()
            try:
                cpus = await cl.cpus()
            except runpod.RunPodError:
                cpus = []
    except runpod.RunPodError as e:
        raise RunnerError(str(e), 502) from None
    try:
        price, name, _entry = machines.runpod_price(m, gpus, cpus)
    except machines.MachineError as e:
        price, name, out["reason"] = 0.0, str(m.get("gpu_id") or m.get("cpu_id") or "?"), str(e)
    out.update(machine_name=name, price_per_hr=price, setup_s=float(runpod.SETUP_S), gpus=gpus, cpus=cpus,
               vcpus=list(machines.RUNPOD_VCPUS))  # fmt: skip
    return out


async def machine_quote(db: Any, provider: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    """For the picker (Start drawer, Change, Compute): a machine (partial: filled from Compute's defaults)
    priced, with the options and the provider's default machine. Never writes."""
    if provider not in (MODAL_ID, RUNPOD_ID):
        raise RunnerError("Only Modal and RunPod have a machine to choose.", 404)
    with db.read() as c:
        cfg = modal_settings(c) if provider == MODAL_ID else runpod_settings(c)
        dflt = default_machine(c, provider)
    if not cfg["has_token" if provider == MODAL_ID else "has_key"]:
        raise RunnerError(
            f"Add your {PROVIDER_NAMES[provider]} {'token' if provider == MODAL_ID else 'API key'} in Preferences → Compute first.",
            409,
        )
    try:
        m = machines.validate(provider, raw, dflt) if raw else dflt
    except machines.MachineError as e:
        raise RunnerError(str(e), 422) from None
    return {**await quote(provider, m), "default": dflt}


def attached_volumes(c: sqlite3.Connection, owner: base.Owner, body: dict[str, Any], rid: str | None = None
                     ) -> list[dict[str, Any]]:  # fmt: skip
    """[{name, bytes, mode}] a run attaches: the run's own attachments once it exists (acquire), else the
    experiment's volumes plus a Continue-from one (the drawer). The same versions, so the same estimate."""
    q = "SELECT bytes FROM volume_versions WHERE volume_id = ? AND n = ?"
    if rid:
        atts = [a for a in volumes.lease_attachments(c, rid) if a["state"] != "released"]
        if atts:
            return [{"name": a["name"], "mode": a["mode"],
                     "bytes": (c.execute(q, (a["volume_id"], a["version_in"])).fetchone() or [0])[0] or 0} for a in atts]  # fmt: skip
    if owner.kind != "experiment":
        return []
    out = {v["volume_id"]: {"name": v["name"], "mode": v["mode"], "bytes": v["bytes"]}
           for v in volumes.experiment_volumes(c, owner.id)}  # fmt: skip
    cf = body.get("continue_from") or None
    if cf:
        vid = volumes.check_id(str(cf.get("volume_id")))
        n = int(cf.get("version") or volumes.latest(c, vid) or 0)
        row = c.execute("SELECT v.name, vv.bytes FROM volumes v JOIN volume_versions vv ON vv.volume_id = v.id "
                        "WHERE v.id = ? AND vv.n = ?", (vid, n)).fetchone()  # fmt: skip
        if row:
            out[vid] = {"name": row[0], "mode": "rw", "bytes": row[1] or 0}
    return list(out.values())


SESSION_IDLE_S = 30 * 60  # a paid notebook session's defaults (docs/phases/M9b.md §9b.3)
SESSION_DEADLINE_S = 4 * 3600
SESSION_MAX_S = 24 * 3600


def session_limits(raw: Any) -> dict[str, int]:
    """A paid session's idle limit and hard deadline, from the confirmation's `session` (minutes)."""
    raw = raw if isinstance(raw, dict) else {}
    try:
        idle = int(raw.get("idle_minutes") or SESSION_IDLE_S // 60)
        dl = int(raw.get("deadline_minutes") or SESSION_DEADLINE_S // 60)
    except (TypeError, ValueError):
        raise RunnerError("The idle limit and the deadline are whole minutes.", 422) from None
    if not 5 <= idle <= 240:
        raise RunnerError("The idle limit is between 5 minutes and 4 hours.", 422)
    if not 10 <= dl <= SESSION_MAX_S // 60:
        raise RunnerError("The deadline is between 10 minutes and 24 hours.", 422)
    return {"idle_s": idle * 60, "deadline_s": dl * 60}


def _hm(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h} h {m} min" if h and m else (f"{h} h" if h else f"{m} min")


def keep_seconds(body: dict[str, Any]) -> float:
    return 60.0 * max(0, min(runpod.KEEP_MAX_MIN, int(body.get("keep_minutes") or 0)))


async def estimate_for(
    db: Any, owner: base.Owner, provider: str, body: dict[str, Any], exclude: str | None = None
) -> dict[str, Any]:
    """The one estimate (Fable 9), for the confirmation drawer and for acquire alike. `body`: an optional
    `machine` (else the experiment's saved one, else Compute's defaults) and `budget`. It never writes
    (Fable 12). The worst case bills the machine at its limits for the whole run; the cap is checked
    against `committed` (`exclude`: the run itself, when acquire re-checks)."""
    if provider not in (MODAL_ID, RUNPOD_ID):
        raise RunnerError("That runner doesn't charge, so there's nothing to confirm.", 409)
    modal = provider == MODAL_ID
    sess = session_limits(body.get("session")) if body.get("session") is not None else None
    with db.read() as c:
        cfg = modal_settings(c) if modal else runpod_settings(c)
        held = committed(c, provider, exclude)
        timeout = sess["deadline_s"] if sess else owner_timeout(c, owner)
        lvl3 = owner.kind == "level" and impl._ctx(c, owner.id)["level"] == 3
        m, source = resolve_machine(c, owner, provider, body.get("machine") or legacy_machine(provider, body))
        try:
            vols = attached_volumes(c, owner, body, exclude)
        except volumes.VolumeError as e:
            raise RunnerError(str(e), 422) from None
    budget, cap = float(body.get("budget") or cfg["budget"]), float(cfg["monthly_cap"])
    out: dict[str, Any] = {"provider": provider, "machine": m, "machine_source": source, "budget": budget,
                           "month_spent": held, "monthly_cap": cap, "run_minutes": round(timeout / 60)}  # fmt: skip
    if not cfg["has_token" if modal else "has_key"]:
        raise RunnerError(
            "Add your Modal token in Preferences → Compute first." if modal
            else "Add your RunPod API key in Preferences → Compute first.", 409,
        )  # fmt: skip
    q = await quote(provider, m)
    out.update({k: v for k, v in q.items() if k not in ("reason", "setup_s", "machine")})
    price_hr, name, setup, reason = q["price_per_hr"], q["machine_name"], q["setup_s"], q["reason"]
    if lvl3 and modal:  # Fable 27
        reason = (
            "Level 3 trains on a dataset, which doesn't go to Modal yet: run it here, over SSH or on RunPod."
        )
    elif lvl3 and m["kind"] != "gpu":
        reason = reason or "Level 3 trains on a GPU pod: choose a GPU."
    if not modal:  # volumes: the upload and the reserve are billed; the disk is sized for them (§c.3)
        cpu = next((x for x in q.get("cpus") or [] if x["id"] == m.get("cpu_id")), None)
        vp = runpod.plan_volumes(
            vols, kind=m["kind"], keep_s=keep_seconds(body), measured_bps=cfg.get("upload_bps"),
            cpu_disk_cap_gb=int(cpu.get("max_disk_gb_per_vcpu") or 10) * int(m["vcpu"]) if cpu else None,
        )  # fmt: skip
        if sess:  # a session's deadline is its whole life, setup and the final sync included
            setup = 0.0
        else:
            setup += vp["upload_s"] + vp["reserve_s"]
        reason = reason or vp["reason"]
        out["volumes"] = {**vp, "attached": vols}
    price, max_h, total, why = runpod.plan_run(
        price_per_gpu=price_hr, count=1, run_timeout_s=timeout, budget=budget, month_spent=held, monthly_cap=cap,
        setup_s=setup,
    )  # fmt: skip
    if sess:  # the deadline must fit the per-run limit: say how long it allows (§9b.3)
        most = min(SESSION_MAX_S // 60, int(budget / price * 60)) if price > 0 else 0
        out["session"] = {"idle_minutes": sess["idle_s"] // 60, "deadline_minutes": sess["deadline_s"] // 60,
                          "max_deadline_minutes": most}  # fmt: skip
        if price > 0 and sess["deadline_s"] > most * 60:
            why = (  # before the cap: the deadline is what to change
                f"Your per-run limit of ${budget:.2f} allows up to {_hm(most)} on this machine: choose an "
                "earlier stop, or raise the limit."
            )
    reason = reason or why
    # Fable 2: when the per-run limit buys less than the whole run, say how long it will get
    short = not sess and max_h * 3600 + 1 < timeout + setup
    out.update(
        setup_minutes=round(setup / 60),
        machine_name=name, price_per_hr=price, max_minutes=round(max_h * 60), total=total, ok=reason is None,
        reason=reason, stops_after_minutes=max(0, round((max_h * 3600 - setup) / 60)) if short else None,
        # the names the drawer used before machines
        gpu_id=m.get("gpu") if modal else m.get("gpu_id"), gpu_name=name, count=m.get("count", 1),
        cloud=None if modal else m.get("cloud", "SECURE"),
    )  # fmt: skip
    if modal:
        out["sandbox_timeout"] = int(max_h * 3600)
    return out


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


# ---- leases (M9b-2a): a paid or remote machine is held by a run or by a notebook session --------------
_LEASE_RUN = re.compile(r"^(run|val)-[0-9a-f]{12}$")
_LEASE_SESSION = re.compile(r"^nbs-[0-9a-f]{12}$")
_SESSION_COLS = frozenset({"price_per_hr", "cost_estimate", "budget_cap", "cost_actual"})


def lease_table(lid: str) -> tuple[str, str]:
    """(table, its ref column) for a lease id: a run (`run-`, `val-`) or a notebook session (`nbs-`)."""
    if _LEASE_RUN.fullmatch(lid):
        return "impl_runs", "remote_ref_json"
    if _LEASE_SESSION.fullmatch(lid):
        return "notebook_sessions", "ref_json"
    raise ValueError("bad lease id")


def lease_row(c: sqlite3.Connection, lid: str) -> tuple[dict[str, Any], float | None, str | None]:
    """The lease's ref, hourly price and start."""
    table, col = lease_table(lid)
    r = c.execute(f"SELECT {col}, price_per_hr, started_at FROM {table} WHERE id = ?", (lid,)).fetchone()
    return (_j(r[0], {}), r[1], r[2]) if r else ({}, None, None)


def _lease_billed(
    c: sqlite3.Connection, provider: str, lid: str, ref: dict[str, Any], cost: float, bill: bool
) -> None:
    """Record what a lease cost, adding it to the month's spend once (a second release doesn't bill again)."""
    table, col = lease_table(lid)
    prev = c.execute(f"SELECT {col} FROM {table} WHERE id = ?", (lid,)).fetchone()
    if bill and not _j(prev[0] if prev else None, {}).get("billed"):
        add_spend(c, provider, cost)
        ref["billed"] = cost
    c.execute(f"UPDATE {table} SET {col} = ?, cost_actual = ? WHERE id = ?", (json.dumps(ref), cost, lid))


async def _set_ref(drv: Remote, rid: str, ref: dict[str, Any], **cols: Any) -> None:
    """Save the lease's ref (and columns) at once. A session keeps its own status (the kernel's), so only
    its money columns are written here. A run reaching running is its experiment's First run (M15): the one
    hook for SSH, RunPod and Modal."""
    table, col = lease_table(rid)
    if table == "notebook_sessions":
        cols = {k: v for k, v in cols.items() if k in _SESSION_COLS}
    sets = ", ".join(f"{k} = ?" for k in cols)
    first = None
    async with drv.rt.db.write() as c:
        c.execute(
            f"UPDATE {table} SET {col} = ?{', ' + sets if sets else ''} WHERE id = ?",
            (json.dumps(ref), *cols.values(), rid),
        )
        if table == "impl_runs" and cols.get("status") == "running":
            first = milestones.first_run_for_run(c, drv.home, rid)
    if first:
        drv.rt.bus.publish("journal.changed", experiment_id=first)


def live_handles(c: sqlite3.Connection, provider: str) -> set[str]:
    """What the orphan sweep must spare on this provider: the lease ids, and the RunPod pod names, of every
    live run and notebook session (`orphans(is_live)`, docs/phases/M9b.md §9b.4)."""
    out: set[str] = set()
    for lid, ref in c.execute(
        "SELECT id, remote_ref_json FROM impl_runs WHERE runner_id = ? AND status IN ('queued','provisioning','running') "
        "UNION ALL SELECT id, ref_json FROM notebook_sessions WHERE runner_id = ? AND status != 'ended'",
        (provider, provider),
    ):
        out.add(lid)
        if name := _j(ref, {}).get("name"):
            out.add(name)
    return out


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def run_cost(price_per_hr: float, started_at: str, ref: dict[str, Any], now: datetime | None = None) -> float:
    """Cost to when billing stopped (base.billed_until), never to "now" for a machine that's long gone.
    The grace after the command's end is the provider's (a pod's dead-man; a sandbox ends at once)."""
    start = _ts(started_at)
    assert start is not None
    end = base.billed_until(
        now or datetime.now(UTC), deadline=_ts(ref.get("deadline")), command_started=_ts(ref.get("command_started")),
        ran_s=ref.get("ran_s"), grace_s=float(ref.get("grace_s", runpod.GRACE_S)), released=_ts(ref.get("released_at")),
    )  # fmt: skip
    # a session's: its kernel's end (or idle end) plus the pod's grace (§R 12)
    bound = _ts(ref.get("bill_bound"))
    if bound is not None and not ref.get("released_at"):
        end = min(end, bound)
    return runpod.cost_of(price_per_hr, start, max(start, end))


class LocalBackend:
    """This Mac: not detached (a pipe, killed when PaperPath closes, swept at boot); impl.Manager runs it."""

    kind = "local"
    detached = False
    paid = False


class SshBackend:
    """A host over SSH: the wrapper runs detached there, the driver follows it by polling."""

    kind = "ssh"
    detached = True
    paid = False

    def __init__(self, drv: Remote) -> None:
        self.drv = drv

    def target(self, ref: dict[str, Any]) -> remote.Target:
        return _target(self.drv.home, ref)

    async def acquire(self, rid: str, spec: base.RunSpec, runner: dict[str, Any], ref: dict[str, Any],
                      confirm: dict[str, Any], stop: asyncio.Event) -> remote.Target:  # fmt: skip
        ref["target"] = runner["config"]
        await _set_ref(self.drv, rid, ref, status="running", started_at=_now())
        self.drv.publish(spec.owner, rid, "running")
        t = self.target(ref)
        self.drv.line(rid, f"Connecting to {t.dest}…")
        return t

    async def ready(self, rid: str, t: remote.Target) -> None:
        info = await remote.probe(t)
        if not info["ok"]:
            raise remote.RemoteError(f"{t.host} isn't ready: " + "; ".join(info["problems"]) + ".")

    async def install(self, rid: str, t: remote.Target, spec: base.RunSpec) -> None:
        await self.ready(rid, t)
        await remote.ensure_env(
            t, spec.env_hash, spec.requirements, envs.PYTHON_VERSION, lambda s: self.drv.line(rid, s)
        )

    def python(self, spec: base.RunSpec) -> str:
        return f"{{run}}/../../envs/{spec.env_hash}/bin/python"

    async def env(self, t: remote.Target, spec: base.RunSpec) -> dict[str, str]:
        h = spec.env_hash
        device = await remote.env_python_device(t, h, proc.DEVICE_PROBE)
        self.drv.line(spec.run_id, f"Device on {t.host}: {device}")
        return {"PATH": f"{{run}}/../../envs/{h}/bin:/usr/local/bin:/usr/bin:/bin", "VIRTUAL_ENV": f"{{run}}/../../envs/{h}",
                "PAPERPATH_DEVICE": device}  # fmt: skip

    async def push_dataset(self, t: remote.Target, rid: str, spec: dict[str, Any]) -> dict[str, Any]:
        return await remote.push_dataset(t, spec, lambda s: self.drv.line(rid, s))

    async def push(self, t: remote.Target, rdir: Path, rid: str) -> None:
        await remote.push_run(t, rdir, rid)

    async def start(self, t: remote.Target, rid: str, spec: base.RunSpec) -> None:
        await remote.start_run(t, rid, remote.qbase(t) + f"/envs/{spec.env_hash}/bin/python")

    async def heartbeat(self, t: remote.Target) -> None:
        return None

    async def poll(self, t: remote.Target, rid: str, offset: int) -> remote.Poll:
        return await remote.poll(t, rid, offset)

    async def signal_stop(self, t: remote.Target, rid: str) -> None:
        await remote.stop_run(t, rid)

    async def pull(self, t: remote.Target, rid: str, rel: str, dst: Path, max_mb: int | None = None) -> bool:
        return await remote.pull(t, rid, rel, dst, max_mb=max_mb)

    def past_deadline(self, ref: dict[str, Any]) -> bool:
        return False

    async def release(self, rid: str) -> None:
        return None

    async def orphans(self, is_live: Callable[[str], bool] | None = None) -> dict[str, Any]:
        return {"checked": False, "terminated": []}


class RunpodBackend(SshBackend):
    """A RunPod pod: created after your confirmation, reached over SSH, terminated at the end."""

    kind = "runpod"
    paid = True
    deadman = True  # the pod's own dead-man switch: Remote.beating keeps it fed during transfers

    async def acquire(self, rid: str, spec: base.RunSpec, runner: dict[str, Any], ref: dict[str, Any],
                      confirm: dict[str, Any], stop: asyncio.Event) -> remote.Target:  # fmt: skip
        db = self.drv.rt.db
        est = await estimate_for(db, spec.owner, RUNPOD_ID, confirm, exclude=rid)
        m = est["machine"]
        if spec.dataset and m["kind"] != "gpu":
            raise impl.ImplError("Level 3 trains on a GPU pod: choose a GPU.")
        if not est["ok"]:
            raise impl.ImplError(est["reason"])
        # the confirmation must have seen at least this total (prices can move between showing and starting)
        if float(confirm.get("total") or -1) + 1e-6 < est["total"]:
            raise impl.ImplError(f"The estimate changed to ${est['total']:.2f}. Check it and start again.")
        name = runpod.pod_name(rid, base.install_id(self.drv.home))
        deadline = runpod.deadline_for(est["max_minutes"] / 60)
        ref.update(
            name=name,
            gpu=est["machine_name"],
            machine=m,  # the run's own copy: everything after this reads it (Fable 4)
            cloud=est["cloud"],
            deadline=deadline.isoformat(),
            budget=est["budget"],
            reserve_s=est["volumes"]["reserve_s"],
            keep_s=est["volumes"]["keep_s"],
            grace_s=max(runpod.GRACE_S, est["volumes"]["keep_s"]),
        )
        # (1) the name is saved before anything exists on RunPod
        await _set_ref(self.drv, rid, ref, status="provisioning", started_at=_now(), price_per_hr=est["price_per_hr"],
                       cost_estimate=est["total"], budget_cap=est["budget"], deadman_deadline=deadline.isoformat(), cost_actual=0)  # fmt: skip
        self.drv.publish(spec.owner, rid, "provisioning")
        self.drv.line(rid, f"Starting a {est['machine_name']} pod on RunPod ({est['cloud'].lower()} cloud, ${est['price_per_hr']:.2f}/hr, "
                           f"at most {est['max_minutes']} min, at most ${est['total']:.2f}).")  # fmt: skip
        env = {
            "PUBLIC_KEY": runpod.public_key(self.drv.home), "PP_DEADMAN": runpod.DEADMAN,
            "PP_DEADLINE": str(deadline.timestamp()), "PP_IDLE_S": str(runpod.IDLE_S),
            "PP_GRACE_S": str(ref["grace_s"]), "PP_FRESH_S": str(runpod.FRESH_S),
        }  # fmt: skip
        disk = int(est["volumes"]["disk_gb"])
        async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
            if m["kind"] == "gpu":
                pod = await cl.create(name=name, gpu_id=m["gpu_id"], count=m["count"], cloud=m["cloud"],
                                      stop_at=deadline, env=env, args=runpod.pod_args(), disk_gb=disk)  # fmt: skip
            else:  # a CPU pod: the CPU image, a disk within the type's cap (Fable 8)
                cpu = next(x for x in est["cpus"] if x["id"] == m["cpu_id"])
                pod = await cl.create(name=name, cpu_id=m["cpu_id"], vcpu=m["vcpu"], stop_at=deadline, env=env,
                                      args=runpod.pod_args(), disk_gb=machines.runpod_cpu_disk_gb(m, cpu, disk))  # fmt: skip
            pod_id = str(pod["id"])
            ref["pod_id"] = pod_id
            await _set_ref(self.drv, rid, ref)
            # Fable 6: the pod's own hourly price, checked against what you confirmed
            cost = float(pod.get("cost") or 0)
            if cost > est["price_per_hr"] * runpod.PRICE_SLACK + 0.005:
                with contextlib.suppress(runpod.RunPodError):
                    await cl.terminate(pod_id)
                raise impl.ImplError(
                    f"RunPod priced this pod at ${cost:.2f}/hr, more than the ${est['price_per_hr']:.2f}/hr you "
                    "confirmed, so it was terminated at once. Check the estimate and start again."
                )
            self.drv.line(rid, f"Pod {pod_id} created; waiting for it to boot…")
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
        await _set_ref(self.drv, rid, ref, status="running")
        self.drv.publish(spec.owner, rid, "running")
        t = self.target(ref)
        for i in range(60):  # sshd inside the pod may come up a little after RUNNING
            try:
                await remote.touch_heartbeat(t)
                break
            except remote.RemoteError:
                if i == 59:
                    raise
                await asyncio.sleep(3)
        self.drv.line(rid, f"Connected to the pod ({host}:{port}).")
        return t

    async def ready(self, rid: str, t: remote.Target) -> None:
        await remote.touch_heartbeat(t)
        await remote.ensure_uv(t, lambda s: self.drv.line(rid, s))

    async def heartbeat(self, t: remote.Target, syncing: bool = False) -> None:
        await remote.touch_heartbeat(t, syncing=syncing)

    async def done_syncing(self, t: remote.Target) -> None:
        await remote.sh(t, f"rm -f {remote.qbase(t)}/.syncing", timeout_s=30)

    def run_timeout(self, ref: dict[str, Any], spec: base.RunSpec) -> float:
        """The run's own limit: what's left before the deadline once the reserve (bringing volumes home, keep
        the pod up) is set aside (§c.3)."""
        d = _ts(ref.get("deadline"))
        if d is None:
            return float(spec.timeout_s)
        left = (d - datetime.now(UTC)).total_seconds() - float(ref.get("reserve_s") or 0) - 30
        if left < 60:
            raise impl.ImplError("Setting up took the time this run's budget buys; nothing is left to run it. "
                                 "Raise the per-run limit and start again.")  # fmt: skip
        return min(float(spec.timeout_s), left)

    def sync_until(self, ref: dict[str, Any]) -> float | None:
        """Retries of the final sync hold the pod for at most the reserve, and never past the deadline."""
        d = _ts(ref.get("deadline"))
        until = time.time() + float(ref.get("reserve_s") or 0)
        return min(until, d.timestamp() - 60) if d else until

    def past_deadline(self, ref: dict[str, Any]) -> bool:
        d = _ts(ref.get("deadline"))
        return d is not None and datetime.now(UTC) > d

    async def release(self, rid: str) -> None:
        """(3) Terminate the pod; record what it cost (to when billing stopped)."""
        db = self.drv.rt.db
        with db.read() as c:
            ref, price, started = lease_row(c, rid)
        pod_id = ref.get("pod_id")
        if pod_id and not ref.get("terminated") and await self.gone(pod_id):
            # it ended by itself (its dead-man or its deadline): billing stopped then, not now
            ref["terminated"] = _now()
            self.drv.line(rid, f"Pod {pod_id} had already ended.")
        if pod_id and not ref.get("terminated"):
            for i in range(3):
                try:
                    async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
                        await cl.terminate(pod_id)
                    ref["terminated"] = _now()
                    ref["released_at"] = ref["terminated"]  # billing stopped here, not at ran_s + grace
                    self.drv.line(rid, f"Pod {pod_id} terminated.")
                    break
                except runpod.RunPodError as e:
                    if i == 2:
                        self.drv.line(rid, f"Couldn't terminate pod {pod_id} ({e}). It stops itself by {ref.get('deadline')}, "
                                           "and PaperPath retries at its next start.")  # fmt: skip
                    await asyncio.sleep(2)
        cost = run_cost(float(price), started, ref) if price and started else 0.0
        async with db.write() as c:
            _lease_billed(c, RUNPOD_ID, rid, ref, cost, bill=bool(pod_id))

    async def gone(self, pod_id: str) -> bool:
        """Whether RunPod says the pod has ended (False when it can't be asked)."""
        try:
            async with runpod.Client(secrets.get_secret(SECRET_RUNPOD) or "") as cl:
                p = await cl.get(pod_id)
        except runpod.RunPodError:
            return False
        return p is None or p.get("status") in ("EXITED", "TERMINATED")

    async def orphans(self, is_live: Callable[[str], bool] | None = None) -> dict[str, Any]:
        """(4) Terminate `paperpath-*` pods that no live run or notebook session owns. `is_live(pod name)`
        defaults to `live_handles`. Recorded on the RunPod runner for the notice."""
        key = secrets.get_secret(SECRET_RUNPOD)
        if not key:
            return {"checked": False, "terminated": []}
        if is_live is None:
            with self.drv.rt.db.read() as c:
                live = live_handles(c, RUNPOD_ID)
            is_live = live.__contains__
        done: list[dict[str, Any]] = []
        try:
            async with runpod.Client(key) as cl:
                for p in await cl.list():
                    if (
                        runpod.is_ours(p.get("name"), base.install_id(self.drv.home))
                        and not is_live(str(p.get("name")))
                        and p.get("status") != "TERMINATED"
                    ):
                        await cl.terminate(str(p["id"]))
                        done.append({"id": p["id"], "name": p["name"], "status": p.get("status")})
        except runpod.RunPodError as e:
            return {"checked": False, "error": str(e), "terminated": done}
        res = {"checked": True, "terminated": done, "at": _now()}
        async with self.drv.rt.db.write() as c:
            r = c.execute("SELECT config_json FROM runners WHERE id = ?", (RUNPOD_ID,)).fetchone()
            if r:
                cfg = _j(r[0], {})
                cfg["last_sweep"] = res
                _save_config(c, RUNPOD_ID, cfg)
        return res


class ModalHandle:
    """Where a Modal run is: its sandbox (once created) and the run's folder on the install's Volume. It
    holds the run's ref, so the steps record what they learn (the sandbox id) in the same place."""

    host = "Modal"

    def __init__(self, rid: str, ref: dict[str, Any]) -> None:
        self.rid, self.ref = rid, ref

    @property
    def dest(self) -> str:
        return "Modal"


class ModalBackend:
    """A Modal sandbox (docs/phases/M9a.md §9.3): the image is built after your confirmation and before any
    sandbox exists; the run's folder goes to the Volume; the sandbox's main process is the wrapper, so
    creating it starts the run. Its log, state and outputs are on the Volume, read from here."""

    kind = "modal"
    detached = True
    paid = True
    poll_s = 3.0  # each poll reads the log through Modal's API

    def __init__(self, drv: Remote) -> None:
        self.drv = drv
        self.images: dict[str, Any] = {}
        self.stop_at: dict[str, float] = {}

    def cl(self) -> modal_client.Adapter:
        return modal_adapter()

    async def call(self, f: Callable[..., Any], *a: Any, **kw: Any) -> Any:
        return await asyncio.to_thread(f, *a, **kw)

    def target(self, ref: dict[str, Any]) -> ModalHandle:
        return ModalHandle(ref["run_id"], ref)

    async def acquire(self, rid: str, spec: base.RunSpec, runner: dict[str, Any], ref: dict[str, Any],
                      confirm: dict[str, Any], stop: asyncio.Event) -> ModalHandle:  # fmt: skip
        db = self.drv.rt.db
        if spec.dataset:
            raise impl.ImplError(
                "Level 3 trains on a dataset, which doesn't go to Modal yet: run it here, over SSH or on RunPod."
            )
        est = await estimate_for(db, spec.owner, MODAL_ID, confirm, exclude=rid)
        if not est["ok"]:
            raise impl.ImplError(est["reason"])
        # the confirmation must have seen at least this total
        if float(confirm.get("total") or -1) + 1e-6 < est["total"]:
            raise impl.ImplError(f"The estimate changed to ${est['total']:.2f}. Check it and start again.")
        install = base.install_id(self.drv.home)
        # (1) the tags are the handle, saved before anything exists on Modal (Fable 3)
        tag = "session" if lease_table(rid)[0] == "notebook_sessions" else "run"  # what the sweep spares
        ref.update(install=install, tags={"paperpath": install, tag: rid}, target={"host": "Modal"},
                   gpu=modal_client.GPU_NAMES[est["machine"]["gpu"]], gpu_id=est["machine"]["gpu"],
                   machine=est["machine"], machine_name=est["machine_name"], budget=est["budget"],
                   timeout=est["sandbox_timeout"],
                   grace_s=modal_client.GRACE_S)  # fmt: skip
        await _set_ref(self.drv, rid, ref, status="provisioning", price_per_hr=est["price_per_hr"],
                       cost_estimate=est["total"], budget_cap=est["budget"], cost_actual=0)  # fmt: skip
        self.drv.publish(spec.owner, rid, "provisioning")
        pk = ", ".join(spec.requirements) or "no extra packages"
        self.drv.line(rid, f"Building the image on Modal (Python {envs.PYTHON_VERSION}; {pk}). The first build of a package "
                           "list takes a minute or two; Modal keeps it for next time.")  # fmt: skip
        self.images[rid] = await self.call(self.cl().build_image, list(spec.requirements))
        self.drv.line(rid, "Image ready.")
        return ModalHandle(rid, ref)

    async def install(self, rid: str, t: ModalHandle, spec: base.RunSpec) -> None:
        return None  # the packages are in the image

    def python(self, spec: base.RunSpec) -> str:
        return self.cl().python

    async def env(self, t: ModalHandle, spec: base.RunSpec) -> dict[str, str]:
        device = "cuda" if t.ref.get("gpu_id") else "cpu"
        self.drv.line(
            spec.run_id, f"Device on Modal: {device}" + (f" ({t.ref.get('gpu')})" if device == "cuda" else "")
        )
        return {"PATH": "/usr/local/bin:/usr/bin:/bin", "PAPERPATH_DEVICE": device}

    async def push_dataset(self, t: ModalHandle, rid: str, spec: dict[str, Any]) -> dict[str, Any]:
        raise impl.ImplError("Datasets don't go to Modal yet.")

    async def push(self, t: ModalHandle, rdir: Path, rid: str) -> None:
        """(2) Before the sandbox exists: the run's folder onto the Volume. The wrapper stops the run
        MARGIN_S before the sandbox's own timeout, so it can always write its state."""
        rj = rdir / "run.json"
        run = json.loads(rj.read_text())
        run["timeout_s"] = max(
            30.0, min(float(run["timeout_s"]), float(t.ref["timeout"]) - modal_client.MARGIN_S)
        )
        rj.write_text(json.dumps(run))
        (rdir / remote.WRAPPER_NAME).write_text(remote.WRAPPER)
        await self.call(
            self.cl().upload, t.ref["install"], rdir, f"runs/{remote.check_run(rid)}", exclude=("log.txt",)
        )

    async def start(self, t: ModalHandle, rid: str, spec: base.RunSpec) -> None:
        """(3) Create the sandbox: billing starts here, and so does the run."""
        timeout = int(t.ref["timeout"])
        deadline = datetime.now(UTC) + timedelta(seconds=timeout + 30)
        t.ref["deadline"] = deadline.isoformat()
        await _set_ref(
            self.drv, rid, t.ref, status="running", started_at=_now(), deadman_deadline=deadline.isoformat()
        )
        self.drv.publish(spec.owner, rid, "running")
        d = f"{modal_client.VOL}/runs/{rid}"
        image = self.images.pop(rid, None)
        if image is None:  # restarted between building and starting (not normally reached)
            image = await self.call(self.cl().build_image, list(spec.requirements))
        # the run's own machine (Fable 4): reserve a little, capped at the choice (§9.10.3)
        m = t.ref.get("machine") or machines.modal_machine({"gpu": t.ref.get("gpu_id") or ""})
        req_cpu, req_mib = machines.modal_request(m)
        sid = await self.call(self.cl().create, install=t.ref["install"], image=image,
                              args=[self.cl().python, f"{d}/{remote.WRAPPER_NAME}", "run.json"], workdir=d,
                              tags=t.ref["tags"], timeout=timeout, gpu=m["gpu"] or None,
                              cpu=(req_cpu, float(m["cpu"])), memory=(req_mib, int(m["memory_gib"]) * 1024))  # fmt: skip
        t.ref["sandbox_id"] = sid
        await _set_ref(self.drv, rid, t.ref)
        self.drv.line(
            rid,
            f"Sandbox {sid} started ({machines.modal_name(m)}; Modal stops it after {timeout // 60} min).",
        )

    async def start_session(self, t: ModalHandle, sid: str, args: list[str]) -> str:
        """A notebook session's sandbox (docs/phases/M9b.md §9b.4a): the session env's image, the sessions
        Volume at /pp/sess, the bridge as its main process. Billing starts here. Returns the sandbox id."""
        timeout = int(t.ref["timeout"])
        deadline = datetime.now(UTC) + timedelta(seconds=timeout + 30)
        t.ref["deadline"] = deadline.isoformat()
        await _set_ref(self.drv, sid, t.ref)
        image = self.images.pop(sid, None)
        if image is None:
            raise RunnerError("The image for this kernel wasn't built. Start it again.", 409)
        m = t.ref.get("machine") or machines.modal_machine({"gpu": t.ref.get("gpu_id") or ""})
        req_cpu, req_mib = machines.modal_request(m)
        sb = await self.call(self.cl().create, install=t.ref["install"], image=image, args=args,
                             workdir=f"{modal_client.SESS}/{sid}", tags=t.ref["tags"], timeout=timeout,
                             gpu=m["gpu"] or None, cpu=(req_cpu, float(m["cpu"])),
                             memory=(req_mib, int(m["memory_gib"]) * 1024), session=True)  # fmt: skip
        t.ref["sandbox_id"] = sb
        await _set_ref(self.drv, sid, t.ref)
        self.drv.line(
            sid, f"Sandbox {sb} started ({machines.modal_name(m)}; Modal stops it after {timeout // 60} min)."
        )
        return str(sb)

    async def heartbeat(self, t: ModalHandle) -> None:
        return None

    async def _sid(self, t: ModalHandle) -> str | None:
        if t.ref.get("sandbox_id"):
            return str(t.ref["sandbox_id"])
        found = await self.call(self.cl().find, t.ref.get("tags"))
        return found[0].id if found else None

    async def _state(self, t: ModalHandle, rid: str) -> dict[str, Any] | None:
        raw = await self.call(self.cl().read, t.ref["install"], f"runs/{rid}/state.json")
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    async def poll(self, t: ModalHandle, rid: str, offset: int) -> remote.Poll:
        """(5) The log by offset from the Volume (a few seconds behind); the sandbox's end from Modal. The exit
        code comes from state.json, never from the sandbox (Fable 1)."""
        log_b = await self.call(self.cl().read, t.ref["install"], f"runs/{rid}/log.txt") or b""
        text = log_b[offset:].decode("utf-8", errors="replace")
        size = max(offset, len(log_b))
        st = await self._state(t, rid)
        if st is not None:
            return remote.Poll(text, size, st, False)
        sid = await self._sid(t)
        rc = await self.call(self.cl().poll, sid) if sid else 0
        if rc is None:
            since = self.stop_at.get(rid)
            if since is not None and time.monotonic() - since > 30 and sid:  # (6) it didn't stop: end it
                await self.call(self.cl().terminate, sid)
                return remote.Poll(text, size, {"returncode": None, "cancelled": True, "seconds": 0}, False)
            return remote.Poll(text, size, None, True)
        for _ in range(6):  # the Volume commits the wrapper's last writes as the sandbox ends
            await asyncio.sleep(2)
            st = await self._state(t, rid)
            if st is not None:
                log_b = await self.call(self.cl().read, t.ref["install"], f"runs/{rid}/log.txt") or b""
                return remote.Poll(
                    log_b[offset:].decode("utf-8", errors="replace"), max(offset, len(log_b)), st, False
                )
        # ended with no state: Stop ended it through the API (its exec hung), Modal's own timeout killed it
        # (Fable 17), or it was ended outside PaperPath
        if rid in self.stop_at:
            return remote.Poll(text, size, {"returncode": None, "cancelled": True, "seconds": 0}, False)
        if self.past_deadline(t.ref, slack_s=-60):
            return remote.Poll(text, size, {"returncode": None, "timed_out": True, "seconds": 0}, False)
        self.drv.line(rid, "The sandbox ended without finishing the run (was it stopped on Modal's side?).")
        return remote.Poll(text, size, {"returncode": None, "seconds": 0}, False)

    async def signal_stop(self, t: ModalHandle, rid: str) -> None:
        """(6) SIGTERM to the wrapper: it stops the command and writes its state; poll() ends the sandbox if
        that hasn't happened within 30 s. If the exec itself hangs, the sandbox is ended at once."""
        self.stop_at.setdefault(rid, time.monotonic())
        sid = await self._sid(t)
        if sid and not await self.call(modal_client.signal, self.cl(), sid, modal_client.stop_argv(rid)):
            # the exec hung (seen live, M9a-4): end the sandbox through Modal's API now; the run reads
            # as cancelled because stop_at is set
            await self.call(self.cl().terminate, sid)

    async def pull(self, t: ModalHandle, rid: str, rel: str, dst: Path, max_mb: int | None = None) -> bool:
        """(7) From the Volume: one file, or a folder (files over max_mb stay there and are listed)."""
        cl, install = self.cl(), t.ref["install"]
        base_rel = f"runs/{remote.check_run(rid)}/"
        if not rel.endswith("/"):
            data = await self.call(cl.read, install, base_rel + rel)
            if data is None:
                return False
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            return True
        entries = await self.call(cl.listdir, install, base_rel + rel)
        for path, size in entries:
            sub = path.split(base_rel + rel, 1)[-1].lstrip("/")
            if not sub or ".." in sub.split("/") or (max_mb and size > max_mb * 1024 * 1024):
                continue
            data = await self.call(cl.read, install, path)
            if data is not None:
                out = dst / sub
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
        return bool(entries)

    def past_deadline(self, ref: dict[str, Any], slack_s: float = 0) -> bool:
        d = _ts(ref.get("deadline"))
        return d is not None and datetime.now(UTC) > d + timedelta(seconds=slack_s)

    async def release(self, rid: str) -> None:
        """(8) End the sandbox (a no-op if it has), drop the run's folder from the Volume, record the cost."""
        db = self.drv.rt.db
        self.images.pop(rid, None)
        self.stop_at.pop(rid, None)
        with db.read() as c:
            ref, price, started = lease_row(c, rid)
        if ref.get("tags") and not ref.get("terminated"):
            try:
                cl = self.cl()
                ids = {ref["sandbox_id"]} if ref.get("sandbox_id") else set()
                ids |= {x.id for x in await self.call(cl.find, ref["tags"])}  # by tag, never only by id
                for sid in ids:
                    await self.call(cl.terminate, sid)
                if ref.get("install"):
                    if lease_table(rid)[0] == "notebook_sessions":  # its folder on the sessions Volume
                        await self.call(cl.remove, f"{ref['install']}-sessions", rid)
                    else:
                        await self.call(cl.remove, ref["install"], f"runs/{rid}")
                ref["terminated"] = _now()
                if ids:
                    self.drv.line(rid, "Sandbox ended.")
            except (remote.RemoteError, RunnerError, ValueError) as e:
                self.drv.line(rid, f"Couldn't end the sandbox ({e}). Modal stops it at its time limit, and PaperPath "
                                   "checks again at its next start.")  # fmt: skip
        cost = run_cost(float(price), started, ref) if price and started else 0.0
        async with db.write() as c:
            _lease_billed(c, MODAL_ID, rid, ref, cost, bill=bool(started))

    async def orphans(self, is_live: Callable[[str], bool] | None = None) -> dict[str, Any]:
        """This install's sandboxes that no live run or notebook session owns are ended (tagged `run` or
        `session`); another install's are listed, never touched (Fable 22). Recorded on the Modal runner."""
        if _modal_token() is None:
            return {"checked": False, "terminated": [], "others": []}
        install = base.install_id(self.drv.home)
        if is_live is None:
            with self.drv.rt.db.read() as c:
                live = live_handles(c, MODAL_ID)
            is_live = live.__contains__
        done: list[dict[str, Any]] = []
        others: list[dict[str, Any]] = []
        try:
            cl = self.cl()
            for sb in await self.call(cl.find, None):
                if sb.returncode is not None:
                    continue
                if sb.tags.get("paperpath") == install:
                    owner = sb.tags.get("run") or sb.tags.get("session") or ""
                    if not is_live(owner):
                        await self.call(cl.terminate, sb.id)
                        done.append({"id": sb.id, "name": owner or sb.id})
                elif "paperpath" in sb.tags:
                    others.append(
                        {"id": sb.id, "name": sb.tags.get("run") or sb.tags.get("session") or sb.id}
                    )
            await self._sweep_session_folders(cl, install, is_live)
        except (modal_client.ModalError, RunnerError) as e:
            return {"checked": False, "error": str(e), "terminated": done, "others": others}
        res = {"checked": True, "terminated": done, "others": others, "at": _now()}
        async with self.drv.rt.db.write() as c:
            r = c.execute("SELECT config_json FROM runners WHERE id = ?", (MODAL_ID,)).fetchone()
            if r:
                cfg = _j(r[0], {})
                cfg["last_sweep"] = res
                _save_config(c, MODAL_ID, cfg)
        return res

    async def _sweep_session_folders(
        self, cl: modal_client.Adapter, install: str, is_live: Callable[[str], bool]
    ) -> None:
        """Session folders on the sessions Volume that no live session owns (one non-recursive listing, Fable
        R3-8). A session that ended in the last hour is spared: its wrap-up may still be bringing files home."""
        vol = f"{install}-sessions"
        with self.drv.rt.db.read() as c:
            recent = {r[0] for r in c.execute(
                "SELECT id FROM notebook_sessions WHERE kind = 'modal' AND (status != 'ended' OR ended_at > ?)",
                ((datetime.now(UTC) - timedelta(hours=1)).isoformat(),))}  # fmt: skip
        for name in await self.call(cl.top, vol, ""):
            if _LEASE_SESSION.fullmatch(name) and not is_live(name) and name not in recent:
                await self.call(cl.remove, vol, name)


Backend = SshBackend  # the detached interface; LocalBackend only answers detached/paid


class Remote:
    """The driver for detached runs (one instance, in Manager.remote): acquire → install → push → start →
    follow → pull → finish → release, for any backend and any owner. Every way a run ends goes through
    `finish`, so the owner's hook (award points; from M9a-2, the journal) always runs."""

    def __init__(self, mgr: impl.Manager) -> None:
        self.mgr = mgr
        self.stops: dict[str, asyncio.Event] = {}
        from paperpath.services.volume_sync import VolumeSync

        self.vols = VolumeSync(self)  # volumes on detached runners (M9c-1)
        self.backends: dict[str, Any] = {
            "local": LocalBackend(),
            "ssh": SshBackend(self),
            "runpod": RunpodBackend(self),
            "modal": ModalBackend(self),
        }

    @property
    def rt(self) -> Any:
        return self.mgr.rt

    @property
    def home(self) -> Path:
        return self.mgr.home

    def backend(self, kind: str) -> Any:
        b = self.backends.get(kind)
        if b is None:
            raise RunnerError(f"Runs on {kind} aren't supported.", 409)
        return b

    @contextlib.asynccontextmanager
    async def beating(self, be: Any, t: Any, *, syncing: bool = False) -> AsyncIterator[None]:
        """Keep a pod's dead-man from taking a long transfer for idleness: touch its heartbeat (and the
        `.syncing` marker) every BEAT_S while the block runs (§c.3). Backends without a dead-man: nothing."""
        if not getattr(be, "deadman", False):
            yield
            return

        async def beat() -> None:
            while True:
                with contextlib.suppress(remote.RemoteError):
                    await be.heartbeat(t, syncing=syncing)
                await asyncio.sleep(BEAT_S)

        task = asyncio.create_task(beat())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if syncing:
                with contextlib.suppress(remote.RemoteError):
                    await be.done_syncing(t)

    def line(self, rid: str, s: str) -> None:
        if _LEASE_SESSION.fullmatch(rid):  # a notebook session's machine: the session's own log
            self.rt.parts["kernels"].line(rid, s)
            return
        p = self.home / "runs" / rid / "log.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(s + "\n")
        self.mgr._line(rid, "run_id", s)

    def publish(self, owner: base.Owner, rid: str, status: str) -> None:
        if _LEASE_SESSION.fullmatch(rid):  # a session's status is its kernel's (notebook.kernel)
            return
        self.rt.bus.publish("impl.changed", **owner.fields, run_id=rid, status=status)

    # -- start --------------------------------------------------------------------------------------
    async def run(self, rid: str, owner: base.Owner, runner: dict[str, Any], confirm: dict[str, Any] | None,
                  build: Callable[[sqlite3.Connection], base.RunSpec]) -> str:  # fmt: skip
        db = self.rt.db
        be = self.backend(runner["kind"])
        stop = self.stops.setdefault(rid, asyncio.Event())
        ref: dict[str, Any] = {"kind": runner["kind"], "runner_id": runner["id"], "run_id": rid}
        try:
            with db.read() as c:
                spec = build(c)
            rdir = self.home / "runs" / rid
            spec.materialise(rdir)
            t = await be.acquire(rid, spec, runner, ref, confirm or {}, stop)
            if stop.is_set():
                raise asyncio.CancelledError
            async with self.beating(be, t):  # every transfer below, under the pod's heartbeat
                vol_env: dict[str, str] = {}
                try:
                    async with asyncio.TaskGroup() as tg:  # the environment and the volumes go up together
                        tg.create_task(be.install(rid, t, spec))
                        if be.kind in volume_sync.SUPPORTED:  # the attached volumes, on the host (M9c-1 §c.3)
                            ref["vol_python"] = volume_sync.python_for(t, spec.env_hash)
                            va = tg.create_task(
                                self.vols.attach(t, rid, runner["id"], direct=be.kind == "runpod")
                            )
                except BaseExceptionGroup as eg:  # the first failure, as the handler below knows it
                    raise eg.exceptions[0] from None
                if be.kind in volume_sync.SUPPORTED:
                    vol_env = va.result()
                env = {**spec.env, **await be.env(t, spec), **vol_env}
                if spec.dataset:
                    (rdir / "dataset.json").write_text(
                        json.dumps(await be.push_dataset(t, rid, spec.dataset))
                    )
                if spec.entry and not (rdir / spec.entry).exists():
                    raise impl.ImplError(f"There's no {spec.entry} in this workspace to run.")
                cmd, _ = spec.resolve(be.python(spec))
                limit = be.run_timeout(ref, spec) if hasattr(be, "run_timeout") else spec.timeout_s
                (rdir / "run.json").write_text(json.dumps(remote.run_json(cmd, env, limit, None)))
                await be.push(t, rdir, rid)
                if stop.is_set():
                    raise asyncio.CancelledError
                await be.start(t, rid, spec)
            ref["started"] = True
            ref["command_started"] = _now()
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET remote_ref_json = ?, cmd_json = ? WHERE id = ?",
                    (json.dumps(ref), json.dumps(cmd), rid),
                )
            self.line(rid, f"Running on {t.host}. You can close PaperPath: the run keeps going there.")
            return await self.follow(rid)
        except (
            asyncio.CancelledError,
            remote.RemoteError,
            runpod.RunPodError,
            impl.ImplError,
            volumes.VolumeError,
            OSError,
            ValueError,
        ) as e:
            if isinstance(e, asyncio.CancelledError) and self.mgr.closing and not stop.is_set():
                raise  # PaperPath is closing: the run stays live and is reattached (or torn down) at the next start
            cancelled = isinstance(e, asyncio.CancelledError) or stop.is_set()
            return await self.finish(
                rid, owner, None, None, error="Stopped." if cancelled else str(e), cancelled=cancelled
            )
        finally:
            self.stops.pop(rid, None)

    # -- follow (also after a restart) ---------------------------------------------------------------
    async def follow(self, rid: str) -> str:
        db = self.rt.db
        with db.read() as c:
            run = impl.run_row(c, rid)
            ref = _j(
                c.execute("SELECT remote_ref_json FROM impl_runs WHERE id = ?", (rid,)).fetchone()[0], {}
            )
        be = self.backend(ref["kind"])
        owner = base.Owner.of_run(run)
        stop = self.stops.setdefault(rid, asyncio.Event())
        t = be.target(ref)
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
                    await be.signal_stop(t, rid)
                    stop_sent = True
                    self.line(rid, "Stopping…")
            try:
                await be.heartbeat(t)
                p = await be.poll(t, rid, offset)
                if lost_since is not None:
                    self.line(rid, "Reconnected.")
                    lost_since = None
            except remote.RemoteError as e:
                if lost_since is None:
                    lost_since = loop.time()
                    self.line(rid, f"Lost the connection ({e}). The run keeps going there; retrying…")
                if stop.is_set() and loop.time() - lost_since > 30:
                    return await self._end(rid, run, owner, be, t, ref, {"returncode": None, "cancelled": True, "seconds": 0},
                                           note=f"Couldn't reach {t.host} to stop the run.")  # fmt: skip
                if be.past_deadline(ref):
                    return await self._end(rid, run, owner, be, t, ref, {"returncode": None, "timed_out": True, "seconds": 0},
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
            if ref.get("vol_python") and p.state is None:  # settled files home every SYNC_S (M9c-1)
                await self.vols.due(t, ref["vol_python"], rid, loop.time())
            if run["kind"] == "train" and loop.time() - last_tb > TB_SYNC_S:
                last_tb = loop.time()
                await self._pull_tb(be, t, rid, run)
            if be.paid and run.get("price_per_hr") and run.get("started_at"):
                cost = run_cost(float(run["price_per_hr"]), run["started_at"], ref)
                async with db.write() as c:
                    c.execute("UPDATE impl_runs SET cost_actual = ? WHERE id = ?", (cost, rid))
                limit = (
                    float(ref.get("budget") or 1e9)
                    - float(run["price_per_hr"]) * float(ref.get("reserve_s") or 0) / 3600
                )
                if cost >= limit and not stop.is_set():
                    self.line(rid, f"This run reached its ${ref['budget']:.2f} budget (less what bringing its volumes home "
                                   "needs): stopping it." if ref.get("reserve_s") else f"This run reached its ${ref['budget']:.2f} budget: stopping it.")  # fmt: skip
                    stop.set()
            if p.state is not None:
                if partial:
                    self.mgr._line(rid, "run_id", partial)
                return await self._end(rid, run, owner, be, t, ref, p.state)
            if not p.alive and p.state is None and offset > 0:
                # the wrapper is gone without a state file (host rebooted?)
                await asyncio.sleep(3)
                p2 = await be.poll(t, rid, offset)
                if p2.state is None and not p2.alive:
                    return await self._end(rid, run, owner, be, t, ref, {"returncode": None, "seconds": 0},
                                           note=f"The run stopped on {t.host} without finishing (was the host restarted?).")  # fmt: skip
            async with db.write() as c:
                ref["offset"] = offset
                c.execute("UPDATE impl_runs SET remote_ref_json = ? WHERE id = ?", (json.dumps(ref), rid))
            every = float(getattr(be, "poll_s", POLL_S))
            if stop.is_set():
                await asyncio.sleep(every)
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), every)

    async def _pull_tb(self, be: Any, t: remote.Target, rid: str, run: dict[str, Any]) -> None:
        if not run.get("tb_logdir"):
            return
        dst = Path(run["tb_logdir"])
        dst.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(remote.RemoteError):
            await be.pull(t, rid, "tb/", dst)

    async def _end(self, rid: str, run: dict[str, Any], owner: base.Owner, be: Any, t: remote.Target, ref: dict[str, Any],
                   state: dict[str, Any], note: str | None = None) -> str:  # fmt: skip
        async with self.beating(be, t, syncing=bool(ref.get("vol_python"))):
            rep = await self._collect(rid, run, be, t, ref, state)
        return await self._finish_end(rid, run, owner, t.host, ref, state, rep, note)

    async def _collect(self, rid: str, run: dict[str, Any], be: Any, t: remote.Target, ref: dict[str, Any],
                       state: dict[str, Any]) -> dict[str, Any] | None:  # fmt: skip
        """The report, TensorBoard, outputs/ and each read-write volume home: while the machine is held."""
        rep = None
        if state.get("returncode") is not None or state.get("cancelled") or state.get("timed_out"):
            with contextlib.suppress(remote.RemoteError, OSError, ValueError):
                if await be.pull(t, rid, "report.json", self.home / "runs" / rid / "report.json"):
                    rep = json.loads((self.home / "runs" / rid / "report.json").read_text())
            await self._pull_tb(be, t, rid, run)
            if (
                run["kind"] == "command"
            ):  # an experiment's outputs/ (the owner hook keeps up to 200 MB of them)
                with contextlib.suppress(remote.RemoteError, OSError):
                    await be.pull(t, rid, "outputs/", self.home / "runs" / rid / "outputs", max_mb=200)
        if ref.get("vol_python") and not state.get("missing"):  # each read-write volume's run-end version
            until = be.sync_until(ref) if hasattr(be, "sync_until") else None
            await self.vols.final(t, ref["vol_python"], rid, until=until, host_goes=be.kind == "runpod")
        return rep

    async def _finish_end(self, rid: str, run: dict[str, Any], owner: base.Owner, host: str, ref: dict[str, Any],
                          state: dict[str, Any], rep: dict[str, Any] | None, note: str | None) -> str:  # fmt: skip
        if state.get("missing"):
            note = note or f"The run's folder is gone from {host}."
        if note:
            self.line(rid, note)
        if state.get("seconds"):  # how long the command ran: billing stopped soon after (run_cost)
            ref["ran_s"] = float(state["seconds"])
            await _set_ref(self, rid, ref)
        rc = state.get("returncode")
        if rc in (137, -9) and not state.get("cancelled") and not state.get("timed_out"):
            self.line(rid, "The run was killed (exit 137): it most likely ran out of memory."
                           + (" Choose more memory for it." if ref.get("machine") else ""))  # fmt: skip
        r = proc.ProcResult(
            returncode=rc if isinstance(rc, int) else -1,
            timed_out=bool(state.get("timed_out")),
            cancelled=bool(state.get("cancelled"))
            or (self.stops.get(rid) is not None and self.stops[rid].is_set()),
            seconds=float(state.get("seconds") or 0),
        )
        return await self.finish(rid, owner, r, rep, error=note, kind=run["kind"])

    async def finish(self, rid: str, owner: base.Owner, r: proc.ProcResult | None, rep: dict[str, Any] | None, *,
                     error: str | None = None, cancelled: bool = False, kind: str | None = None) -> str:  # fmt: skip
        """Every end of a detached run: success, failure while setting up, stop, interruption, reattach."""
        db = self.rt.db
        if r is None:
            status = "cancelled" if cancelled else "failed"
            if error:
                self.line(rid, error)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET status = ?, result_json = ?, ended_at = ? WHERE id = ? AND status IN ('queued','provisioning','running')",
                    (status, json.dumps({"error": (error or "")[:1000], "tests": []}), _now(), rid),
                )
        else:
            status = await impl.finish_run(db, rid, r, rep)
            if error and status == "failed":
                async with db.write() as c:
                    c.execute(
                        "UPDATE impl_runs SET result_json = json_set(result_json, '$.error', ?) WHERE id = ?",
                        (error, rid),
                    )
        with db.read() as c:
            row = c.execute("SELECT runner_id, kind FROM impl_runs WHERE id = ?", (rid,)).fetchone()
            rkind = c.execute("SELECT kind FROM runners WHERE id = ?", (row[0],)).fetchone() if row else None
        try:  # volumes that never came back (the run ended during setup, or its folder is gone)
            await self.vols.leftover(rid)
        except Exception:
            log.warning("run %s: releasing volumes failed", rid, exc_info=True)
        await self.mgr.owner_finished(owner, rid, kind or (row[1] if row else None), r, rep)
        if rkind:
            await self.backend(rkind[0]).release(rid)
        self.mgr._flush_now()
        self.publish(owner, rid, status)
        return status

    # -- stop, reattach, orphans ------------------------------------------------------------------------
    def stop(self, rid: str) -> bool:
        ev = self.stops.get(rid)
        if ev is None:
            return False
        ev.set()
        return True

    async def reattach(self) -> int:
        """At start: follow remote runs that were going; finish (and release) runs caught mid-setup."""
        with self.rt.db.read() as c:
            rows = c.execute(
                "SELECT r.id FROM impl_runs r LEFT JOIN runners rn ON rn.id = r.runner_id "
                "WHERE r.status IN ('queued','provisioning','running') AND coalesce(rn.kind, '') != 'local'"
            ).fetchall()
            runs = [(impl.run_row(c, r[0]), _j(c.execute("SELECT remote_ref_json FROM impl_runs WHERE id = ?", (r[0],)).fetchone()[0], {}))
                    for r in rows]  # fmt: skip
        n = 0
        for run, ref in runs:
            owner = base.Owner.of_run(run)
            if ref.get("started") and ref.get("target"):
                self.mgr.tasks[owner.busy_key] = asyncio.create_task(self._reattached(run["id"]))
                n += 1
            else:
                await self.finish(
                    run["id"], owner, None, None, error="Interrupted while it was being set up."
                )
        return n

    async def _reattached(self, rid: str) -> None:
        self.line(rid, "Reattached after PaperPath restarted.")
        try:
            await self.follow(rid)
        except Exception:
            log.warning("reattach %s failed", rid, exc_info=True)

    async def sweep_orphans(self, provider: str | None = None) -> dict[str, Any]:
        """Leftover paid machines no live run owns: one provider's result, or (no provider: at start) every
        paid provider's, keyed by provider."""
        out: dict[str, Any] = {}
        for p in [provider] if provider else list(PROVIDERS):
            res: dict[str, Any] = await self.backends[p].orphans()
            if res.get("terminated"):
                self.rt.bus.publish("compute.changed", orphans=len(res["terminated"]))
            out[p] = res
        return out[provider] if provider else out
