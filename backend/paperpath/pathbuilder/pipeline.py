"""The full path build (PLAN.md §5, docs/phases/M3.md W3): steps 1–8 and 10 for one path row.

Each step writes a `path_build_steps` row (what the build log shows) and publishes `path.step`. The
model steps (intent, web, concepts, pedagogy) save their result, so re-running a failed build reuses them;
the network steps re-run, which is cheap because every HTTP response is cached.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from paperpath.agents.capabilities.scholar_search import ScholarSearch
from paperpath.agents.deps import Input, PathBuildDeps, TopicCtx
from paperpath.agents.outputs import ConceptBatch, ConceptMerge, PathPlan, TopicSpecOut, WebScoutOut
from paperpath.ingest.arxiv import Arxiv
from paperpath.ingest.embed import Embedder
from paperpath.ingest.records import PaperRecord
from paperpath.pathbuilder.builder import BuildResult, subtopic_vectors
from paperpath.pathbuilder.expand import expand
from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.order import Ordered, order
from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.score import Weights, is_frontier, score_pool
from paperpath.pathbuilder.seeds import add_anchor_records, resolve_seeds, resolve_web_papers
from paperpath.pathbuilder.select import frontier_gated, on_topic, pickable, select
from paperpath.pathbuilder.source import Scholar
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, Depth, TopicSpec

STEPS: list[tuple[str, str]] = [
    ("intent", "Understand the topic"),
    ("web", "Search the web"),
    ("seeds", "Resolve seed papers"),
    ("expand", "Expand citation graph"),
    ("score", "Score candidates"),
    ("select", "Select papers"),
    ("concepts", "Build concept map"),
    ("order", "Order into spine + branches"),
    ("pedagogy", "Pedagogy pass"),
    ("impl", "Tag implementability & datasets"),
    ("done", "Draft ready"),
]
STEP_IDX = {s: i for i, (s, _) in enumerate(STEPS)}
LLM_STEPS = ("intent", "web", "select", "concepts", "pedagogy")  # select: its survey verdicts
CONCEPT_BATCH = 12
MERGE_COS = 0.85
ABSTRACT_CHARS = 900


Recency = Literal["classics", "balanced", "recent"]


class BuildOptions(BaseModel):
    """What the learner asked for (stored as `paths.input_json`)."""

    kind: Literal["topic", "papers", "folder", "expand"] = "topic"
    topic: str = Field(default="", max_length=500)
    # M18: an expansion from one paper (`paths.seed_paper_id`) toward a direction, or one OpenAlex topic
    direction: str = Field(default="", max_length=200)
    direction_topic: str = Field(default="", max_length=20, pattern=r"^(T\d+)?$")
    paper_ids: list[int] = []  # library papers (papers input)
    file_ids: list[int] = []  # PDFs imported for this build (papers drop / folder input)
    folder: str = ""
    depth: Depth = "standard"
    branches: bool = True
    frontier_months: int = Field(default=24, ge=6, le=60)
    # how old the papers should be (select.py): the default leans neither way
    recency: Recency = "balanced"
    from_year: int | None = Field(default=None, ge=1900, le=2100)  # only papers from this year on…
    keep_foundations: bool = True  # …plus one or two earlier foundations the field builds on
    # what kind of path: the topic step decides (auto), or the learner does
    shape: Literal["auto", "story", "map"] = "auto"
    # M8: papers the learner has read (never picked; the path builds onward from them, closest to the
    # question first), papers that must be on the path (a combine's unfinished primary papers), and the
    # question or goal in full (the topic is cut to 500 characters)
    known_ids: list[int] = Field(default=[], max_length=500)
    anchor_ids: list[int] = Field(default=[], max_length=8)
    context: str = Field(default="", max_length=4500)
    parents: list[dict[str, str]] = Field(default=[], max_length=4)  # a combine's parents, frozen {id, title}
    kept_ids: list[int] = Field(default=[], max_length=500)  # read papers you added back: not known again

    def focus(self) -> str:
        """The recency choice in words, for the prompts and the build log ("" for the default)."""
        parts = []
        if self.recency == "recent":
            parts.append("favour recent work; keep only the older papers needed to follow it")
        elif self.recency == "classics":
            parts.append("favour the classic, well-established papers over the newest ones")
        if self.from_year:
            parts.append(
                f"papers from {self.from_year} on"
                + (", plus one or two earlier foundations" if self.keep_foundations else " only")
            )
        return "; ".join(parts)


SHAPE_STORY = "the story of one method: why it came, how it works, its shortcomings, what improved it"
SHAPE_MAP = "a map of a field: from the foundations through each family of approaches to recent work"


class StepError(RuntimeError):
    """A step failed for a reason the learner can act on (shown as the step's detail)."""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "path"


RunAgent = Callable[[str, PathBuildDeps], Awaitable[Any]]


@dataclass
class WebScout:
    """Step 2: the provider's own web search, when it has one and the learner hasn't turned it off.

    `run` is None when the step is skipped; `reason` then says why, for the build log.
    """

    run: Callable[[PathBuildDeps], Awaitable[WebScoutOut]] | None = None
    reason: str = "web search is off"
    provider: str = ""  # "name (model)" of the provider that searches
    for_routed: str = ""  # set when it searches for the path builder's provider, which can't
    chosen: bool = False  # picked under Preferences → Data sources → "Search with"


class PathBuild:
    """Runs the build for an existing `paths` row (status `building`)."""

    def __init__(
        self,
        *,
        db: Any,
        bus: Any,
        run_agent: RunAgent,
        scholar: Scholar,
        embedder: Embedder,
        path_id: str,
        arxiv: Arxiv | None = None,
        weights: Weights | None = None,
        today: date | None = None,
        check_cancelled: Callable[[], None] = lambda: None,
        on_step: Callable[[str], Awaitable[None]] | None = None,
        web: WebScout | None = None,
    ) -> None:
        self.db, self.bus, self.run_agent = db, bus, run_agent
        self.web = web or WebScout()
        self.scholar, self.embedder, self.arxiv = scholar, embedder, arxiv
        self.path_id, self.today = path_id, today
        self.w = weights or Weights()
        if not scholar.has_influence:
            self.w = self.w.without_influence()
        self.check_cancelled = check_cancelled
        self.on_step = on_step
        self.pool = Pool()
        with db.read() as c:
            row = c.execute(
                "SELECT input_json, title, seed_paper_id, parent_path_id FROM paths WHERE id = ?", (path_id,)
            ).fetchone()
            if row is None:
                raise StepError("that path no longer exists")
            self.opts = BuildOptions.model_validate_json(row[0] or "{}")
            self.title, self.seed_id, self.parent_id = row[1] or "", row[2], row[3]
            if self.opts.kind == "expand":  # M18: what it skips is derived at build start, never stored
                from paperpath.pathbuilder.lineage import skip_sets

                self.pool.mode = "expand"
                self.pool.skip = skip_sets(c, self.parent_id, self.seed_id, keep=self.opts.kept_ids)
            self.saved = {
                s: json.loads(r) if r else None
                for s, st, r in c.execute(
                    "SELECT step, status, result_json FROM path_build_steps WHERE path_id = ?", (path_id,)
                )
                if st == "ok" and s in LLM_STEPS
            }
        self.pool.calibrate = scholar.name != "s2"
        self.centre: np.ndarray | None = None  # an expansion's direction (score, cap)
        self.seed_rec = PaperRecord(title="")  # an expansion's seed, as the source knows it (seeds step)
        self.timings: dict[str, float] = {}
        self.known = self._known_rows()

    def _paper_rows(self, ids: list[int]) -> list[dict[str, Any]]:
        cols = ("id", "title", "year", "abstract", "s2_id", "openalex_id", "arxiv_id", "doi")
        with self.db.read() as c:
            got = {
                r[0]: dict(zip(cols, r, strict=True))
                for r in c.execute(
                    f"SELECT {', '.join(cols)} FROM papers WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})",
                    ids,
                )
            }
        return [got[i] for i in dict.fromkeys(ids) if i in got and got[i]["title"]]

    def _known_rows(self) -> list[dict[str, Any]]:
        """The papers the learner has read, minus any that must be on the path (an anchor wins)."""
        from paperpath.ingest.records import title_norm

        anchors = set(self.opts.anchor_ids)
        rows = self._paper_rows([i for i in self.opts.known_ids if i not in anchors])
        for r in rows:
            self.pool.known_ids |= {x for x in (r["s2_id"], r["openalex_id"]) if x}
            self.pool.known_titles.add(title_norm(r["title"]))
        return rows

    def _known_input(self) -> list[dict[str, Any]]:
        """For the prompts: at most 20, as given (closest to the question first). Untrusted, under input.*.
        An expansion names only the read papers its own lineage holds (M18 §18.2.10)."""
        rows = self.known
        if self.opts.kind == "expand":
            from paperpath.ingest.records import title_norm

            here = {c.rec.title_norm for c in self.pool.cands.values()}
            rows = [r for r in rows if title_norm(r["title"]) in here]
        return [{"title": r["title"], "year": r["year"]} for r in rows[:20]]

    # ---- step bookkeeping -----------------------------------------------------------------------
    async def _set(self, step: str, status: str, detail: str = "", result: Any = None) -> None:
        async with self.db.write() as c:
            c.execute(
                "INSERT INTO path_build_steps(path_id, step, idx, status, detail, result_json, started_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(path_id, step) DO UPDATE SET status = excluded.status, "
                "detail = excluded.detail, result_json = COALESCE(excluded.result_json, path_build_steps.result_json), "
                "started_at = CASE WHEN excluded.status = 'running' THEN excluded.started_at "
                "ELSE path_build_steps.started_at END, updated_at = excluded.updated_at",
                (
                    self.path_id,
                    step,
                    STEP_IDX[step],
                    status,
                    detail,
                    json.dumps(result) if result is not None else None,
                    now(),
                    now(),
                ),
            )
        self.bus.publish(
            "path.step", path_id=self.path_id, step=step, idx=STEP_IDX[step], status=status, detail=detail
        )

    async def _step(self, step: str, fn: Callable[[], Awaitable[tuple[str, Any]]]) -> Any:
        self.check_cancelled()
        if self.on_step is not None:
            await self.on_step(step)
        await self._set(step, "running")
        t0 = time.perf_counter()
        try:
            detail, result = await fn()
        except StepError as e:
            await self._set(step, "error", str(e))
            raise
        except Exception as e:
            await self._set(step, "error", _explain(step, e))
            raise
        self.timings[step] = round(time.perf_counter() - t0, 2)
        await self._set(step, "ok", detail, result if step in LLM_STEPS else None)
        return result

    # ---- the build ------------------------------------------------------------------------------
    async def run(self) -> BuildResult:
        async with self.db.write() as c:
            c.execute(
                f"DELETE FROM path_build_steps WHERE path_id = ? AND step NOT IN ({','.join('?' * len(LLM_STEPS))})",
                (self.path_id, *LLM_STEPS),
            )
            c.execute(
                "UPDATE path_build_steps SET status = 'pending' WHERE path_id = ? AND status != 'ok'",
                (self.path_id,),
            )
            c.execute(
                "UPDATE paths SET status = 'building', error = NULL, source = ?, updated_at = ? WHERE id = ?",
                (self.scholar.name, now(), self.path_id),
            )
        self.bus.publish("path.status", path_id=self.path_id, status="building")
        try:
            res = await self._run()
        except BaseException as e:
            msg = str(e) if isinstance(e, StepError) else _explain("", e)
            async with self.db.write() as c:
                c.execute(
                    "UPDATE paths SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                    (msg or "Stopped.", now(), self.path_id),
                )
            self.bus.publish("path.status", path_id=self.path_id, status="failed")
            raise
        self.bus.publish("path.status", path_id=self.path_id, status="draft")
        return res

    async def _run(self) -> BuildResult:
        anchors_in = await self._load_user_papers()
        spec: TopicSpec = await self._step("intent", lambda: self._intent(anchors_in))
        spec = TopicSpec.model_validate(spec)
        async with self.db.write() as c:
            c.execute(
                "UPDATE paths SET title = ?, topic_spec_json = ?, depth = ?, updated_at = ? WHERE id = ?",
                (spec.title, spec.model_dump_json(), spec.depth, now(), self.path_id),
            )
        self.bus.publish("path.status", path_id=self.path_id, status="building", title=spec.title)
        web: dict[str, Any] | None = await self._step("web", lambda: self._web(spec))
        await self._step("seeds", lambda: self._seeds(spec, anchors_in, web))
        await self._step("expand", lambda: self._expand(spec))
        subs: list[np.ndarray] = await self._step("score", lambda: self._score(spec))
        chosen: list[str] = (await self._step("select", lambda: self._select(spec, subs)))["chosen"]
        concepts = await self._step("concepts", lambda: self._concepts(spec, chosen))
        ordered: Ordered = await self._step("order", lambda: self._order(spec, chosen, concepts))
        plan = await self._step("pedagogy", lambda: self._pedagogy(spec, ordered, concepts))
        ordered = self._apply_swaps(spec, ordered, concepts, plan)
        await self._step("impl", lambda: self._impl(ordered, concepts))
        res = BuildResult(
            spec, self.pool, list(ordered.order), ordered, self.timings, source=self.scholar.name
        )
        await self._step("done", lambda: self._save(res, concepts, plan))
        return res

    # ---- 0. the learner's papers ----------------------------------------------------------------
    async def _load_user_papers(self) -> list[dict[str, Any]]:
        o = self.opts
        if o.kind in ("topic", "expand"):
            return []
        with self.db.read() as c:
            ids = list(o.paper_ids)
            if o.file_ids:
                q = ",".join("?" * len(o.file_ids))
                ids += [
                    r[0]
                    for r in c.execute(f"SELECT paper_id FROM paper_files WHERE id IN ({q})", o.file_ids)
                    if r[0] is not None
                ]
            ids = list(dict.fromkeys(ids))
            out = []
            for pid in ids:
                r = c.execute(
                    "SELECT id, title, year, abstract, s2_id, openalex_id, arxiv_id, doi FROM papers WHERE id = ?",
                    (pid,),
                ).fetchone()
                if r and r[1]:
                    out.append(
                        dict(
                            zip(
                                (
                                    "id",
                                    "title",
                                    "year",
                                    "abstract",
                                    "s2_id",
                                    "openalex_id",
                                    "arxiv_id",
                                    "doi",
                                ),
                                r,
                                strict=True,
                            )
                        )
                    )
        if not out:
            raise StepError(
                "None of the chosen papers could be read yet. Wait for them to finish importing, then retry."
            )
        return out

    # ---- 1. intent ------------------------------------------------------------------------------
    async def _intent(self, papers: list[dict[str, Any]]) -> tuple[str, Any]:
        o = self.opts
        if "intent" in self.saved:
            spec = TopicSpec.model_validate(self.saved["intent"])
            searches = list((self.saved["intent"] or {}).get("searches") or [])
            return _intent_detail(spec, saved=True, searches=searches), {
                **spec.model_dump(),
                "searches": searches,
            }
        expand = o.kind == "expand"
        question = o.topic.strip() or "Build a reading path around these papers"
        listed = [
            {"n": i + 1, "title": p["title"], "year": p["year"], "abstract": (p["abstract"] or "")[:400]}
            for i, p in enumerate(papers)
        ]
        # an expansion stays in the seed's citation lineage: the topic step gets no search tool (M18)
        search = None if expand else ScholarSearch(self.scholar, self.arxiv)
        deps = PathBuildDeps(
            input=Input.model_validate(
                {
                    "question": question,
                    "context": o.context,
                    "known": self._known_input(),
                    "papers": listed,
                    "focus": o.focus(),
                    "shape": {"story": SHAPE_STORY, "map": SHAPE_MAP}.get(o.shape, ""),
                }
            ),
            services=search,
        )
        out: TopicSpecOut = await self.run_agent("path_intent", deps)
        shape = out.shape if o.shape == "auto" else o.shape
        focus_method = out.focus_method.strip() if shape == "story" and not expand else ""
        landmarks = [] if papers or expand else [t for t in out.landmark_titles if t.strip()][:8]
        if focus_method and not papers and focus_method.lower() not in {t.lower() for t in landmarks}:
            landmarks = [*landmarks[:7], focus_method]  # the story's method is always an anchor
        spec = TopicSpec(
            slug=slugify(out.title),
            title=(self.title if expand and self.title else out.title.strip()) or question[:80],
            core_query=out.core_query.strip() or question[:120],
            aliases=[a for a in out.aliases if a.strip()][:5],
            subtopics=[s for s in out.subtopics if s.strip()][:6] or [out.core_query or question],
            # the learner's own papers are the anchors; the model's landmarks only fill a topic request
            landmarks=landmarks,
            depth=o.depth,
            shape=shape,
            shape_reason=(out.shape_reason.strip() if o.shape == "auto" else "you chose it")[:160],
            focus_method=focus_method,
        )
        searches = search.searches if search else []
        detail = _intent_detail(spec, searches=searches)
        if expand:
            detail = f"reading the direction “{o.direction}”\n{detail}"
        return detail, {**spec.model_dump(), "searches": searches}

    # ---- 2. web ---------------------------------------------------------------------------------
    async def _web(self, spec: TopicSpec) -> tuple[str, Any]:
        """Papers the web recommends. Only names: the seeds step matches each to a real record."""
        if self.opts.kind == "expand":
            return "Skipped: an expansion stays in the paper's citation lineage.", None
        r = self.saved.get("web")
        if r:
            return "(saved) " + _web_detail(r), r
        if self.web.run is None:
            return f"Skipped: {self.web.reason}. Seeds come from {_src(self.scholar)} and arXiv.", None
        deps = PathBuildDeps(
            input=Input.model_validate(
                {
                    "question": self.opts.topic.strip() or spec.title,
                    "title": spec.title,
                    "core_query": spec.core_query,
                    "subtopics": spec.subtopics,
                    "landmarks": spec.landmarks,
                    "focus": self.opts.focus(),
                }
            )
        )
        try:
            out = await self.web.run(deps)
        except Exception as e:
            if type(e).__name__ == "JobCancelled":
                raise
            # the web is extra: a failed search never fails the build, and isn't saved (Retry tries again)
            return (
                f"Web search with {self.web.provider} failed ({_explain('web', e)[:160]}). "
                f"Continuing with {_src(self.scholar)} and arXiv.",
                None,
            )
        papers = [p.model_dump() for p in out.papers if p.title.strip()][:15]
        r = {
            "papers": papers,
            "note": out.note.strip()[:300],
            "provider": self.web.provider,
            "for": self.web.for_routed,
            "chosen": self.web.chosen,
        }
        return _web_detail(r), r

    # ---- 2. seeds -------------------------------------------------------------------------------
    async def _seeds(
        self, spec: TopicSpec, papers: list[dict[str, Any]], web: dict[str, Any] | None = None
    ) -> tuple[str, None]:
        if self.opts.kind == "expand":
            return await self._expand_seed(), None
        lines = []
        if papers:
            recs, missing = [], []
            for p in papers:
                rec = await self._find(p)
                (recs.append(rec) if rec else missing.append(p["title"]))
            add_anchor_records(self.pool, recs)
            lines.append(f"{len(recs)} of {len(papers)} chosen papers found in {_src(self.scholar)}")
            if missing:
                lines.append("not found (kept out of the graph): " + "; ".join(t[:60] for t in missing[:4]))
            if not recs:
                raise StepError(
                    f"None of the chosen papers were found in {_src(self.scholar)}, so there is no citation graph "
                    "to build from. Check that their titles were identified correctly."
                )
        if self.opts.anchor_ids and self.opts.kind == "topic":  # a combine keeps these papers
            recs = [r for p in self._paper_rows(self.opts.anchor_ids) if (r := await self._find(p))]
            add_anchor_records(self.pool, recs)
            lines.append(
                f"{len(recs)} of {len(self.opts.anchor_ids)} papers to keep found in {_src(self.scholar)}"
            )
        if self.known:
            from paperpath.pathbuilder.expand import KNOWN_EXPAND

            n = 0
            for p in self.known[:KNOWN_EXPAND]:
                if (rec := await self._find(p)) is not None and self.pool.add(rec, "known") is not None:
                    n += 1
            lines.append(
                f"{len(self.known)} papers you've read (not repeated); the path goes onward from {n}"
            )
        await resolve_seeds(spec, self.scholar, self.arxiv, self.pool)
        found = [self.pool.cands[a].rec.title for a in self.pool.anchors]
        not_found = [x for x in self.pool.log if x.startswith("landmark not found")]
        if spec.landmarks:
            lines.append(f"{len(spec.landmarks) - len(not_found)} of {len(spec.landmarks)} landmarks matched")
            lines += [f"✓ {t[:70]}" for t in found[:6]]
            lines += [f"✗ {x.split(': ', 1)[1][:70]}" for x in not_found[:4]]
        web_papers = (web or {}).get("papers") or []
        if web_papers:
            found_w, missing_w = await resolve_web_papers(web_papers, self.scholar, self.pool)
            lines.append(
                f"{len(found_w)} of {len(web_papers)} papers from the web matched in {_src(self.scholar)}"
            )
            lines += [f"✓ {t[:70]}" for t in found_w[:4]]
            lines += [f"✗ {t[:70]} (no matching record; left out)" for t in missing_w[:3]]
        if not self.pool.seeds:
            raise StepError(
                f'{_src(self.scholar)} found no papers for "{spec.core_query}". Try naming the topic differently.'
            )
        lines.append(f"{len(self.pool.seeds)} seeds")
        return "\n".join(lines), None

    async def _expand_seed(self) -> str:
        """An expansion's seeds step: just the seed paper (origin `seed_paper`), resolved in the source. No
        search, arXiv, web or read papers: only the lineage walk fills the pool (M18 §18.2.6)."""
        from paperpath.services.speed import short_name

        rows = self._paper_rows([self.seed_id]) if self.seed_id else []
        if not rows:
            raise StepError("The paper this path expands from was removed.")
        p = rows[0]
        rec = await self._find(p)
        cand = self.pool.add(rec, "seed_paper") if rec is not None else None
        if cand is None:
            raise StepError(
                f"{_src(self.scholar)} doesn't know “{p['title']}”, the paper this path expands from, so its "
                "citation lineage can't be followed."
            )
        self.pool.seed_key = cand.key
        self.seed_rec = cand.rec
        skip = self.pool.skip
        short = short_name(p["title"], p["abstract"])
        line = f"starting from {short}; papers you've read and papers already on {skip.parent_title or 'the path it expands'} are skipped"
        if skip.parent_gone:
            line = (
                f"starting from {short}; the path it expands was deleted, so only it and the papers you've "
                "read are skipped"
            )
        return line

    async def _find(self, p: dict[str, Any]) -> PaperRecord | None:
        key = p["s2_id"] if self.scholar.name == "s2" else p["openalex_id"]
        if key:
            got = await self.scholar.fetch([key])
            if got:
                return got[0]
        if p["arxiv_id"]:
            got = await self.scholar.by_arxiv([p["arxiv_id"]])
            if got:
                return got[0]
        return await self.scholar.match(p["title"])

    # ---- 3. expand ------------------------------------------------------------------------------
    async def _expand(self, spec: TopicSpec) -> tuple[str, None]:
        if self.opts.kind == "expand":
            return await self._expand_lineage(spec), None
        n0 = len(self.pool.log)
        await expand(
            spec, self.scholar, self.pool, frontier_months=self.opts.frontier_months, today=self.today
        )
        new = [x for x in self.pool.log[n0:] if not x.startswith("landmark")]
        return "\n".join(new[-4:]) or f"pool: {len(self.pool.cands)} candidates", None

    async def _expand_lineage(self, spec: TopicSpec) -> str:
        from paperpath.pathbuilder.lineage import direction_centre, expand_lineage
        from paperpath.services.speed import short_name

        o = self.opts
        self.centre = await direction_centre(self.scholar, o.direction, spec.core_query)
        hits = await expand_lineage(
            self.scholar, self.pool, self.seed_rec, o.direction, o.direction_topic or None, centre=self.centre
        )
        short = short_name(self.seed_rec.title, self.seed_rec.abstract)
        lines = [
            f"collecting papers citing {short}, then papers citing those (2 steps)",
            f"hop 1: {len(hits.hop1)} · hop 2: {len(hits.hop2)} (through {hits.bridges} papers) · "
            f"new: {hits.new} · skipped: {hits.read} read, {hits.on_parent} on the parent path",
        ]
        if not hits.complete:
            lines.append("stopped at the walk's budget: the lineage has more matches than these")
        lines.append(
            f"pool: {len(self.pool.cands)} papers, {self.pool.graph.number_of_edges()} citation edges"
        )
        return "\n".join(lines)

    # ---- 4. score -------------------------------------------------------------------------------
    async def _score(self, spec: TopicSpec) -> tuple[str, list[np.ndarray]]:
        subs = await subtopic_vectors(spec, self.scholar)
        score_pool(self.pool, self.w, self.today, centre=self.centre)
        vec = "SPECTER2" if self.scholar.name == "s2" else "local vectors"
        extra = (
            ""
            if self.scholar.has_influence
            else "\nno influential-citation counts on OpenAlex: that weight is spread over the rest"
        )
        detail = (
            f"relevance ({vec}) · citations (age-normalised) · {'influence · ' if self.scholar.has_influence else ''}"
            f"PageRank · coverage of {len(subs)} subtopics · {len(self.pool.cands)} candidates{extra}"
        )
        return detail, subs

    # ---- 5. select ------------------------------------------------------------------------------
    async def _select(self, spec: TopicSpec, subs: list[np.ndarray]) -> tuple[str, dict[str, Any]]:
        verdicts, check_line = await self._judge_surveys(spec)  # before selection: it decides who competes
        o = self.opts
        self._shape_pool(spec, subs)
        chosen = select(
            self.pool, spec, subs, self.w, self.today,
            recency=o.recency, from_year=o.from_year, keep_foundations=o.keep_foundations,
            around=self.pool.focus if spec.shape == "story" else None,
        )  # fmt: skip
        if len(chosen) < 2:
            if o.kind == "expand":
                raise StepError(
                    f"Fewer than two new papers in this paper's citation lineage match “{o.direction}”."
                )
            raise StepError("Too few related papers were found to make a path. Try a broader topic.")
        years = sorted(
            self.pool.cands[k].rec.year or 0 for k in self.pool.cands if self.pool.cands[k].rec.year
        )
        q1 = years[len(years) // 4] if years else 0
        found = any((self.pool.cands[k].rec.year or 9999) <= q1 for k in chosen)
        front = sum(is_frontier(self.pool.cands[k], self.today) for k in chosen)
        detail = (
            f"{_DEPTH_LABEL[spec.depth]} depth → {len(chosen)} papers · foundational {'✓' if found else '✗'} · "
            f"frontier (≤18 mo) {'✓' if front else '✗ none found'}"
        )
        if o.focus():
            years = [y for k in chosen if (y := self.pool.cands[k].rec.year)]
            span = f"{min(years)}–{max(years)}" if years else "no years"
            early = (
                sum(1 for y in years if y < o.from_year) if o.from_year else 0
            )  # how many earlier foundations were kept
            detail += f"\nfocus: {o.focus()} → papers span {span}" + (
                f", {early} from before {o.from_year}" if o.from_year else ""
            )
        kept, line = self._companions(spec, chosen, verdicts)
        lines = [x for x in (check_line, line) if x]
        return detail + "".join(f"\n{x}" for x in lines), {"chosen": chosen + kept, "surveys": verdicts}

    def _shape_pool(self, spec: TopicSpec, subs: list[np.ndarray]) -> None:
        """What select and order need for the shape: the story's method in the pool, and each paper's
        closest subtopic (a map's stages follow the families of approaches)."""
        from paperpath.ingest.records import title_norm
        from paperpath.pathbuilder.select import subtopic_sims

        if spec.focus_method:
            want = title_norm(spec.focus_method)
            hits = [k for k, c in self.pool.cands.items() if c.rec.title_norm.startswith(want)]
            self.pool.focus = next((k for k in hits if k in self.pool.anchors), hits[0] if hits else None)
        if subs:
            self.pool.family = {k: int(np.argmax(v)) for k, v in subtopic_sims(self.pool, subs).items()}

    def _relevant(self, pick: Any, n: int) -> list[Any]:
        found = [c for c in self.pool.cands.values() if pick(c.rec) and on_topic(self.pool, c)]
        return sorted(found, key=lambda c: c.score, reverse=True)[:n]

    async def _judge_surveys(self, spec: TopicSpec) -> tuple[dict[str, dict[str, Any]], str]:
        """The survey check reads the clear surveys (for in-depth ones) and the flagged papers (are they
        surveys at all?). Its verdicts go on the pool before selection. Never fails the build: without the
        check, clear surveys stay out and flagged papers are treated as primary papers."""
        from paperpath.pathbuilder.surveys import CANDIDATES, UNCLEAR, flagged, is_survey, why_survey

        clear = self._relevant(is_survey, CANDIDATES)
        unclear = self._relevant(flagged, UNCLEAR)
        if not clear and not unclear:
            return {}, ""
        top = clear + unclear
        saved = (self.saved.get("select") or {}).get("surveys") or {}
        if all(c.key in saved for c in top):  # a retry: reuse the earlier check
            verdicts: dict[str, dict[str, Any]] = {c.key: _verdict(saved[c.key]) for c in top}
        else:
            reasons = {c.key: why_survey(c.rec) for c in clear} | {
                c.key: flagged(c.rec) or "" for c in unclear
            }
            checked = await self._check_surveys(spec, top, reasons)
            if checked is None:
                for c in unclear:
                    self.pool.survey_verdict[c.key] = False
                return {}, (
                    f"survey check failed: {len(clear)} clear surveys left out; "
                    f"{len(unclear)} papers with survey-like wording kept as primary papers"
                )
            verdicts = checked
        for c in clear:
            self.pool.survey_verdict[c.key] = True  # the rules decide these; the check only grades depth
        primary = []
        for c in unclear:
            self.pool.survey_verdict[c.key] = verdicts[c.key]["kind"] != "primary"
            if not self.pool.survey_verdict[c.key]:
                primary.append(c.rec.title)
        line = f"survey check: read {len(top)} ({len(clear)} clear surveys, {len(unclear)} with survey-like wording)"
        if unclear:
            line += f" · {len(primary)} of the {len(unclear)} are primary papers and can be picked"
        return verdicts, line

    def _companions(
        self, spec: TopicSpec, chosen: list[str], verdicts: dict[str, dict[str, Any]]
    ) -> tuple[list[str], str]:
        """Surveys stay out unless one teaches the field in depth: then it joins as an optional overview."""
        from paperpath.pathbuilder.surveys import CAP, signals

        found = [k for k, v in verdicts.items() if v["kind"] != "primary" and k not in chosen]
        if not found:
            return [], ""
        kept: list[str] = []
        notes: list[str] = []
        for k in sorted(found, key=lambda k: self.pool.cands[k].score, reverse=True):
            c, v = self.pool.cands[k], verdicts[k]
            if v["kind"] == "in_depth" and len(kept) < CAP[spec.depth]:
                kept.append(k)
                self.pool.companions.add(k)
                why = "; ".join([*signals(c), v.get("reason", "").strip()][:3]).strip("; ")
                c.reason = f"companion overview (an in-depth survey): {v.get('reason', '').strip()}"
                notes.append(f"kept “{c.rec.title}” as an optional overview ({why})")
        left = len(found) - len(kept)
        parts = [f"surveys: {len(found)} found", *notes]
        if left:
            parts.append(f"left out {left} (they list papers more than they teach)")
        return kept, " · ".join(parts)

    async def _check_surveys(
        self, spec: TopicSpec, top: list[Any], reasons: dict[str, str]
    ) -> dict[str, dict[str, Any]] | None:
        from paperpath.agents.deps import data_text
        from paperpath.agents.outputs import SurveyChecks
        from paperpath.pathbuilder.surveys import signals

        listed = [
            {
                "n": i + 1,
                "title": data_text(c.rec.title),
                "year": c.rec.year,
                "citations": c.rec.citation_count or 0,
                "flagged": reasons[c.key],
                "signals": "; ".join(signals(c)) or "none",
                "abstract": data_text(c.rec.abstract, 900),
            }
            for i, c in enumerate(top)
        ]
        try:
            out: SurveyChecks = await self.run_agent(
                "path_survey_check",
                PathBuildDeps(
                    topic=TopicCtx(core_query=spec.core_query, subtopics=spec.subtopics),
                    input=Input.model_validate({"surveys": listed}),
                ),
            )
        except Exception:  # the check is a nicety: without it, no survey joins
            return None
        by_n = {ch.paper: ch for ch in out.checks}
        # a paper the model skipped: a clear survey stays a list of papers; a flagged one stays primary
        return {
            c.key: {"kind": by_n[i].kind, "reason": by_n[i].reason}
            if i in by_n
            else {"kind": "list" if reasons[c.key] in _CLEAR_REASONS else "primary", "reason": "not checked"}
            for i, c in enumerate(top, 1)
        }

    # ---- 6. concepts (+10: implementability, dataset) -------------------------------------------
    async def _concepts(self, spec: TopicSpec, chosen: list[str]) -> tuple[str, dict[str, Any]]:
        saved = self.saved.get("concepts")
        if saved and set(chosen) <= set(saved["papers"]):
            return _concept_detail(saved, len(chosen), saved=True), saved
        todo = [k for k in chosen if not (saved and k in saved["papers"])]
        papers: dict[str, dict[str, Any]] = dict(saved["papers"]) if saved else {}
        defs: dict[str, str] = dict(saved["defs"]) if saved else {}
        topic = TopicCtx(core_query=spec.core_query, subtopics=spec.subtopics)
        calls = 0
        for i in range(0, len(todo), CONCEPT_BATCH):
            batch = todo[i : i + CONCEPT_BATCH]
            listed = [
                {
                    "n": j + 1,
                    "title": self.pool.cands[k].rec.title,
                    "year": self.pool.cands[k].rec.year,
                    "abstract": (self.pool.cands[k].rec.abstract or "(no abstract)")[:ABSTRACT_CHARS],
                }
                for j, k in enumerate(batch)
            ]
            out: ConceptBatch = await self.run_agent(
                "path_concepts", PathBuildDeps(topic=topic, input=Input.model_validate({"papers": listed}))
            )
            calls += 1
            for pc in out.papers:
                if 1 <= pc.paper <= len(batch):
                    papers[batch[pc.paper - 1]] = pc.model_dump(exclude={"paper"})
            for d in out.concepts:
                if d.name.strip():
                    defs.setdefault(d.name.strip(), d.description.strip())
        raw = _all_names(papers)
        alias = await self._merge_names(raw)
        result = {
            "papers": papers,
            "defs": defs,
            "alias": alias,
            "raw": len(raw),
            "calls": calls,
            "batch": min(len(todo), CONCEPT_BATCH),
        }
        return _concept_detail(result, len(chosen)), result

    async def _merge_names(self, names: list[str]) -> dict[str, str]:
        """name → canonical. Near-identical names by case first, then embedding groups the model confirms."""
        alias: dict[str, str] = {}
        by_lower: dict[str, str] = {}
        for n in names:
            alias[n] = by_lower.setdefault(n.lower(), n)
        uniq = list(dict.fromkeys(alias.values()))
        if len(uniq) < 2:
            return alias
        vecs = [np.asarray(v, dtype=float) for v in await asyncio.to_thread(self.embedder.embed, uniq)]
        parent = list(range(len(uniq)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                if cos(vecs[i], vecs[j]) > MERGE_COS:
                    parent[find(i)] = find(j)
        groups: dict[int, list[str]] = {}
        for i, n in enumerate(uniq):
            groups.setdefault(find(i), []).append(n)
        cands = [g for g in groups.values() if len(g) > 1]
        if not cands:
            return alias
        out: ConceptMerge = await self.run_agent(
            "path_concept_merge",
            PathBuildDeps(
                input=Input.model_validate(
                    {"groups": [{"n": i + 1, "names": "; ".join(g)} for i, g in enumerate(cands)]}
                )
            ),
        )
        allowed = {n for g in cands for n in g}
        for g in out.groups:
            members = [m for m in g.members if m in allowed]
            canon = g.canonical.strip() if g.canonical.strip() else (members[0] if members else "")
            if len(members) < 2 or not canon:
                continue
            for m in members:
                for k, v in alias.items():
                    if v == m:
                        alias[k] = canon
        return alias

    # ---- 7. order -------------------------------------------------------------------------------
    def concept_edges(self, keys: list[str], concepts: dict[str, Any]) -> list[tuple[str, str]]:
        return concept_prereq_edges(self.pool, keys, concepts)

    def _ordered(self, spec: TopicSpec, chosen: list[str], concepts: dict[str, Any]) -> Ordered:
        o = order(self.pool, spec, chosen, self.concept_edges(chosen, concepts))
        if not self.opts.branches and o.branches:
            o = order(self.pool, spec, list(o.spine), self.concept_edges(list(o.spine), concepts))
        return o

    async def _order(
        self, spec: TopicSpec, chosen: list[str], concepts: dict[str, Any]
    ) -> tuple[str, Ordered]:
        o = self._ordered(spec, chosen, concepts)
        s = set(chosen)
        cites = sum(1 for a, b in self.pool.graph.edges if a in s and b in s)
        cedges = len(self.concept_edges(chosen, concepts))
        detail = (
            f"Prerequisite DAG: {cites} cite edges + {cedges} concept edges · spine of {len(o.spine)} · "
            f"{len(o.branches)} branches · {len(o.stages)} stages"
        )
        if not self.opts.branches:
            detail += " (side branches off)"
        return detail, o

    # ---- 8. pedagogy ----------------------------------------------------------------------------
    def _rejected(self, chosen: list[str], n: int = 8) -> list[str]:
        s = set(chosen)
        rest = [
            c
            for k, c in self.pool.cands.items()
            if k not in s
            and pickable(self.pool, c, self.opts.from_year)
            and not (frontier_gated(self.pool) and is_frontier(c, self.today))
        ]
        return [c.key for c in sorted(rest, key=lambda c: c.score, reverse=True)[:n]]

    async def _pedagogy(
        self, spec: TopicSpec, o: Ordered, concepts: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        saved = self.saved.get("pedagogy")
        if saved and set(o.order) <= set(saved["notes"]) | {s["add"] for s in saved["swaps"]}:
            return _pedagogy_detail(saved, saved=True), saved
        keys = list(o.order)
        stage = _stage_of(o)
        alias, cp = concepts["alias"], concepts["papers"]

        def names(k: str, role: str) -> str:
            return "; ".join(dict.fromkeys(alias.get(c, c) for c in cp.get(k, {}).get(role, []))) or "—"

        listed = [
            {
                "n": i + 1,
                "stage": stage[k] + 1,
                "place": "spine"
                if k in o.spine
                else "companion overview (optional)"
                if k in self.pool.companions
                else "branch",
                "title": self.pool.cands[k].rec.title,
                "year": self.pool.cands[k].rec.year,
                "introduces": names(k, "introduces"),
                "uses": names(k, "uses"),
                "abstract": (self.pool.cands[k].rec.abstract or "")[:500],
            }
            for i, k in enumerate(keys)
        ]
        rej = self._rejected(keys)
        cands = [
            {"n": i + 1, "title": self.pool.cands[k].rec.title, "year": self.pool.cands[k].rec.year}
            for i, k in enumerate(rej)
        ]
        out: PathPlan = await self.run_agent(
            "path_pedagogy",
            PathBuildDeps(
                topic=TopicCtx(core_query=spec.core_query, subtopics=spec.subtopics),
                input=Input.model_validate(
                    {
                        "papers": listed,
                        "candidates": cands,
                        "known": self._known_input(),
                        "shape": {"story": SHAPE_STORY, "map": SHAPE_MAP}.get(spec.shape, ""),
                        "method": spec.focus_method,
                        "stages": [
                            {"n": i + 1, "hint": h}
                            for i, h in enumerate(o.stage_hints)
                            if h  # only stages the shape gave a purpose
                        ],
                    }
                ),
            ),
        )
        notes = {}
        for nd in out.nodes:
            if 1 <= nd.paper <= len(keys):
                notes[keys[nd.paper - 1]] = {
                    "why": nd.why.strip(),
                    "focus": nd.focus.strip(),
                    "skip": nd.skip.strip(),
                }
        bridges = {
            keys[b.to_paper - 1]: b.text.strip()
            for b in out.bridges
            if 1 <= b.to_paper <= len(keys) and 1 <= b.from_paper <= len(keys)
        }
        stages = {
            st.stage: {"title": st.title.strip(), "summary": st.summary.strip()}
            for st in out.stages
            if 1 <= st.stage <= len(o.stages)
        }
        swaps = []
        for sw in out.swaps[:2]:
            if not (1 <= sw.remove <= len(keys) and 1 <= sw.add <= len(rej)):
                continue
            rm, add = keys[sw.remove - 1], rej[sw.add - 1]
            if rm in self.pool.anchors:
                continue  # the learner's anchors and the landmarks stay
            swaps.append({"remove": rm, "add": add, "reason": sw.reason.strip()})
        result = {
            "title": out.title.strip(),
            "stages": [
                {
                    **stages.get(i + 1, {"title": f"Stage {i + 1}", "summary": ""}),
                    # a map's stage covers one family of approaches: the path page offers a path into it
                    "approach": o.stage_approach[i] if i < len(o.stage_approach) else "",
                }
                for i in range(len(o.stages))
            ],
            "notes": notes,
            "bridges": bridges,
            "swaps": swaps,
            "proposed_swaps": len(out.swaps),
        }
        return _pedagogy_detail(result), result

    def _apply_swaps(
        self, spec: TopicSpec, o: Ordered, concepts: dict[str, Any], plan: dict[str, Any]
    ) -> Ordered:
        """Accept a swap only if the path stays valid and its stages stay the ones the pedagogy pass named:
        same anchors on the spine, and every stage keeps its spine papers (the added paper in place of the
        removed one). Before, the same number of stages was enough, and in a map a swap could move papers
        out of the foundations and shift every stage under titles written for the old ones (seen live:
        "Legged locomotion" over SAC and Meta-World)."""
        accepted = []
        for sw in plan["swaps"]:
            if sw["remove"] not in o.order or sw["add"] not in self.pool.cands or sw["add"] in o.order:
                continue
            chosen = [sw["add"] if k == sw["remove"] else k for k in o.order]
            o2 = self._ordered(spec, chosen, concepts)
            same_stages = o2.stages == [
                [sw["add"] if k == sw["remove"] else k for k in st] for st in o.stages
            ]
            if all(a in o2.spine for a in self.pool.anchors if a in o.spine) and same_stages:
                o = o2
                self.pool.cands[sw["add"]].reason = f"swapped in by the pedagogy pass: {sw['reason']}"
                plan["notes"].setdefault(sw["add"], {"why": sw["reason"], "focus": "", "skip": ""})
                accepted.append(sw)
        plan["accepted_swaps"] = accepted
        return o

    # ---- 10. implementability -------------------------------------------------------------------
    async def _impl(self, o: Ordered, concepts: dict[str, Any]) -> tuple[str, None]:
        cp = concepts["papers"]
        kinds = Counter(cp[k]["implementability"] for k in o.order if k in cp)
        sets = Counter(cp[k]["dataset"] for k in o.order if k in cp and cp[k].get("dataset"))
        ds = ", ".join(f"{d} ({n})" for d, n in sets.most_common(4)) or "none stated"
        untagged = sum(1 for k in o.order if k not in cp)
        tail = f" · {untagged} not tagged" if untagged else ""
        return (
            f"{kinds['full']} full · {kinds['partial']} partial · {kinds['theory']} theory-only{tail} · datasets: {ds}",
            None,
        )

    # ---- 11. save -------------------------------------------------------------------------------
    async def _save(
        self, res: BuildResult, concepts: dict[str, Any], plan: dict[str, Any]
    ) -> tuple[str, None]:
        from paperpath.pathbuilder.store import save_draft

        async with self.db.write() as c:
            save_draft(c, self.path_id, res, concepts, plan, self.opts, self.today, self.w)
        return "Review the draft and finalise it. Nothing is downloaded until you do.", None


def concept_prereq_edges(pool: Pool, keys: list[str], concepts: dict[str, Any]) -> list[tuple[str, str]]:
    """(prereq paper, dependent paper): the dependent uses or improves a concept the prereq introduces
    (the earliest paper on the path that introduces it), and is not older than it."""
    alias, papers = concepts.get("alias", {}), concepts["papers"]
    yr = {k: pool.cands[k].rec.year or 0 for k in keys}
    pos = {k: i for i, k in enumerate(keys)}
    intro: dict[str, str] = {}
    for k in sorted((k for k in keys if k in papers), key=lambda k: (yr[k], pos[k])):
        for c in papers[k].get("introduces", []):
            intro.setdefault(alias.get(c, c), k)
    edges = set()
    for k in keys:
        for c in [*papers.get(k, {}).get("uses", []), *papers.get(k, {}).get("improves", [])]:
            a = intro.get(alias.get(c, c))
            if a and a != k and yr[a] <= yr[k]:
                edges.add((a, k))
    return sorted(edges)


# ---- details -------------------------------------------------------------------------------------
_DEPTH_LABEL = {"overview": "Quick", "standard": "Standard", "deep": "Deep"}


def _src(s: Scholar) -> str:
    return "Semantic Scholar" if s.name == "s2" else "OpenAlex"


def _web_detail(r: dict[str, Any]) -> str:
    papers = r.get("papers") or []
    who = r.get("provider") or "The model"
    if r.get("for"):
        who += f" searched the web for {r['for']}, which can't"
    elif r.get("chosen"):
        who += " searched the web (your choice under Search with)"
    else:
        who += " searched the web"
    head = f"{who}: {len(papers)} paper{'' if len(papers) == 1 else 's'} recommended"
    lines = [head + (f". {r['note']}" if r.get("note") else "")]
    lines += [f"· {p['title'][:70]}" + (f" ({p['year']})" if p.get("year") else "") for p in papers[:5]]
    if len(papers) > 5:
        lines.append(f"· and {len(papers) - 5} more")
    return "\n".join(lines)


def _intent_detail(spec: TopicSpec, *, saved: bool = False, searches: list[str] | None = None) -> str:
    bits = [f"core: '{spec.core_query}'"]
    if spec.aliases:
        bits.append("aliases: " + ", ".join(spec.aliases[:4]))
    bits.append("subtopics: " + ", ".join(spec.subtopics[:5]))
    if spec.landmarks:
        bits.append(f"landmarks: {len(spec.landmarks)}")
    head = ("(saved) " if saved else "") + "TopicSpec{" + " · ".join(bits) + "}"
    if spec.shape == "story":
        head += f"\nshape: story of “{spec.focus_method or spec.title}”"
    elif spec.shape == "map":
        head += f"\nshape: map of the field, {len(spec.subtopics)} families of approaches"
    if spec.shape and spec.shape_reason:
        head += f" ({spec.shape_reason})"
    if searches:
        head += f"\nsearched {len(searches)}×: " + " · ".join(searches[:6])
    return head


def _all_names(papers: dict[str, dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for p in papers.values():
        for role in ("introduces", "uses", "improves"):
            out += [n.strip() for n in p.get(role, []) if n.strip()]
    return list(dict.fromkeys(out))


def _concept_detail(r: dict[str, Any], n: int, *, saved: bool = False) -> str:
    merged = len(set(r["alias"].values()))
    head = (
        "(saved) "
        if saved
        else f"ConceptAgent ({r['calls']} call{'s' if r['calls'] != 1 else ''}, batches of ≤{CONCEPT_BATCH}) · "
    )
    return f"{head}{n} papers → {r['raw']} raw concepts → {merged} after merging (cos>{MERGE_COS} + LLM pass)"


def _pedagogy_detail(r: dict[str, Any], *, saved: bool = False) -> str:
    acc = r.get("accepted_swaps")
    n = len(r["swaps"]) if acc is None else len(acc)
    swaps = f"suggested {r.get('proposed_swaps', 0)} swap(s), {n} kept"
    return ("(saved) " if saved else "") + (
        f"PedagogyAgent named {len(r['stages'])} stages, wrote why/focus/skip notes for {len(r['notes'])} papers, "
        f"{len(r['bridges'])} bridges · {swaps}"
    )


def _stage_of(o: Ordered) -> dict[str, int]:
    st = {k: i for i, s in enumerate(o.stages) for k in s}
    return {k: st.get(k, st.get(o.branches.get(k, ""), 0)) for k in o.order}


def _explain(step: str, e: BaseException) -> str:
    """One sentence for the build log. Provider and HTTP errors already read as sentences."""
    from paperpath.ingest.http import HttpError, when_to_retry

    if isinstance(e, HttpError):
        if e.status == 429 and (e.retry_after_s or 0) >= 15 * 60:
            return (
                f"{e.host} won't take more requests from this network for now (its daily limit is used up). "
                f"Results so far are cached; retry {when_to_retry(e)}."
            )
        return f"{e.host} answered {e.status}. Results so far are cached; retry {when_to_retry(e)}."
    name = type(e).__name__
    if name in ("JobCancelled", "CancelledError"):
        return "Stopped. Retry picks up from the last finished step."
    if name == "UnexpectedModelBehavior":
        return f"The model's answer didn't fit the expected shape after retries ({str(e)[:160]}). Retry, or route the path builder to a stronger model."
    if name in ("ProviderError", "ModelHTTPError", "UsageLimitExceeded"):
        return str(e)[:300]
    return f"{name}: {str(e)[:240]}"


__all__ = ["DEPTH_BUDGET", "STEPS", "BuildOptions", "PathBuild", "StepError"]


_CLEAR_REASONS = ("the source lists it as a review", "the title says it's a survey")


def _verdict(v: dict[str, Any]) -> dict[str, Any]:
    """A saved verdict; builds from before 2026-12-13 saved {"in_depth": bool} for surveys only."""
    if "kind" in v:
        return v
    return {"kind": "in_depth" if v.get("in_depth") else "list", "reason": v.get("reason", "")}
