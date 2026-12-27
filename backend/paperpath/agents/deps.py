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

NAMESPACES = (
    "learner",
    "path",
    "paper",
    "anchor",
    "topic",
    "quiz",
    "exercise",
    "debate",
    "discussion",
    "review",
    "input",
    "limits",
)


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
    page: int | None = None  # 1-based, for display
    quote: str = ""  # UNTRUSTED (paper text)
    context: str = ""  # UNTRUSTED (paper text)
    section: str = ""  # UNTRUSTED (paper text): the section the anchor sits in
    is_popover: bool = False
    has_image: bool = False  # an area crop is attached to the user message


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


def data_text(text: str | None, limit: int | None = None) -> str:
    """Untrusted text (a paper's title or abstract) made safe to put inside a prompt's data tags: angle
    brackets become look-alikes, so it can't close the tag it sits in or open one of its own. Cut to `limit`
    characters first. Every agent that lists papers in its user message passes them through this."""
    t = (text or "")[:limit] if limit else (text or "")
    return t.replace("<", "‹").replace(">", "›")


# Fields holding untrusted text: the linter rejects them inside `instructions` (rule 7).
UNTRUSTED_PATHS = ("anchor.quote", "anchor.context", "anchor.section", "input.")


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


# ---- reader Q&A (M2) ------------------------------------------------------------------------------
class QARunState:
    """Mutable per-run state the reader tools write to (not a template namespace).

    `emit_ref` pushes a chip to the UI as soon as `cite_reading` attaches it.
    """

    def __init__(self, emit_ref: Any = None) -> None:
        self.refs: list[dict[str, Any]] = []
        self.ref_keys: set[tuple[Any, ...]] = set()
        self.known_papers: dict[int, str] = {}
        self._emit = emit_ref

    def emit_ref(self, ref: dict[str, Any]) -> None:
        if self._emit is not None:
            self._emit(ref)


class ReviewCtx(BaseModel):
    """Trusted: a "Discuss this pass" thread. The learner's answers are UNTRUSTED and live under
    input.review_items [{n, question, answer, removed}] (numbered as the thread's answer chips, M14 §14.1.8);
    the scorecard, when there is one, under input.scorecard.

    `scored`: this turn carries a scorecard the learner can see (M14 §14.1.3). `stale`: the answers changed
    after that score. `about`: the learner linked this reply to answer n ("2") or the whole pass ("pass"),
    "" when not (M14b §14.6); set by the server from the request, never from the learner's text."""

    pass_no: int = 0
    title: str = ""
    scored: bool = False
    stale: bool = False
    about: str = ""


class ReaderQADeps(BaseDeps):
    qa: Any = Field(default_factory=QARunState, exclude=True, json_schema_extra={"hidden": True})
    review: ReviewCtx | None = None


class PassScoreDeps(BaseDeps):
    """The pass score grader (M14 §14.1.3). The learner's answers and the paper's passages are UNTRUSTED and
    live under `input`: input.items [{n, kind, question, answer}], input.passages [{n, page, section, text}]."""


class MechanismDeps(BaseDeps):
    """Pass 4's mechanism suggester (M16 §16.1.3). The paper's title, abstract and passages and the learner's
    pass 2/3 answers are UNTRUSTED and live under `input`: input.title, input.abstract, input.passages [{n,
    page, section, text}], input.answers [{key, pass_no, question, answer, signal}]."""


# ---- path builder (M3) ----------------------------------------------------------------------------
class PathBuildDeps(BaseDeps):
    """Path-builder agents. Paper titles and abstracts come from outside services, so they're UNTRUSTED
    and live under `input` (only in user_template data tags): input.papers, input.candidates, input.groups."""


# ---- quizzes and review (M4) ----------------------------------------------------------------------
class QuizDeps(BaseDeps):
    """Quiz generation and grading. Paper text and learner answers are UNTRUSTED and live under `input`:
    input.pages [{page, text}], input.concepts, input.avoid (QuizGen); input.items [{n, prompt, key,
    rubric, response}] (QuizGrade); input.front, input.back, input.answer (review grading)."""


