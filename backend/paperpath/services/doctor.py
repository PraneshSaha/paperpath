"""`paperpath doctor`: environment checks, each with a fix hint. Probes are injectable for tests."""

from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

Level = Literal["ok", "warn", "fail"]


@dataclass
class Check:
    name: str
    level: Level
    detail: str
    hint: str | None = None


async def check_s2(key: str | None, client: httpx.AsyncClient) -> Check:
    if not key:
        return Check(
            "Semantic Scholar key",
            "warn",
            "not set — keyless requests share a slow public pool",
            "Preferences → Data sources, or `paperpath config set s2-key`",
        )
    try:
        r = await client.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={"query": "attention", "limit": 1, "fields": "title"},
            headers={"x-api-key": key},
            timeout=10,
        )
    except httpx.HTTPError as e:
        return Check("Semantic Scholar key", "warn", f"set, but S2 unreachable ({type(e).__name__})", None)
    if r.status_code in (401, 403):
        return Check("Semantic Scholar key", "fail", "set but rejected by S2", "check the key in Preferences")
    return Check("Semantic Scholar key", "ok", f"set and valid (HTTP {r.status_code})")


def check_openalex(email: str | None, key: bool = False) -> Check:
    if key:
        return Check("OpenAlex", "ok", "API key set (its own daily budget, 10 req/s)")
    if email:
        return Check("OpenAlex email", "ok", "set (polite pool, 10 req/s)")
    return Check(
        "OpenAlex email",
        "warn",
        "not set (3 req/s)",
        "Preferences → Data sources, or `paperpath config set openalex-email`",
    )


CLAUDE_NOTE = (
    "optional and not recommended: subscription login is never the default (Anthropic's terms); "
    "an Anthropic API key is the supported way"
)


async def check_claude(probe: Any | None) -> Check:
    name = "Claude Code (subscription)"
    if shutil.which("claude") is None:
        return Check(name, "ok", "`claude` not installed", CLAUDE_NOTE)
    if probe is None:
        return Check(name, "ok", "`claude` found (login not probed: --no-probe)", CLAUDE_NOTE)
    try:
        ok = await probe()
    except Exception as e:
        return Check(
            name,
            "fail",
            f"probe failed: {type(e).__name__}: {str(e)[:120]}",
            "run `claude` once in a terminal and log in; " + CLAUDE_NOTE,
        )
    return Check(
        name, "ok" if ok else "fail", "logged in, answered the ping" if ok else "wrong reply", CLAUDE_NOTE
    )


def check_codex() -> Check:
    from paperpath.llm.registry import codex_login_status

    if shutil.which("codex") is None:
        return Check("Codex", "warn", "`codex` not on PATH", None)
    st = codex_login_status()
    if st["usable"]:
        return Check("Codex", "ok", "logged in with a ChatGPT account")
    return Check("Codex", "warn", f"logged_in={st['logged_in']} mode={st['mode']}", st["hint"])


async def check_ollama(base_url: str | None = None) -> Check:
    from paperpath.llm.ollama import list_models

    r = await list_models(base_url)
    if not r["reachable"]:
        return Check("Ollama", "warn", "not reachable", "start it with `ollama serve` (optional)")
    names = ", ".join(m["name"] for m in r["models"][:8]) or "no models pulled"
    return Check("Ollama", "ok", names)


def check_disk(home: Path, min_gb: float = 2.0) -> Check:
    free = shutil.disk_usage(home if home.exists() else home.parent).free / 1e9
    lvl: Level = "ok" if free >= min_gb else "fail"
    return Check("Disk free", lvl, f"{free:.1f} GB at {home}", None if lvl == "ok" else "free up space")


def check_torch() -> list[Check]:
    out = []
    if importlib.util.find_spec("torch") is None:
        out.append(
            Check("PyTorch", "warn", "not installed (needed for local implementation exercises, M5)", None)
        )
    else:
        import torch

        accel = (
            "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
        )
        out.append(Check("PyTorch", "ok", f"{torch.__version__}, device {accel}"))
    has_tb = importlib.util.find_spec("tensorboard") is not None
    out.append(
        Check("TensorBoard", "ok" if has_tb else "warn", "installed" if has_tb else "not installed", None)
    )
    return out


async def run_all(
    settings: Any,
    *,
    s2_key: str | None,
    openalex_email: str | None,
    claude_probe: Any | None,
    openalex_key: bool = False,
) -> list[Check]:
    async with httpx.AsyncClient() as client:
        checks = [await check_s2(s2_key, client)]
    checks += [
        check_openalex(openalex_email, openalex_key),
        await check_claude(claude_probe),
        check_codex(),
        await check_ollama(),
        check_disk(settings.home),
        *check_torch(),
    ]
    return checks
