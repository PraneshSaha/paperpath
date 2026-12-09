"""AgentDefinition = a pydantic-ai AgentSpec + PaperPath's `metadata.paperpath` block."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.agent.spec import AgentSpec

from paperpath.agents.deps import Limits


class PaperPathMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="Bump on ANY prompt change; recorded in agent_runs.")
    role: str = Field(description="Routing role → provider (Preferences → Agent roles).")
    deps: str = Field(description="Deps model name registered in the TypeRegistry.")
    output: str = Field(default="text", description='"text" or an output model name.')
    fragments: list[str] = []
    conversation: Literal["thread", "socratic"] | None = None
    stream: bool = False
    user_template: str = ""
    limits: Limits = Limits()
    is_probe: bool = Field(default=False, description="Spike/probe agent: excluded from production routing.")


class AgentDefinition(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    source: Path
    spec: AgentSpec  # validated view (fragments NOT yet appended)
    raw: dict[str, Any]  # the YAML exactly as written: what Agent.from_spec receives
    meta: PaperPathMeta
    fragments_text: list[str]  # resolved fragment bodies, in order

    @property
    def instructions(self) -> list[str]:
        raw = self.spec.instructions
        items = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
        return [str(getattr(i, "source", i)) for i in items] + self.fragments_text

    def prompt_hash(self) -> str:
        """Hash of everything that shapes the prompt. A change requires a `version` bump."""
        payload = {
            "instructions": self.instructions,
            "user_template": self.meta.user_template,
            "model_settings": self.spec.model_settings,
            "capabilities": self.raw.get("capabilities") or [],
            "output": self.meta.output,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def spec_for_build(self) -> dict[str, Any]:
        """The AgentSpec dict handed to Agent.from_spec: fragments appended, our metadata kept."""
        d = dict(self.raw)
        d.pop("$schema", None)
        d["instructions"] = self.instructions
        return d
