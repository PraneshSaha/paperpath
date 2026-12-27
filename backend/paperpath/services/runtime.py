"""Process-wide runtime: owns the DB, job worker and agent factory for one server launch.

Workstreams plug in here as they land (W3 database, W4 agents, W8 jobs).
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from paperpath.config import Settings

log = logging.getLogger(__name__)


@dataclass
class Runtime:
    settings: Settings
    parts: dict[str, Any] = field(default_factory=dict)
    db: Any = None
    conversations: Any = None
    router: Any = None
    factory: Any = None
    bus: Any = None
    worker: Any = None

    @classmethod
    async def start(cls, settings: Settings) -> Runtime:
        from paperpath.db import Database
        from paperpath.db.conversations import SqliteConversationStore

        rt = cls(settings)
        log.info("PaperPath runtime starting (home=%s)", settings.home)
        from paperpath.agents.factory import hashes
        from paperpath.agents.factory.factory import AgentFactory, DbRunRecorder
        from paperpath.llm.registry import DbModelRouter

        rt.db = Database.open(settings.db_path, strict=settings.dev)
        rt.conversations = SqliteConversationStore(rt.db)
        rt.router = DbModelRouter(rt.db)
        rt.factory = AgentFactory(rt.router, conversations=rt.conversations, recorder=DbRunRecorder(rt.db))
        rt.factory.load_all()  # fail fast: an invalid agent definition stops the server
        for problem in hashes.check(rt.factory.specs_dir, rt.factory.definitions):
            log.warning("agent definitions: %s", problem)

        from paperpath.jobs.events import EventBus
        from paperpath.jobs.registry import load_builtin
        from paperpath.jobs.worker import Worker

        load_builtin()
        rt.bus = EventBus()
        from paperpath.services import research

        research.publish = rt.bus.publish  # a checklist tick refreshes Today wherever it happened (M10b)
        rt.worker = Worker(rt.db, rt.bus, runtime=rt)
        await rt.worker.start()

        from paperpath.runners.tensorboard import TensorBoards
        from paperpath.services import impl

        async with rt.db.write() as c:
            if impl.sweep_interrupted(c):
                log.info("marked exercise runs interrupted by the last shutdown")
            from paperpath.services import discussions, steps

            if discussions.sweep_interrupted(c):
                log.info("marked discussion turns interrupted by the last shutdown as cancelled")
            from paperpath.services import answers

            if answers.sweep_interrupted(c):
                log.info("marked Find answers searches interrupted by the last shutdown as failed")
            from paperpath.services import pass_scores

            if pass_scores.sweep_interrupted(c):
                log.info("marked pass scores interrupted by the last shutdown as failed")
            from paperpath.services import mechanisms

            if mechanisms.sweep_interrupted(c):
                log.info("marked mechanism suggestions interrupted by the last shutdown as failed")
            if reopened := steps.reopen_unmet(c):  # primary papers finished before their steps (M10a)
                log.info("reopened %d primary paper(s) finished before their steps", len(reopened))
        from paperpath.services import focus

        async with rt.db.write() as c:  # its own transaction: M15's one-time backfill of focus time
            if focus.backfill(c):
                log.info("backfilled focus time from reading events and experiments' first runs")
        rt.parts["impl"] = impl.Manager(rt)
        from paperpath.services import kernels

        # notebook kernels outlive PaperPath: follow the live ones again (M9b-1b)
        rt.parts["kernels"] = kernels.Kernels(rt)
        await rt.parts["kernels"].boot()
        # leftover staging is cleared; volume clones of runs that ended while PaperPath was closed become versions
        from paperpath.services import volumes

        rt.parts["volumes_boot"] = asyncio.create_task(volumes.boot(rt.db, rt.settings.home))
        # remote runs still going are followed again; leftover paperpath-* pods are terminated (M6 §1.3)
        rt.parts["impl_boot"] = asyncio.create_task(_remote_boot(rt.parts["impl"]))
        # PAPERPATH_TB_IDLE_S shortens the idle shutdown for scenario runs
        rt.parts["tensorboard"] = TensorBoards(idle_s=float(os.environ.get("PAPERPATH_TB_IDLE_S", "600")))

        from paperpath.ingest.watcher import Watcher

        rt.parts["watcher"] = Watcher(rt)
        await rt.parts["watcher"].start()

        from paperpath.services import qa

        try:
            swept = await qa.service(rt).sweep_popovers()
            if swept:
                log.info("removed %d old Explain popover conversations", swept)
        except Exception:
            log.warning("couldn't sweep old popover conversations", exc_info=True)
        return rt

    async def stop(self) -> None:
        from paperpath.services import research

        research.publish = None
        qa_svc = self.parts.get("qa")
        if qa_svc is not None:
            for run_id in list(qa_svc.runs):
                await qa_svc.cancel(run_id)
        if "socratic" in self.parts:
            await self.parts["socratic"].stop_all()
        if "discussions" in self.parts:  # running turns end as cancelled; nothing resumes by itself
            await self.parts["discussions"].stop_all()
        from paperpath.services import answers

        await answers.stop_all(self)  # Find answers searches end as failed; Search again starts over
        from paperpath.services import pass_scores

        await pass_scores.stop_all(self)  # running pass scores end as failed; Score again starts over
        from paperpath.services import mechanisms

        await mechanisms.stop_all(self)  # running suggestions end as failed (M16)
        if "kernels" in self.parts:  # stops following; the kernels themselves keep running
            await self.parts["kernels"].shutdown()
        if "impl" in self.parts:
            await self.parts["impl"].shutdown()
        if "tensorboard" in self.parts:
            await self.parts["tensorboard"].stop_all()
        if "watcher" in self.parts:
            await self.parts["watcher"].stop()
        if self.worker is not None:
            await self.worker.stop()
        if self.db is not None:
            self.db.close()
        log.info("PaperPath runtime stopped")


async def _remote_boot(mgr: Any) -> None:
    try:
        n = await mgr.remote.reattach()
        if n:
            log.info("reattached to %d remote run(s)", n)
        for provider, res in (await mgr.remote.sweep_orphans()).items():
            if res.get("terminated"):
                log.warning("terminated %d leftover %s machine(s)", len(res["terminated"]), provider)
    except Exception:
        log.warning("remote runs: start-up checks failed", exc_info=True)
