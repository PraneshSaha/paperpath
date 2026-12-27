"""Output models referenced by name from agent definitions (`metadata.paperpath.output`).

Rule: no `dict[...]` anywhere (strict JSON-schema output rejects free-form objects); use
`list[KeyValue]` instead. The registry enforces this when an agent is built.
"""

from __future__ import annotations

from typing import Any, Literal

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


# ---- path builder (M3) ----------------------------------------------------------------------------
class WebPaper(BaseModel):
    title: str = Field(description="The paper's exact title as published")
    year: int | None = None
    arxiv_id: str = Field(default="", description="arXiv id if you saw one, e.g. 1504.08083; else empty")
    doi: str = Field(default="", description="DOI if you saw one; else empty")
    why: str = Field(default="", description="One short phrase: why people recommend it for this topic")
    source_url: str = Field(default="", description="The page where you found it recommended")


class WebScoutOut(BaseModel):
    """Web scout: papers the web recommends for learning a topic (each is checked against the databases)."""

    papers: list[WebPaper] = Field(default=[], max_length=15)
    note: str = Field(default="", description="One sentence on what you searched and found")


class SurveyCheck(BaseModel):
    paper: int = Field(description="The paper's number in the list")
    kind: Literal["primary", "list", "in_depth"] = Field(
        description="primary: it presents its own method or results; list: a survey that mostly lists "
        "papers; in_depth: a survey that teaches the field"
    )
    reason: str = Field(default="", description="A few words: what made you decide")


class SurveyChecks(BaseModel):
    """Survey check: which papers are surveys at all, and which surveys teach the field in depth."""

    checks: list[SurveyCheck] = Field(default=[], max_length=12)


class AnswerCheck(BaseModel):
    paper: int = Field(description="The paper's number in the list")
    likely: Literal["may_answer", "related", "unlikely"] = Field(
        description="may_answer: its abstract addresses the question; related: same problem, not this "
        "question; unlikely: neither"
    )
    why: str = Field(default="", description="At most 30 words: what in the abstract made you decide")
    evidence: str = Field(
        default="",
        description="One sentence copied exactly from this paper's abstract that supports your answer; empty "
        "when there is none",
    )


class AnswerScreen(BaseModel):
    """Find answers (M12): which follow-up papers may answer the learner's question, with a quoted sentence."""

    checks: list[AnswerCheck] = Field(default=[], max_length=40)


class TopicSpecOut(BaseModel):
    """IntentAgent: what a path about the learner's topic should cover."""

    title: str = Field(description="A short path title, e.g. 'R-CNN and region-based object detection'")
    core_query: str = Field(description="The search query that best names the topic")
    aliases: list[str] = Field(default=[], max_length=5, description="Other names people search for")
    subtopics: list[str] = Field(min_length=2, max_length=6, description="The main threads a path must cover")
    landmark_titles: list[str] = Field(
        min_length=1,
        max_length=8,
        description="Exact titles of well-known papers that define the topic, oldest first. Only papers you are sure exist.",
    )
    arxiv_categories: list[str] = Field(default=[], max_length=4)
    scope_notes: str = Field(default="", description="One sentence on what is in and out of scope")
    shape: Literal["story", "map"] = Field(
        default="map",
        description="story: the request names one method or model, so the path tells its story (why it "
        "came, how it works, its shortcomings, what improved it). map: a field or problem, so the path "
        "goes from the foundations through each family of approaches to recent work",
    )
    shape_reason: str = Field(default="", description="A few words on why this shape")
    focus_method: str = Field(
        default="",
        description="For a story: the exact title of the paper that introduced the method. Empty for a map.",
    )


