"""Read-only agent catalogue + prompt previews (Preferences → Agents)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from paperpath.agents.factory.fixtures import fixture_names, load_fixture
from paperpath.api.deps import RT

router = APIRouter(tags=["agents"])


@router.get("/agents")
async def list_agents(rt: RT) -> list[dict[str, Any]]:
    f = rt.factory
    return [
        {
            "id": d.id,
            "version": d.meta.version,
            "role": d.meta.role,
            "deps": d.meta.deps,
            "output": d.meta.output,
            "description": str(d.spec.description or ""),
            "is_probe": d.meta.is_probe,
            "capabilities": [
                c if isinstance(c, str) else next(iter(c)) for c in d.raw.get("capabilities") or []
            ],
            "fixtures": fixture_names(f.specs_dir, d.id),
        }
        for d in sorted(f.definitions.values(), key=lambda d: (d.meta.is_probe, d.id))
    ]


@router.get("/agents/{agent_id}/preview")
async def preview(agent_id: str, rt: RT, fixture: str = "default") -> dict[str, Any]:
    f = rt.factory
    if agent_id not in f.definitions:
        raise HTTPException(404, "no such agent")
    d = f.definition(agent_id)
    try:
        deps = load_fixture(f.specs_dir, agent_id, fixture, d.meta.deps, f.types)
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, str(e)) from e
    p = f.render_preview(agent_id, deps)
    return {
        "id": p.agent_id,
        "version": p.version,
        "instructions": p.instructions,
        "user_message": p.user_message,
    }
