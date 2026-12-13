"""Providers, role routing and the agent catalogue."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from paperpath.api.deps import DB, RT
from paperpath.llm import registry as reg
from paperpath.llm.ollama import list_models
from paperpath.services import secrets
from paperpath.services.providers import test_provider

router = APIRouter(tags=["providers"])


class ProviderIn(BaseModel):
    kind: reg.ProviderKind
    name: str
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    is_default: bool = False
    api_key: str | None = None  # write-only; goes to the OS keyring


class ProviderPatch(BaseModel):
    name: str | None = None
    model: str | None = None
    base_url: str | None = None
    is_default: bool | None = None
    api_key: str | None = None


def _out(cfg: reg.ProviderConfig) -> dict[str, Any]:
    d = cfg.model_dump(exclude={"secret_ref"})
    d["has_key"] = bool(cfg.secret_ref and secrets.get_secret(cfg.secret_ref))
    return d


@router.get("/providers")
async def list_providers(db: DB) -> list[dict[str, Any]]:
    with db.read() as c:
        return [_out(p) for p in reg.list_providers(c)]


@router.get("/providers/catalogue")
async def catalogue() -> dict[str, Any]:
    return {
        "api": (
            [{"id": reg.DEV_TEST_PROVIDER, "installed": True, "install_hint": None}] if reg.dev_mode() else []
        )
        + [p.__dict__ for p in reg.api_provider_catalogue()],
        "codex": reg.codex_login_status()
        | {"default_model": reg.codex_default_model(), "cli": shutil.which("codex") is not None},
        "claude_code": {"cli": shutil.which("claude") is not None},
        "terms": {
            "warning": reg.TERMS_WARNING,
            "url": reg.TERMS_URL,
            "subscription_kinds": sorted(reg.SUBSCRIPTION_KINDS),
        },
        "ollama": await list_models(),
        "roles": list(reg.ROLES),
    }


def _no_subscription_default(kind: str, is_default: bool | None) -> None:
    if is_default and kind in reg.SUBSCRIPTION_KINDS:
        raise HTTPException(
            422, "a subscription-login provider can't be the default; route individual roles to it instead"
        )


@router.post("/providers", status_code=201)
async def create_provider(body: ProviderIn, db: DB, rt: RT) -> dict[str, Any]:
    _no_subscription_default(body.kind, body.is_default)
    try:
        cfg = reg.ProviderConfig(**body.model_dump(exclude={"api_key"}))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if body.api_key:
        cfg = cfg.model_copy(update={"secret_ref": secrets.provider_ref(cfg.id)})
        secrets.set_secret(cfg.secret_ref, body.api_key)  # type: ignore[arg-type]
    elif cfg.kind == "api" and cfg.provider != reg.DEV_TEST_PROVIDER:
        raise HTTPException(422, "an API key is required for kind=api")
    try:
        async with db.write() as c:
            cfg = reg.upsert_provider(c, cfg)
    except reg.ProviderError as e:
        raise HTTPException(422, str(e)) from e
    rt.router.invalidate()
    return _out(cfg)


@router.patch("/providers/{provider_id}")
async def patch_provider(provider_id: str, body: ProviderPatch, db: DB, rt: RT) -> dict[str, Any]:
    with db.read() as c:
        cfg = reg.get_provider(c, provider_id)
    if cfg is None:
        raise HTTPException(404, "no such provider")
    _no_subscription_default(cfg.kind, body.is_default)
    upd = body.model_dump(exclude_none=True, exclude={"api_key"})
    if body.api_key:
        ref = cfg.secret_ref or secrets.provider_ref(cfg.id)
        secrets.set_secret(ref, body.api_key)
        upd["secret_ref"] = ref
    changed = (
        any(k in upd and upd[k] != getattr(cfg, k) for k in ("model", "base_url")) or body.api_key is not None
    )
    if changed and "last_test" in cfg.capabilities:
        # A different model, endpoint or key makes the old test result meaningless (a rename doesn't).
        upd["capabilities"] = {k: v for k, v in cfg.capabilities.items() if k != "last_test"}
    try:
        cfg = reg.ProviderConfig(**(cfg.model_dump() | upd))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    try:
        async with db.write() as c:
            cfg = reg.upsert_provider(c, cfg)
    except reg.ProviderError as e:
        raise HTTPException(422, str(e)) from e
    rt.router.invalidate()
    return _out(cfg)


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: str, db: DB, rt: RT) -> None:
    async with db.write() as c:
        reg.delete_provider(c, provider_id)
    rt.router.invalidate()


@router.post("/providers/{provider_id}/test")
async def test(provider_id: str, db: DB, rt: RT) -> dict[str, Any]:
    with db.read() as c:
        cfg = reg.get_provider(c, provider_id)
    if cfg is None:
        raise HTTPException(404, "no such provider")
    result = await test_provider(rt.factory, cfg)
    # Remember the outcome so the providers list and role routing can show it after a reload.
    last = {k: result.get(k) for k in ("ok", "full_capability", "stage", "error", "checks")} | {"at": _now()}
    async with db.write() as c:
        fresh = reg.get_provider(c, provider_id)
        if fresh is not None:
            reg.upsert_provider(
                c, fresh.model_copy(update={"capabilities": fresh.capabilities | {"last_test": last}})
            )
    return result


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@router.get("/routing")
async def get_routing(db: DB) -> dict[str, Any]:
    with db.read() as c:
        return {"roles": list(reg.ROLES), "routing": reg.get_routing(c), "parents": reg.PARENT_ROLE}


@router.put("/routing")
async def put_routing(body: dict[str, str | None], db: DB, rt: RT) -> dict[str, Any]:
    try:
        async with db.write() as c:
            reg.set_routing(c, body)
    except reg.ProviderError as e:
        raise HTTPException(422, str(e)) from e
    rt.router.invalidate()
    return await get_routing(db)
