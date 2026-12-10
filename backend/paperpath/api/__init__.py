"""Thin routers. Each workstream registers its router here."""

from __future__ import annotations

from fastapi import FastAPI


def register_routers(app: FastAPI) -> None:
    from paperpath.api import agents, habit, impl, jobs, library, paths, providers, qa, quiz, reader, review
    from paperpath.api import settings as settings_api

    for module in (
        settings_api,
        providers,
        agents,
        jobs,
        paths,
        library,
        reader,
        qa,
        quiz,
        review,
        habit,
        impl,
    ):
        app.include_router(module.router, prefix="/api")
