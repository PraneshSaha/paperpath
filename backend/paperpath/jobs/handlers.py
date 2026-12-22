"""Built-in job handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from paperpath.jobs.registry import job
from paperpath.jobs.worker import JobContext

SPIKE_TOPICS = Path(__file__).resolve().parent.parent / "spikes" / "topics"


@job("path_build_spike")
async def path_build_spike(ctx: JobContext) -> dict[str, Any]:
    """Spike B from the API: build a golden-topic path (HTTP is cached, so a resumed build is cheap)."""
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import S2_HOST, CacheStore, HttpError, ScholarlyHttp, credentials_from_prefs
    from paperpath.pathbuilder.builder import build, persist
    from paperpath.pathbuilder.checks import run_checks
    from paperpath.pathbuilder.report import render_report
    from paperpath.pathbuilder.score import Weights
    from paperpath.pathbuilder.source import scholar_for
    from paperpath.pathbuilder.topicspec import load_topicspec
    from paperpath.services import prefs

    topic = str(ctx.payload.get("topic", ""))
    spec_path = SPIKE_TOPICS / f"{topic}.yaml"
    if not topic.isidentifier() or not spec_path.exists():
        raise ValueError(f"unknown spike topic {topic!r}")
    spec = load_topicspec(spec_path)
    settings = ctx.runtime.settings

    async def run() -> dict[str, Any]:
        def progress(msg: str) -> None:
            ctx.bus.publish("job.log", job_id=ctx.job_id, level="info", message=msg)

        http = ScholarlyHttp(
            credentials_from_prefs(ctx.db),
            CacheStore(settings.db_path, settings.home / "cache" / "http"),
            on_retry=progress,
        )
        steps = iter((0.15, 0.6, 0.85, 0.95))

        try:
            with ctx.db.read() as c:
                w = Weights.from_pref(prefs.get_pref(c, "ranking_weights"))
            await ctx.progress(next(steps), "building")
            try:
                res = await build(
                    spec, scholar_for(http, settings.home), Arxiv(http), weights=w, progress=progress
                )
            except HttpError as e:
                if e.status == 429 and e.host == S2_HOST:
                    raise RuntimeError(
                        "Semantic Scholar kept rate-limiting this build"
                        + (
                            ""
                            if http.credentials().s2_api_key
                            else " (no API key, so it shares the public pool)"
                        )
                        + ". Try again in a few minutes; results fetched so far are cached, so a retry picks up "
                        "faster. An API key (Preferences → Data sources) avoids this."
                    ) from e
                raise
            await ctx.progress(next(steps), "saving")
            async with ctx.db.write() as c:
                path_id = persist(c, res)
            out = settings.home / "reports"
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{path_id}.html").write_text(render_report(res))
            checks = [{"name": n, "ok": ok, "detail": d} for n, ok, d in run_checks(res)]
            return {"path_id": path_id, "checks": checks, "timings": res.timings, "http": http.stats}
        finally:
            await http.aclose()

    out = await ctx.step("build", run)
    await ctx.log(f"path {out['path_id']} ready (draft)")
    return dict(out)


def path_sources(rt: Any, http: Any) -> tuple[Any, Any, Any]:
    """(scholar, embedder, arxiv) for a build: the test override, the dev synthetic world, or the real ones."""
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.embed import FakeEmbedder, FastEmbedder
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder import devworld
    from paperpath.pathbuilder.source import OpenAlexScholar, scholar_for

    if (override := rt.parts.get("scholar_override")) is not None:
        scholar, emb, arxiv = override()
        return scholar, emb, arxiv
    if devworld.enabled():
        fake = FakeEmbedder()
        return OpenAlexScholar(OpenAlex(devworld.SyntheticOpenAlex()), fake), fake, devworld.NoArxiv()  # type: ignore[arg-type]
    emb = FastEmbedder(rt.settings.home / "cache" / "models")
    return scholar_for(http, rt.settings.home, emb), emb, Arxiv(http)


def answer_sources(rt: Any) -> tuple[Any, Any, Any]:
    """(http to close, scholar, embedder) for Find answers (M12 §12.2): always OpenAlex with local vectors,
    whatever the S2 key (S2's citing path drops works without a DOI or arXiv id). Few retries: a person is
    waiting. The test override and the dev world as for path builds."""
    from paperpath.ingest.embed import FakeEmbedder, FastEmbedder
    from paperpath.ingest.http import CacheStore, ScholarlyHttp, credentials_from_prefs
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.pathbuilder import devworld
    from paperpath.pathbuilder.source import OpenAlexScholar

    if (override := rt.parts.get("scholar_override")) is not None:
        scholar, emb, _arxiv = override()
        return scholar.http, scholar, emb
    if devworld.enabled():
        fake = FakeEmbedder()
        dev = devworld.SyntheticOpenAlex()
        return dev, OpenAlexScholar(OpenAlex(dev), fake), fake  # type: ignore[arg-type]
    s = rt.settings
    http = ScholarlyHttp(
        credentials_from_prefs(rt.db),
        CacheStore(s.db_path, s.home / "cache" / "http"),
        max_retries=2,
        max_rate_limit_retries=1,
    )
    emb = FastEmbedder(s.home / "cache" / "models")
    return http, OpenAlexScholar(OpenAlex(http), emb), emb


def web_scout(factory: Any, check_cancelled: Any, *, enabled: bool) -> Any:
    """The path builder's web step: run only when it's on and a provider you added can search the web."""
    from paperpath.agents.outputs import parse_web_scout
    from paperpath.agents.web_search import searcher
    from paperpath.pathbuilder.pipeline import WebScout

    if not enabled:
        return WebScout(reason="web search is off in Preferences → Data sources")
    s = searcher(
        factory,
        "path_web_scout",
        parse_web_scout,
        whose="the path builder's provider",
        reply="reply with only the JSON object described in your instructions",
        check_cancelled=check_cancelled,
    )
    if s.run is None:
        return WebScout(reason=s.reason)
    return WebScout(run=s.run, provider=s.provider, chosen=s.chosen, for_routed=s.for_routed)


@job("path_build")
async def path_build(ctx: JobContext) -> dict[str, Any]:
    """Build (or re-run) the path in `payload.path_id`: steps 1–8 and 10, each shown live in the build log."""
    from paperpath.ingest.http import CacheStore, ScholarlyHttp, credentials_from_prefs
    from paperpath.pathbuilder.pipeline import STEP_IDX, STEPS, PathBuild
    from paperpath.pathbuilder.score import Weights
    from paperpath.services import prefs

    path_id = str(ctx.payload["path_id"])
    rt = ctx.runtime
    settings = rt.settings
    with ctx.db.read() as c:
        w = Weights.from_pref(prefs.get_pref(c, "ranking_weights"))

    def on_retry(msg: str) -> None:
        ctx.bus.publish("job.log", job_id=ctx.job_id, level="info", message=msg)

    async def on_step(step: str) -> None:
        await ctx.progress(STEP_IDX[step] / len(STEPS), step)

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        return (await rt.factory.run(agent_id, deps)).output

    http = ScholarlyHttp(
        credentials_from_prefs(ctx.db),
        CacheStore(settings.db_path, settings.home / "cache" / "http"),
        on_retry=on_retry,
    )
    scholar, embedder, arxiv = path_sources(rt, http)
    with ctx.db.read() as c:
        web_on = bool(prefs.get_pref(c, "path_web_search"))
    web = web_scout(rt.factory, ctx.check_cancelled, enabled=web_on)
    try:
        res = await PathBuild(
            db=ctx.db,
            bus=ctx.bus,
            run_agent=run_agent,
            scholar=scholar,
            embedder=embedder,
            path_id=path_id,
            arxiv=arxiv,
            weights=w,
            check_cancelled=ctx.check_cancelled,
            on_step=on_step,
            web=web,
        ).run()
    finally:
        await http.aclose()
    await ctx.log(f"path {path_id} ready (draft): {len(res.ordered.order)} papers")
    return {"path_id": path_id, "papers": len(res.ordered.order), "timings": res.timings, "http": http.stats}


@job("path_regenerate_stage")
async def path_regenerate_stage(ctx: JobContext) -> dict[str, Any]:
    """Add 2–3 papers from the pool to one stage, tag them, re-order, and re-write that stage's notes."""
    from paperpath.pathbuilder.draft import EditError
    from paperpath.services.paths import regenerate_stage

    path_id, stage = str(ctx.payload["path_id"]), int(ctx.payload["stage"])
    rt = ctx.runtime

    steps = {
        "path_concepts": (0.3, "tagging the new papers' concepts"),
        "path_pedagogy": (0.7, "writing the stage's notes"),
    }

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        if agent_id in steps:  # the page shows this step while the regeneration runs
            await ctx.progress(*steps[agent_id])
        return (await rt.factory.run(agent_id, deps)).output

    await ctx.progress(0.1, "choosing papers")
    try:
        added = await regenerate_stage(ctx.db, path_id, stage, run_agent)
    except EditError as e:
        ctx.bus.publish("path.changed", path_id=path_id, error=str(e))
        raise RuntimeError(str(e)) from None
    ctx.bus.publish("path.changed", path_id=path_id)
    await ctx.log(f"stage {stage + 1}: added {', '.join(added)}")
    return {"path_id": path_id, "stage": stage, "added": added}


@job("quiz_gen")
async def quiz_gen(ctx: JobContext) -> dict[str, Any]:
    """Write an end-of-paper quiz (M4). A failure is saved on the quiz as a sentence, with Retry."""
    from paperpath.services import quiz as qsvc
    from paperpath.services.agent_runs import error_message

    quiz_id = str(ctx.payload["quiz_id"])
    rt = ctx.runtime

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        return (await rt.factory.run(agent_id, deps)).output

    await ctx.progress(0.1, "writing questions")
    try:
        n = await qsvc.generate(ctx.db, quiz_id, run_agent)
    except Exception as e:
        msg = str(e) if isinstance(e, qsvc.QuizError) else error_message(e)
        async with ctx.db.write() as c:
            qsvc.fail(c, quiz_id, msg)
        ctx.bus.publish("quiz.changed", quiz_id=quiz_id, status="failed")
        raise
    ctx.bus.publish("quiz.changed", quiz_id=quiz_id, status="ready")
    return {"quiz_id": quiz_id, "questions": n}


@job("impl_author")
async def impl_author(ctx: JobContext) -> dict[str, Any]:
    """Write one exercise level and validate it (M5): tests pass on the solution, fail on the skeleton."""
    from pathlib import Path

    from paperpath.services import impl
    from paperpath.services.agent_runs import error_message

    level_id = str(ctx.payload["level_id"])
    rt = ctx.runtime

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        await ctx.progress(0.2, "writing the exercise")
        return (await rt.factory.run(agent_id, deps)).output

    try:
        status = await impl.author(
            ctx.db, Path(rt.settings.home), level_id, run_agent, rt.parts.get("impl"), ctx.bus
        )
    except Exception as e:
        msg = str(e) if isinstance(e, impl.ImplError) else error_message(e)
        async with ctx.db.write() as c:
            c.execute(
                "UPDATE impl_levels SET status = 'failed', error = ? WHERE id = ?", (msg[:2000], level_id)
            )
        ctx.bus.publish("impl.changed", level_id=level_id, status="failed")
        raise
    return {"level_id": level_id, "status": status}


@job("open_problems")
async def open_problems(ctx: JobContext) -> dict[str, Any]:
    """Build step 9 (M6): the sourced open problems of a finalised path, hidden until the Socratic stage."""
    from paperpath.services import open_problems as op
    from paperpath.services.agent_runs import error_message

    path_id = str(ctx.payload["path_id"])
    rt = ctx.runtime

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        await ctx.progress(0.3, "reading limitations and future work")
        return (await rt.factory.run(agent_id, deps)).output

    try:
        n = await op.mine(ctx.db, path_id, run_agent)
    except Exception as e:
        msg = str(e) if isinstance(e, op.OPError) else error_message(e)
        async with ctx.db.write() as c:
            c.execute(
                "UPDATE paths SET op_status = 'failed', op_error = ? WHERE id = ?", (msg[:1000], path_id)
            )
        ctx.bus.publish("socratic.changed", path_id=path_id, status="mining_failed")
        raise
    ctx.bus.publish("socratic.changed", path_id=path_id, status="mined")
    return {"path_id": path_id, "problems": n}


@job("pass_dimensions")
async def pass_dimensions(ctx: JobContext) -> dict[str, Any]:
    """Propose pass 2's dimensions for a path (M7): the first set, or "Propose more" as suggestions."""
    from paperpath.services import passes
    from paperpath.services.agent_runs import error_message

    path_id = str(ctx.payload["path_id"])
    rt = ctx.runtime

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
        await ctx.progress(0.3, "proposing dimensions")
        return (await rt.factory.run(agent_id, deps)).output

    try:
        n = await passes.propose(ctx.db, path_id, run_agent, more=bool(ctx.payload.get("more")))
    except Exception as e:
        async with ctx.db.write() as c:
            c.execute(
                "UPDATE paths SET dims_status = 'failed', dims_error = ? WHERE id = ?",
                (error_message(e)[:1000], path_id),
            )
        ctx.bus.publish("passes.changed", path_id=path_id)
        raise
    ctx.bus.publish("passes.changed", path_id=path_id)
    return {"path_id": path_id, "added": n}
