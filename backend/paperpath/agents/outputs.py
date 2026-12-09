"""Output models referenced by name from agent definitions (`metadata.paperpath.output`).

Rule: no `dict[...]` anywhere (strict JSON-schema output rejects free-form objects); use
`list[KeyValue]` instead. The registry enforces this when an agent is built.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class KeyValue(BaseModel):
    key: str
    value: str


class ProbeAuthor(BaseModel):
    name: str
    affiliation: str | None = None


class ProbePaperFacts(BaseModel):
    """Nested structured output for the probe_structured spike agent."""

    title: str
    year: int = Field(ge=1900, le=2100)
    authors: list[ProbeAuthor]
    key_contributions: list[str] = Field(min_length=2, max_length=5)
    notes: list[KeyValue] = []


class Pong(BaseModel):
    ok: bool
    echo: str
