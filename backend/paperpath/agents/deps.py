"""Deps models: the ONE render context for every agent (PLAN §3.5 templating nomenclature).

Both `instructions` (rendered by pydantic-ai) and `user_template` (rendered by the factory) render
against the same deps object, so a variable has exactly one name everywhere. Top-level fields are
the fixed namespaces; nothing else may appear at the top level of a template.

Runtime services (DB, HTTP clients, event emitter) live on `services`, which templates cannot see
(it is excluded from the template schema).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

NAMESPACES = ("learner", "path", "paper", "anchor", "topic", "quiz", "exercise", "debate", "input", "limits")


class Learner(BaseModel):
    name: str = "there"
    weak_concepts: list[str] = []
    mastered_concepts: list[str] = []


class PathCtx(BaseModel):
    title: str = ""
    stage_title: str = ""
    read_papers: list[str] = []


class PaperCtx(BaseModel):
    paper_id: int | None = None
    title: str = ""
    year: int | None = None
    section_titles: list[str] = []


class Anchor(BaseModel):
    page: int | None = None
    quote: str = ""  # UNTRUSTED (paper text)
    context: str = ""  # UNTRUSTED (paper text)
    is_popover: bool = False


class TopicCtx(BaseModel):
    core_query: str = ""
    subtopics: list[str] = []


class Limits(BaseModel):
    """Numbers from a definition's `metadata.paperpath.limits`. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")
    word_budget: int | None = None
    request_limit: int | None = None
    max_tool_calls: int | None = None
    max_questions: int | None = None


class Input(BaseModel):
    """What the learner typed for this call. UNTRUSTED: only allowed in user_template data tags."""

    model_config = ConfigDict(extra="allow")
    question: str = ""
    answer: str = ""
    code: str = ""


class BaseDeps(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    learner: Learner = Learner()
    path: PathCtx | None = None
    paper: PaperCtx | None = None
    anchor: Anchor | None = None
    topic: TopicCtx | None = None
    input: Input = Input()
    limits: Limits = Limits()
    services: Any = Field(default=None, exclude=True, json_schema_extra={"hidden": True})


# Fields holding untrusted text: the linter rejects them inside `instructions` (rule 7).
UNTRUSTED_PATHS = ("anchor.quote", "anchor.context", "input.")


# ---- probe deps (M0 spikes) -----------------------------------------------------------------
class FixturePage(BaseModel):
    page: int
    text: str


class FixturePaper(BaseModel):
    """A small in-memory paper so tool round-trips can be tested without the library (M1)."""

    title: str
    year: int
    abstract: str
    sections: list[str]
    pages: list[FixturePage]


class ProbeDeps(BaseDeps):
    fixture: FixturePaper | None = Field(default=None, exclude=True)
