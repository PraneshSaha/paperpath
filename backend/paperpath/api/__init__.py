"""Thin routers. Each workstream registers its router here."""

from __future__ import annotations

from fastapi import FastAPI


def register_routers(app: FastAPI) -> None:
    from paperpath.api import (
        agents,
        habit,
        impl,
        jobs,
        library,
        paths,
        providers,
        qa,
        quiz,
        reader,
        review,
        runners,
    )
    from paperpath.api import answers as answers_api
    from paperpath.api import discussions as discussions_api
    from paperpath.api import expand as expand_api
    from paperpath.api import findings as findings_api
    from paperpath.api import journal as journal_api
    from paperpath.api import onward as onward_api
    from paperpath.api import open_problems as open_problems_api
    from paperpath.api import passes as passes_api
    from paperpath.api import question_pins as question_pins_api
    from paperpath.api import settings as settings_api
    from paperpath.api import volumes as volumes_api

    for module in (
        settings_api,
        volumes_api,
        providers,
        agents,
        jobs,
        paths,
        expand_api,
        library,
        reader,
        qa,
        quiz,
        review,
        habit,
        impl,
        passes_api,
        onward_api,
        journal_api,
        findings_api,
        runners,
        open_problems_api,
        discussions_api,
        answers_api,
        question_pins_api,
    ):
        app.include_router(module.router, prefix="/api")
