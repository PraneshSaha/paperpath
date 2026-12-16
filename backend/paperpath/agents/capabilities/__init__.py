"""Custom pydantic-ai capabilities, referenced BY CLASS NAME in agent YAML (`capabilities:`).

Every class listed in CUSTOM_CAPABILITIES is passed to `Agent.from_spec(custom_capability_types=…)`.
Toolsets are wrapped in named capabilities because raw toolsets are not spec-serialisable.
"""

from __future__ import annotations

from paperpath.agents.capabilities.budget import ToolCallBudget
from paperpath.agents.capabilities.probe import ProbeTools
from paperpath.agents.capabilities.reader import (
    GraphTools,
    LibraryTools,
    PaperTools,
    ReadingTools,
    ResearchTools,
)
from paperpath.agents.capabilities.scholar_search import ScholarSearchTools
from paperpath.agents.capabilities.untrusted import UntrustedContent

CUSTOM_CAPABILITIES = (
    ToolCallBudget,
    UntrustedContent,
    ProbeTools,
    PaperTools,
    LibraryTools,
    GraphTools,
    ReadingTools,
    ResearchTools,
    ScholarSearchTools,
)

__all__ = [
    "CUSTOM_CAPABILITIES",
    "GraphTools",
    "LibraryTools",
    "PaperTools",
    "ProbeTools",
    "ReadingTools",
    "ResearchTools",
    "ScholarSearchTools",
    "ToolCallBudget",
    "UntrustedContent",
]