class PaperConcepts(BaseModel):
    paper: int = Field(description="The paper's number from the list")
    introduces: list[str] = Field(
        default=[], max_length=4, description="Ideas this paper is where readers learn them"
    )
    uses: list[str] = Field(default=[], max_length=6, description="Ideas from earlier work it relies on")
    improves: list[str] = Field(default=[], max_length=3, description="Earlier ideas it improves")
    implementability: Literal["full", "partial", "theory"] = Field(
        description="full: the core method can be coded and tested on a small dataset; partial: a key component can; theory: neither"
    )
    component: str = Field(default="", description="What to implement, e.g. 'RoI pooling layer'")
    dataset: str = Field(default="", description="The dataset the paper reports results on, as it names it")


class ConceptDef(BaseModel):
    name: str = Field(description="Short noun phrase, e.g. 'RoI pooling'")
    description: str = Field(description="One plain sentence a newcomer understands")


class ConceptBatch(BaseModel):
    """ConceptAgent: concepts and implementability for a batch of papers (abstracts only)."""

    papers: list[PaperConcepts]
    concepts: list[ConceptDef] = Field(description="Every concept named above, defined once")


class MergeGroup(BaseModel):
    canonical: str = Field(description="The best name for the group")
    members: list[str] = Field(min_length=1)


class ConceptMerge(BaseModel):
    """Concept merge pass: which candidate groups name the same idea."""

    groups: list[MergeGroup] = Field(description="Only groups whose members really are the same idea")


class StagePlan(BaseModel):
    stage: int
    title: str = Field(description="A short stage name, e.g. 'Two-stage detection'")
    summary: str = Field(default="", description="One sentence on what this stage teaches")


class NodePlan(BaseModel):
    paper: int
    why: str = Field(
        description="Why read this paper here, in one or two sentences, linked to the previous papers"
    )
    focus: str = Field(default="", description="Sections or ideas to read closely")
    skip: str = Field(default="", description="What to skim or skip; empty if nothing")


class BridgeNote(BaseModel):
    from_paper: int
    to_paper: int
    text: str = Field(description="How the second paper builds on the first, in one sentence")


class SwapSuggestion(BaseModel):
    remove: int = Field(description="Number of a paper on the path")
    add: int = Field(description="Number of a candidate, without its c (for [c2] write 2)")
    reason: str


class PathPlan(BaseModel):
    """PedagogyAgent: names, notes and bridges for an ordered path."""

    title: str = Field(description="A short title for the whole path")
    stages: list[StagePlan]
    nodes: list[NodePlan]
    bridges: list[BridgeNote] = []
    swaps: list[SwapSuggestion] = Field(default=[], max_length=2)


# ---- quizzes and review (M4) ----------------------------------------------------------------------
class QuizQuestionOut(BaseModel):
    kind: Literal["mcq", "short"]
    prompt: str = Field(description="The question, answerable from the paper")
    options: list[str] = Field(default=[], description="MCQ only: exactly four options")
    correct: int = Field(default=0, ge=0, le=3, description="MCQ only: index of the right option")
    answer: str = Field(description="The model answer: for an MCQ, why the right option is right")
    rubric: str = Field(default="", description="Short answer only: what a full-credit answer must say")
    concept: str = Field(
        default="", description="The concept it tests, from the given list; empty if none fits"
    )
    page: int = Field(description="The page (as numbered in the excerpt) the answer comes from")


class QuizDraft(BaseModel):
    """QuizGenAgent: an end-of-paper quiz."""

    questions: list[QuizQuestionOut] = Field(min_length=3, max_length=8)


class GradeItem(BaseModel):
    n: int = Field(description="The answer's number")
    score: float = Field(ge=0, le=1, description="0 = wrong or empty, 1 = everything the rubric asks for")
    feedback: str = Field(
        description="One to three sentences to the learner: what was right, what was missing"
    )
    misconception: str = Field(default="", description="A wrong belief the answer shows; empty if none")


class QuizGrades(BaseModel):
    """QuizGradeAgent: grades for a batch of short answers."""

    grades: list[GradeItem]


