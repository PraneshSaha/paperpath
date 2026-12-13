"""Built-in job handlers."""

from __future__ import annotations

import asyncio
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


RETRY_PAUSE_S = 2.0


def _worth_retrying(e: BaseException) -> bool:
    """A provider error a second try can fix: an invalid or empty reply, a timeout, overload, a 5xx or a
    rate limit. Not a bad key, missing access, a rejected request, or a cancelled job."""
    from pydantic_ai import exceptions as x

    if type(e).__name__ == "JobCancelled":
        return False
    fixed = (x.ModelAuthenticationError, x.ModelNotFoundError, x.ModelRequestRejectedError, x.ModelQuotaExceededError,
             x.ModelContextWindowExceededError, x.ModelFeatureUnsupportedError, x.UserError)  # fmt: skip
    if isinstance(e, fixed):
        return False
    return isinstance(e, (x.ModelAPIError, x.UnexpectedModelBehavior, TimeoutError, ConnectionError))


GO_AHEAD = (
    "Go ahead: search the web now with your web search tool, then reply with only the JSON object "
    "described in your instructions."
)


def web_scout(factory: Any, check_cancelled: Any, *, enabled: bool) -> Any:
    """The path builder's web step: run only when it's on and the routed provider has its own web search."""
    from paperpath.pathbuilder.pipeline import WebScout

    if not enabled:
        return WebScout(reason="web search is off in Preferences → Data sources")
    info = factory.web_search_for("path_web_scout")
    if info is None or not info.available:
        if info is None or not info.routed:
            return WebScout(reason="the path builder's provider can't search the web")
        return WebScout(reason=f"{info.routed} can't search the web, and no other provider you added can")
    who = f"{info.provider} ({info.model})" if info.model else info.provider

    async def once(deps: Any, follow_up: Any = None) -> Any:
        check_cancelled()
        extra: dict[str, Any] = {"follow_up": follow_up} if follow_up is not None else {}
        if info.fallback:  # the routed provider can't search: another one you added does the search only
            model = factory.model_for(info.provider_id)
            return await factory.run(
                "path_web_scout", deps, web_search=True, model=model, provider_id=info.provider_id, **extra
            )
        return await factory.run("path_web_scout", deps, web_search=True, **extra)

    async def run(deps: Any) -> Any:
        """One retry when the answer has no paper list. A model sometimes only announces the search and
        stops ("I'll search for reading lists…", seen live on deepseek-flash, twice in a row when asked
        afresh), so the retry continues that exchange and tells it to go ahead. The second failure names
        what it said, for the build log."""
        import re

        from paperpath.agents.outputs import parse_web_scout

        try:
            first = await once(deps)
        except Exception as e:
            if not _worth_retrying(e):
                raise
            await asyncio.sleep(RETRY_PAUSE_S)  # a provider hiccup (seen live: an empty body from DeepSeek)
            first = await once(deps)
        text = str(first.output or "")
        try:
            return parse_web_scout(text)
        except ValueError:
            go_on = (first.result.all_messages(), GO_AHEAD)
            text = str((await once(deps, go_on)).output or "")
        try:
            return parse_web_scout(text)
        except ValueError as e:
            said = re.sub(r"\s+", " ", text).strip()[:140] or "nothing"
            raise ValueError(f"{e}, twice (the second reply began: {said!r})") from None

    if info.chosen:  # picked under "Search with": say so, not that the routed provider can't search
        return WebScout(run=run, provider=who, chosen=True)
    return WebScout(run=run, provider=who, for_routed=info.routed if info.fallback else "")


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

    async def run_agent(agent_id: str, deps: Any) -> Any:
        ctx.check_cancelled()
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
    from paperpath.services.qa import error_message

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
    from paperpath.services.qa import error_message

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
    from paperpath.services.qa import error_message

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
