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
    from paperpath.ingest.openalex import OpenAlex
    from paperpath.ingest.s2 import S2
    from paperpath.pathbuilder.builder import build, persist
    from paperpath.pathbuilder.checks import run_checks
    from paperpath.pathbuilder.report import render_report
    from paperpath.pathbuilder.score import Weights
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
                res = await build(spec, S2(http), OpenAlex(http), Arxiv(http), weights=w, progress=progress)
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
