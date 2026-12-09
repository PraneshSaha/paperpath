"""TopicSpec: what the path is about. M3 derives it with IntentAgent; M0 uses hand-written fixtures."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

Depth = Literal["overview", "standard", "deep"]
DEPTH_BUDGET: dict[str, tuple[int, int]] = {  # (spine max, total selected)
    "overview": (6, 10),
    "standard": (10, 18),
    "deep": (16, 28),
}


class TopicSpec(BaseModel):
    slug: str
    title: str
    core_query: str
    aliases: list[str] = []
    subtopics: list[str] = Field(min_length=1)
    landmarks: list[str] = []  # paper titles that anchor the path
    must_include: list[str] = []  # quality check only: titles that must be on the spine, in year order
    depth: Depth = "standard"


def load_topicspec(path: Path) -> TopicSpec:
    return TopicSpec.model_validate(yaml.safe_load(path.read_text()))
