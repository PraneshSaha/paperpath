"""Provider tests: run the probe agents through a specific provider."""

from __future__ import annotations

import time
from typing import Any

from paperpath.agents.deps import Input, ProbeDeps
from paperpath.agents.factory.factory import AgentFactory
from paperpath.agents.factory.fixtures import load_fixture
from paperpath.llm.registry import ProviderConfig, ProviderError, build_model


async def test_provider(
    factory: AgentFactory, cfg: ProviderConfig, *, structured: bool = True
) -> dict[str, Any]:
    try:
        model = build_model(cfg)
    except ProviderError as e:
        return {"ok": False, "stage": "configure", "error": str(e)}
    except Exception as e:
        return {"ok": False, "stage": "configure", "error": f"{type(e).__name__}: {e}"}
    out: dict[str, Any] = {"ok": True, "checks": []}
    t0 = time.perf_counter()
    try:
        run = await factory.run(
            "probe_ping", ProbeDeps(input=Input(question="pineapple")), model=model, provider_id=cfg.id
        )
        ok = "pineapple" in str(run.output).lower()
        out["checks"].append({"name": "reply", "ok": ok, "ms": int((time.perf_counter() - t0) * 1000)})
    except Exception as e:
        out["checks"].append({"name": "reply", "ok": False, "error": _short(e)})
    if structured and out["checks"][-1]["ok"]:
        t0 = time.perf_counter()
        try:
            deps = load_fixture(factory.specs_dir, "probe_structured", "default", "ProbeDeps", factory.types)
            run = await factory.run("probe_structured", deps, model=model, provider_id=cfg.id)
            ok = run.output.year == 2016 and "gridpool" in run.output.title.lower()
            out["checks"].append(
                {"name": "tools + structured output", "ok": ok, "ms": int((time.perf_counter() - t0) * 1000)}
            )
        except Exception as e:
            out["checks"].append({"name": "tools + structured output", "ok": False, "error": _short(e)})
    # "ok" = reachable and answering; "full_capability" = also handles tools + structured output.
    # Small local models are often ok-but-limited; the UI shows both so "limited" isn't read as "broken".
    out["ok"] = out["checks"][0]["ok"]
    out["full_capability"] = all(c["ok"] for c in out["checks"]) and len(out["checks"]) > 1
    return out


def _short(e: BaseException) -> str:
    """A sentence a person can act on; the exception type only when we can't say anything better."""
    name = type(e).__name__
    status = getattr(e, "status_code", None)
    if "Connection" in name or "Timeout" in name:
        return "can't reach the provider: check the base URL, the network, and that it's running"
    if status in (401, 403):
        return "the provider rejected the API key"
    if status == 404:
        return "the provider doesn't know this model name"
    if status == 429:
        return "rate-limited or out of quota at the provider"
    return f"{name}: {str(e)[:300]}"
