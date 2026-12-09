"""Ollama helpers: reachability and local model listing."""

from __future__ import annotations

from typing import Any

import httpx

from paperpath.llm.registry import OLLAMA_DEFAULT_URL


async def list_models(base_url: str | None = None) -> dict[str, Any]:
    base = (base_url or OLLAMA_DEFAULT_URL).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{base}/api/tags")
            r.raise_for_status()
    except httpx.HTTPError as e:
        return {
            "reachable": False,
            "error": f"{type(e).__name__}: start Ollama with `ollama serve`",
            "models": [],
        }
    models = [
        {
            "name": m["name"],
            "size_gb": round(m.get("size", 0) / 1e9, 1),
            "family": (m.get("details") or {}).get("family"),
        }
        for m in r.json().get("models", [])
    ]
    return {"reachable": True, "models": sorted(models, key=lambda m: m["name"])}
