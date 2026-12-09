"""JSON Schema for agent YAML: pydantic-ai's AgentSpec schema (with our capabilities) + metadata.paperpath."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic_ai.agent.spec import AgentSpec

from paperpath.agents.capabilities import CUSTOM_CAPABILITIES
from paperpath.agents.factory.definition import PaperPathMeta
from paperpath.agents.factory.loader import SPECS_DIR


def build_schema() -> dict[str, Any]:
    schema: dict[str, Any] = AgentSpec.model_json_schema_with_capabilities(CUSTOM_CAPABILITIES)
    meta = PaperPathMeta.model_json_schema()
    defs = schema.setdefault("$defs", {})
    defs.update(meta.pop("$defs", {}))
    defs["PaperPathMeta"] = meta
    schema.setdefault("properties", {})["metadata"] = {
        "type": "object",
        "properties": {"paperpath": {"$ref": "#/$defs/PaperPathMeta"}},
        "required": ["paperpath"],
    }
    schema["title"] = "PaperPath agent definition"
    return schema


def write_schema(path: Path | None = None) -> Path:
    path = path or SPECS_DIR / "agent_definition.schema.json"
    path.write_text(json.dumps(build_schema(), indent=1, sort_keys=True) + "\n")
    return path