class ScorePoint(BaseModel):
    text: str = Field(description="One short sentence to the learner")
    passage: int = Field(default=0, description="The number of the passage it comes from; 0 if none")
    quote: str = Field(
        default="", description="Words copied exactly from that passage that show it; empty if none"
    )


class QuestionScore(BaseModel):
    n: int = Field(description="The answer's number")
    score: int | None = Field(
        default=None, ge=0, le=4, description="0-4 against the anchors for its kind; null for an own answer"
    )
    right: list[ScorePoint] = Field(default=[], description="Up to 3 points that hold up")
    wrong: list[ScorePoint] = Field(default=[], description="Up to 3 points that are wrong")
    missing: list[ScorePoint] = Field(
        default=[], description="Up to 3 important things the answer leaves out"
    )


class PassScore(BaseModel):
    """Pass score grader (M14): a 0-4 score per answer with what's right, wrong and missing."""

    questions: list[QuestionScore]
    pass_missing: list[ScorePoint] = Field(
        default=[], description="Up to 3 things the learner might be missing across the whole pass"
    )


class MechanismExperiment(BaseModel):
    data: str = Field(description="Toy or synthetic data, or a tiny public set")
    setup: str = Field(description="What to build and what to vary, in 2-3 sentences")
    hours: int = Field(default=2, description="About how many hours, 1 to 8")


class MechanismCandidate(BaseModel):
    name: str = Field(description="The mechanism in a few words, at most 80 characters")
    what: str = Field(description="One sentence: what it is, in the paper's terms")
    why: str = Field(description="Why it's central, naming the learner's answer it builds on")
    from_keys: list[str] = Field(default=[], description="Keys of the learner's answers it builds on")
    experiment: MechanismExperiment
    done_when: str = Field(description="A concrete condition the learner can check")
    passage: int = Field(default=0, description="The number of the passage it comes from")
    quote: str = Field(default="", description="A few words copied exactly from that passage")


class MechanismCandidates(BaseModel):
    """Pass 4's mechanism suggester (M16): 2-3 distinct core mechanisms, each with its smallest experiment."""

    candidates: list[MechanismCandidate]


class ReviewGrade(BaseModel):
    """Review grader: one free-text answer against a card's back."""

    score: float = Field(ge=0, le=1)
    feedback: str = Field(description="One or two sentences: what the answer got and what it missed")


# ---- implementation exercises (M5) ----------------------------------------------------------------
class ImplFile(BaseModel):
    path: str = Field(description="Relative path, e.g. 'roi.py' or 'tests/test_roi.py'")
    content: str = Field(description="The whole file")


class ImplDataset(BaseModel):
    name: str = Field(description="The dataset the paper reports, e.g. 'VOC 2007', 'CIFAR-10', 'MNIST'")
    adapter: Literal["torchvision", "hf_datasets", "url_archive", "user_folder", "synthetic"] = "torchvision"
    reported_in: str = Field(default="", description="Where the paper reports it, e.g. '§4.1, Table 2'")
    suggested_samples: int = Field(default=500, ge=10, le=100000)


class ImplLevelOut(BaseModel):
    """ImplAuthorAgent: one level of an implementation exercise, validated before it's shown."""

    title: str = Field(description="Short: what this level builds, e.g. 'RoI max pooling + smooth L1'")
    spec_md: str = Field(description="Markdown: what to implement and why, naming the paper's sections")
    checklist: list[str] = Field(min_length=2, max_length=7, description="The steps a correct solution takes")
    from_paper: str = Field(default="", description="One short passage from the paper this level implements")
    from_page: int = Field(default=1, ge=1)
    files: list[ImplFile] = Field(min_length=1, max_length=6, description="Skeleton files with TODOs")
    tests: list[ImplFile] = Field(min_length=1, max_length=4, description="pytest files, all under tests/")
    solution: list[ImplFile] = Field(
        min_length=1, max_length=6, description="Complete versions of the skeleton files"
    )
    requirements: list[str] = Field(default_factory=list, description="Pinned packages, e.g. 'numpy==2.5.5'")
    threshold: str = Field(
        default="", description="Level 3: the sanity target, e.g. 'final train loss < 0.8'"
    )
    dataset: ImplDataset | None = None


