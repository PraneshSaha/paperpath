"""GET/PUT /api/settings (non-secret preferences) and /api/settings/data-sources (S2 key, OpenAlex email)."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr

from paperpath.api.deps import DB, RT
from paperpath.ingest.http import unreachable_message
from paperpath.services import prefs, secrets

router = APIRouter(tags=["settings"])


@router.get("/settings")
async def read_settings(db: DB) -> dict[str, Any]:
    with db.read() as c:
        return prefs.all_prefs(c)


@router.put("/settings")
async def write_settings(body: dict[str, Any], db: DB) -> dict[str, Any]:
    unknown = set(body) - set(prefs.DEFAULTS)
    if unknown:
        raise HTTPException(422, f"unknown settings: {sorted(unknown)}")
    try:
        body = {k: prefs.check_pref(k, v) for k, v in body.items()}
    except prefs.BadPref as e:
        raise HTTPException(422, str(e)) from None
    with db.read() as c:
        merged = {**prefs.all_prefs(c), **body}
    if merged["daily_goal_ceiling"] < merged["daily_goal_floor"]:
        raise HTTPException(422, "The ceiling can't be below the floor.")
    async with db.write() as c:
        for k, v in body.items():
            prefs.put_pref(c, k, v)
    with db.read() as c:
        return prefs.all_prefs(c)


class WebSearchOut(BaseModel):
    available: bool  # some provider you added can run the path builder's web search
    provider: str = ""  # the provider that searches (or the routed one, when none can)
    model: str = ""
    fallback: bool = False  # the routed provider can't search, so `provider` searches for it
    routed: str = ""  # "name (model)" routed to the path builder
    chosen: bool = False  # it searches because it was picked under "Search with"


class SearchChoice(BaseModel):
    id: str
    name: str
    model: str


class DataSourcesOut(BaseModel):
    s2_key_masked: str | None
    openalex_key_masked: str | None = None
    openalex_email: str | None
    path_web_search: bool = True  # the learner's switch
    web_search: WebSearchOut = WebSearchOut(available=False)
    path_web_search_provider: str | None = None  # the "Search with" choice; None = Automatic
    web_search_choices: list[SearchChoice] = []  # providers you added that can search


class DataSourcesIn(BaseModel):
    s2_key: str | None = None  # "" clears it
    openalex_key: str | None = None  # "" clears it
    openalex_email: EmailStr | None = None
    clear_openalex_email: bool = False
    path_web_search: bool | None = None
    path_web_search_provider: str | None = None  # a provider id; "" = Automatic


@router.get("/settings/data-sources")
async def read_data_sources(db: DB, rt: RT) -> DataSourcesOut:
    with db.read() as c:
        email = prefs.get_pref(c, "openalex_email")
        web_on = bool(prefs.get_pref(c, "path_web_search"))
        chosen = prefs.get_pref(c, "path_web_search_provider")
    info = rt.factory.web_search_for("path_web_scout") if rt.factory is not None else None
    cands = getattr(rt.router, "web_search_candidates", None)
    choices = [SearchChoice(id=p.id, name=p.name, model=p.model or "") for p in cands()] if cands else []
    return DataSourcesOut(
        s2_key_masked=secrets.mask(secrets.get_secret(secrets.S2_API_KEY)),
        openalex_key_masked=secrets.mask(secrets.get_secret(secrets.OPENALEX_API_KEY)),
        openalex_email=email,
        path_web_search=web_on,
        path_web_search_provider=chosen,
        web_search_choices=choices,
        web_search=WebSearchOut(
            available=info.available,
            provider=info.provider,
            model=info.model,
            fallback=info.fallback,
            routed=info.routed,
            chosen=info.chosen,
        )
        if info is not None
        else WebSearchOut(available=False),
    )


@router.put("/settings/data-sources")
async def write_data_sources(body: DataSourcesIn, db: DB, rt: RT) -> DataSourcesOut:
    if body.s2_key is not None:
        if body.s2_key == "":
            secrets.delete_secret(secrets.S2_API_KEY)
        else:
            secrets.set_secret(secrets.S2_API_KEY, body.s2_key)
    if body.openalex_key is not None:
        if body.openalex_key.strip() == "":
            secrets.delete_secret(secrets.OPENALEX_API_KEY)
        else:
            secrets.set_secret(secrets.OPENALEX_API_KEY, body.openalex_key)  # set_secret trims
    if body.openalex_email is not None or body.clear_openalex_email:
        async with db.write() as c:
            prefs.put_pref(
                c, "openalex_email", None if body.clear_openalex_email else str(body.openalex_email)
            )
    if body.path_web_search is not None:
        async with db.write() as c:
            prefs.put_pref(c, "path_web_search", body.path_web_search)
    if body.path_web_search_provider is not None:
        pid = body.path_web_search_provider or None
        cands = getattr(rt.router, "web_search_candidates", None)
        if pid is not None and (cands is None or pid not in {p.id for p in cands()}):
            raise HTTPException(
                422, "That provider can't search the web. Pick one from the list, or Automatic."
            )
        async with db.write() as c:
            prefs.put_pref(c, "path_web_search_provider", pid)
    return await read_data_sources(db, rt)


@router.post("/settings/data-sources/test-openalex")
async def test_openalex_key() -> dict[str, Any]:
    """Ask OpenAlex's /rate-limit endpoint (it needs a key) whether the stored key works."""
    key = secrets.get_secret(secrets.OPENALEX_API_KEY)
    if not key:
        return {"ok": False, "has_key": False, "error": "no key saved"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get("https://api.openalex.org/rate-limit", params={"api_key": key})
    except httpx.HTTPError as e:
        return {"ok": False, "has_key": True, "error": unreachable_message("OpenAlex", e)}
    if r.status_code == 200:
        return {"ok": True, "has_key": True, "detail": "key accepted"}
    if r.status_code in (401, 403):
        return {"ok": False, "has_key": True, "error": "key rejected by OpenAlex"}
    if r.status_code == 429:
        return {
            "ok": False,
            "has_key": True,
            "rate_limited": True,
            "error": "OpenAlex is limiting requests; try again later",
        }
    return {"ok": False, "has_key": True, "error": f"OpenAlex answered {r.status_code}"}


@router.post("/settings/data-sources/test-s2")
async def test_s2_key() -> dict[str, Any]:
    key = secrets.get_secret(secrets.S2_API_KEY)
    headers = {"x-api-key": key} if key else {}
    url = "https://api.semanticscholar.org/graph/v1/paper/arXiv:1504.08083?fields=title"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(url, headers=headers)
    except httpx.HTTPError as e:
        return {"ok": False, "has_key": bool(key), "error": unreachable_message("Semantic Scholar", e)}
    if r.status_code == 200:
        return {
            "ok": True,
            "has_key": bool(key),
            "detail": "key accepted" if key else "keyless (shared pool)",
        }
    if r.status_code in (401, 403):
        return {"ok": False, "has_key": bool(key), "error": "key rejected by Semantic Scholar"}
    if r.status_code == 429:
        return {
            "ok": False,
            "has_key": bool(key),
            "rate_limited": True,
            "error": (
                "reachable, but rate-limited right now (429). Normal on the shared keyless pool; builds wait and retry"
                if not key
                else "reachable, but rate-limited right now (429); builds wait and retry"
            ),
        }
    return {"ok": False, "has_key": bool(key), "error": f"HTTP {r.status_code}"}
