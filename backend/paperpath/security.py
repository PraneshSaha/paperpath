"""Localhost hardening (PLAN §11).

* Exact Host allowlist (defeats DNS rebinding).
* Per-launch token in the `X-PaperPath-Token` header on every /api request. GET routes that a
  browser loads directly (SSE, PDF range requests) may pass it as `?t=` instead.
* Origin, when present, must be ours.

Pure ASGI middleware, so streaming responses (SSE) are untouched.
"""

from __future__ import annotations

import hmac
import json
import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import parse_qs

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

TOKEN_HEADER = "x-paperpath-token"
# GET routes allowed to carry the token as ?t= (browser-initiated loads that cannot set headers)
QUERY_TOKEN_PREFIXES = ("/api/events", "/api/files/")
DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def new_launch_token() -> str:
    return secrets.token_urlsafe(32)


class LocalhostGuard:
    def __init__(self, app: ASGIApp, *, port: int, token: str, dev: bool = False) -> None:
        self.app = app
        self.token = token
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if dev:
            self.origins.update(DEV_ORIGINS)
            self.hosts.update({"127.0.0.1:5173", "localhost:5173"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if headers.get("host", "") not in self.hosts:
            await _reject(send, 400, "bad_host")
            return
        origin = headers.get("origin")
        if origin is not None and origin not in self.origins:
            await _reject(send, 403, "bad_origin")
            return
        path: str = scope.get("path", "")
        if path.startswith("/api/") and path != "/api/health":
            supplied = headers.get(TOKEN_HEADER)
            if supplied is None and scope.get("method") == "GET" and path.startswith(QUERY_TOKEN_PREFIXES):
                qs = parse_qs(scope.get("query_string", b"").decode("latin-1"))
                supplied = (qs.get("t") or [None])[0]
            if supplied is None or not hmac.compare_digest(supplied, self.token):
                await _reject(send, 403, "bad_token")
                return
        await self.app(scope, receive, send)


async def _reject(send: Send, status: int, code: str) -> None:
    body = json.dumps({"error": code}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})
