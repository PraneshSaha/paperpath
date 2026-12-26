"""FastAPI application factory, SPA serving and lifespan."""

from __future__ import annotations

import html
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from paperpath import __version__
from paperpath.config import Settings, get_settings
from paperpath.security import LocalhostGuard, new_launch_token

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


def static_dir() -> Path:
    """The built frontend: the package's own, or `PAPERPATH_STATIC_DIR` (scenario servers serve a separate build
    so testing never swaps the frontend under a running PaperPath)."""
    return Path(os.environ.get("PAPERPATH_STATIC_DIR") or STATIC_DIR)


_PLACEHOLDER = """<!doctype html><html><head><meta charset="utf-8"><title>PaperPath</title>
<meta name="paperpath-token" content="{token}"></head>
<body style="font-family:system-ui;padding:2rem"><h1>PaperPath</h1>
<p>The frontend has not been built yet. Run <code>make build-frontend</code>.</p></body></html>"""


def create_app(settings: Settings | None = None, *, token: str | None = None) -> FastAPI:
    settings = settings or get_settings()
    token = token or new_launch_token()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        from paperpath.services.runtime import Runtime

        runtime = await Runtime.start(settings)
        app.state.runtime = runtime
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="PaperPath", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.token = token

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    from paperpath.api import register_routers

    register_routers(app)

    static = static_dir()
    index = static / "index.html"

    def _index_html() -> str:
        meta = f'<meta name="paperpath-token" content="{html.escape(token)}">'
        if index.exists():
            return index.read_text(encoding="utf-8").replace("<head>", "<head>" + meta, 1)
        return _PLACEHOLDER.format(token=html.escape(token))

    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{spa_path:path}", include_in_schema=False)
    async def spa(spa_path: str) -> Response:
        if spa_path.startswith("api/"):
            return Response(status_code=404)
        candidate = (static / spa_path).resolve()
        if (
            spa_path
            and candidate.is_file()
            and candidate.is_relative_to(static.resolve())
            and candidate != index
        ):
            from fastapi.responses import FileResponse

            return FileResponse(candidate)
        return HTMLResponse(_index_html(), headers={"cache-control": "no-store"})

    guarded = LocalhostGuard(app, port=settings.port, token=token, dev=settings.dev)
    app.state.guarded = guarded
    return app


def create_guarded_app(settings: Settings | None = None, *, token: str | None = None) -> LocalhostGuard:
    """The ASGI callable actually served: the app wrapped in the localhost guard."""
    app = create_app(settings, token=token)
    guard: LocalhostGuard = app.state.guarded
    return guard