# ---- implementation exercises (M5) ----------------------------------------------------------------
class ExerciseCtx(BaseModel):
    """Trusted exercise facts set by PaperPath (never model or user text): the level, the hint number, and
    a failing test's name reduced to an identifier."""

    level: int = 1
    level_name: str = "components"
    hint: int = 0
    test: str = ""


class ImplDeps(BaseDeps):
    """Implementation exercise authoring and hints. Paper text, your code and test output are UNTRUSTED and
    live under `input`: input.pages, input.concepts, input.previous (files of
    earlier levels), input.feedback (the last validation failure) for ImplAuthor; input.spec, input.files,
    input.output for ImplHint. Level, hint number and test name are trusted and live under `exercise`."""

    exercise: ExerciseCtx = ExerciseCtx()


# ---- open problems and the Socratic stage (M6) ----------------------------------------------------
class DebateCtx(BaseModel):
    """Trusted facts of a Socratic session set by PaperPath: the turn number and the turn limits."""

    turn: int = 1
    min_turns: int = 4
    max_turns: int = 8
    closing: bool = False  # the last turn: wrap up instead of challenging again


class OpenProblemsDeps(BaseDeps):
    """The open-problems miner. Paper titles and text are UNTRUSTED and live under `input`: input.papers
    [{key, title, year, kind, text}]."""


class SocraticDeps(BaseDeps):
    """The Socratic opponent and its assessor. The learner's words, paper titles and abstracts and the
    sourced problems are UNTRUSTED and live under `input`: input.answer (first turn), input.reply (later
    turns), input.papers, input.problems, input.transcript (assessor)."""

    debate: DebateCtx = DebateCtx()


# ---- the five passes (M7) -------------------------------------------------------------------------
class PassDimensionsDeps(BaseDeps):
    """Proposes pass 2's dimensions for a path. Paper titles, abstracts and the learner's existing dimension
    names are UNTRUSTED and live under `input`: input.topic, input.papers [{title, year, abstract}],
    input.existing [names]."""


# ---- research agents and discussions (M10) ---------------------------------------------------------
class AgentCtx(BaseModel):
    """Trusted: one discussion member. `speciality` is the learner's own text (their instructions to this
    agent); it is rendered as data, never as template syntax."""

    name: str = ""
    speciality: str = ""


class DiscussionCtx(BaseModel):
    """Trusted facts of a discussion set by PaperPath (docs/phases/M10.md §10.2). Everything the agents
    discuss (the context, the transcript, other agents' words) is UNTRUSTED and lives under `input`:
    input.context, input.transcript [{speaker, text}], input.omitted, input.tool_notes."""

    agent: AgentCtx = AgentCtx()
    others: list[AgentCtx] = []
    kind: str = ""  # experiment | question | journal
    about: str = ""  # set by PaperPath: "an experiment", "a question from the learner's question bank", …
    round: int = 1
    rounds: int = 1
    later_round: bool = False  # round 2+: answer the other agents
    look_back: bool = False
    opening: bool = False  # nobody has spoken yet: the agent opens (a Look back's Reviewer)
    tools: bool = True  # False: this model can't use tools, so the agent was given none


class DiscussionScope:
    """Per-turn state for discussion tools (not a template namespace): the papers the agents may read in
    full, and the discussion for the run records."""

    def __init__(self, discussion_id: str = "", paper_ids: tuple[int, ...] = ()) -> None:
        self.discussion_id = discussion_id
        self.paper_ids = paper_ids


class DiscussionDeps(BaseDeps):
    discussion: DiscussionCtx = DiscussionCtx()
    qa: Any = Field(default_factory=QARunState, exclude=True, json_schema_extra={"hidden": True})
    scope: Any = Field(default_factory=DiscussionScope, exclude=True, json_schema_extra={"hidden": True})