class ImplHintOut(BaseModel):
    """ImplHintAgent: a hint or an explanation of a failing test. Never the fix itself (below level 3)."""

    text: str = Field(description="Markdown, two to six sentences, addressed to the learner")
    points_at: str = Field(default="", description="Level 2+: the function or 'file.py:line' to look at")
    snippet: str = Field(
        default="", description="Level 3 only: a partial snippet with the key line(s), not the whole solution"
    )


# ---- open problems and the Socratic stage (M6) ----------------------------------------------------
class OpenProblemOut(BaseModel):
    statement: str = Field(description="One sentence: the open problem, as a limitation or an open question")
    why_hard: str = Field(description="One or two sentences: why it is still open")
    sources: list[str] = Field(min_length=1, description="Keys of the papers that state it (P1, P2, …)")
    attacked_by: list[str] = Field(default=[], description="Keys of recent papers that try to solve it")


class OpenProblemsOut(BaseModel):
    """OpenProblemsMiner: the sourced open problems of a path's topic."""

    problems: list[OpenProblemOut] = Field(min_length=2, max_length=8)


class RubricScore(BaseModel):
    score: int = Field(ge=1, le=5)
    why: str = Field(description="One sentence")


class SocraticAssessment(BaseModel):
    """SocraticAssess: the end of the open-problems stage."""

    coverage: RubricScore = Field(description="How many of the sourced problems the learner found")
    depth: RubricScore = Field(description="Causes and mechanisms, not just names")
    evidence: RubricScore = Field(description="Uses the path's papers as evidence")
    calibration: RubricScore = Field(
        description="Knows what they don't know; confidence matches the evidence"
    )
    originality: RubricScore = Field(description="Problems or angles beyond the obvious")
    verdict: str = Field(
        description="Two or three sentences to the learner: where they stand and what to read next"
    )
    misconceptions: list[str] = Field(
        default=[], description="Wrong beliefs the learner held, one sentence each"
    )
    missed: list[int] = Field(
        default=[], description="Numbers of the sourced problems the learner never touched"
    )


def parse_web_scout(text: str) -> WebScoutOut:
    """The web scout answers in plain text (DeepSeek allows no response_format beside its web tools), so the
    JSON object is found and validated here. Code fences and prose around it are ignored."""
    import json
    import re

    t = re.sub(r"```(?:json)?", "", text or "")
    dec = json.JSONDecoder()
    data: Any = None
    for m in re.finditer(r"\{", t):  # the first complete object that parses; prose around it is ignored
        try:
            obj, _ = dec.raw_decode(t, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "papers" in obj:
            data = obj
            break
    if data is None:
        raise ValueError("the web search answer had no JSON object in it")
    papers = data.get("papers") if isinstance(data, dict) else None
    if isinstance(papers, list):  # keep the good rows: one malformed row shouldn't lose the rest
        ok = []
        for row in papers[:15]:
            try:
                ok.append(WebPaper.model_validate(row))
            except Exception:
                continue
        data["papers"] = ok
    return WebScoutOut.model_validate(data)


# ---- the five passes (M7) -------------------------------------------------------------------------
class PassDimensionOut(BaseModel):
    name: str = Field(max_length=60, description="A short name, 1–4 words, e.g. 'Action representation'")
    question: str = Field(max_length=300, description="The question to answer for each paper, one sentence")


class PassDimensionsOut(BaseModel):
    """PathPassDimensions: what to examine in each primary paper's method, for this path's topic."""

    dimensions: list[PassDimensionOut] = Field(min_length=3, max_length=12)
