"""Spike A harness: how reliably does each provider handle PaperPath's agent shapes?

Runs three probes N times per provider, one at a time so latencies are comparable:

* ping        plain text reply (reachable, follows a trivial instruction)
* structured  tools + nested structured output (ProbePaperFacts) — must read the fixture paper to answer
* tools       multi-tool question answering over the fixture paper (free text, must call ≥1 tool)
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from paperpath.agents.deps import Input, ProbeDeps
from paperpath.agents.factory.factory import AgentFactory
from paperpath.agents.factory.fixtures import load_fixture
from paperpath.llm.registry import ProviderConfig, build_model

PROBES = ("ping", "structured", "tools")


@dataclass
class Trial:
    probe: str
    run: int
    ok: bool
    ms: int
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    error: str | None = None
    detail: str | None = None


@dataclass
class ProviderReport:
    label: str
    model: str
    trials: list[Trial] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for p in PROBES:
            ts = [t for t in self.trials if t.probe == p]
            if not ts:
                continue
            ms = sorted(t.ms for t in ts if t.error is None) or [0]
            costs = [t.cost_usd for t in ts if t.cost_usd is not None]
            out[p] = {
                "runs": len(ts),
                "pass": sum(t.ok for t in ts),
                "errors": sum(t.error is not None for t in ts),
                "p50_ms": int(statistics.median(ms)),
                "p95_ms": ms[min(len(ms) - 1, int(0.95 * len(ms)))],
                "avg_tool_calls": round(statistics.mean(t.tool_calls for t in ts), 1),
                "cost_usd": round(sum(costs), 4) if costs else None,
            }
        return out


def parse_provider(spec: str) -> ProviderConfig:
    """`claude_code[:model]`, `codex[:model]`, `ollama:<model>`."""
    kind, _, model = spec.partition(":")
    if kind not in ("claude_code", "codex", "ollama"):
        raise ValueError(
            f"spike providers: claude_code[:model], codex[:model], ollama:<model> (got {spec!r})"
        )
    return ProviderConfig(kind=kind, model=model or None, name=spec)  # type: ignore[arg-type]


def _cost(result: Any) -> float | None:
    total = None
    for m in result.all_messages():
        c = (getattr(m, "provider_details", None) or {}).get("cost_usd")
        if c is not None:
            total = (total or 0.0) + float(c)
    return total


async def _trial(factory: AgentFactory, model: Any, probe: str, run: int) -> Trial:
    t0 = time.perf_counter()
    try:
        if probe == "ping":
            r = await factory.run("probe_ping", ProbeDeps(input=Input(question="pineapple")), model=model)
            out = str(r.output).strip().lower()
            ok, detail = out.strip(".!\"' ") == "pineapple", out[:80]
        elif probe == "structured":
            deps = load_fixture(factory.specs_dir, "probe_structured", "default", "ProbeDeps", factory.types)
            r = await factory.run("probe_structured", deps, model=model)
            o = r.output
            ok = (
                o.year == 2016
                and "gridpool" in o.title.lower()
                and any("okafor" in a.name.lower() for a in o.authors)
            )
            detail = f"{o.title[:40]} / {o.year} / {[a.name for a in o.authors][:2]}"
        else:
            deps = load_fixture(factory.specs_dir, "probe_tools", "default", "ProbeDeps", factory.types)
            r = await factory.run("probe_tools", deps, model=model)
            text = str(r.output).lower()
            ok = r.result.usage.tool_calls > 0 and "grid" in text and ("6" in text or "fixed" in text)
            detail = text[:80].replace("\n", " ")
        u = r.result.usage
        return Trial(
            probe,
            run,
            ok,
            int((time.perf_counter() - t0) * 1000),
            u.tool_calls,
            u.input_tokens,
            u.output_tokens,
            _cost(r.result),
            None,
            detail,
        )
    except Exception as e:
        return Trial(
            probe, run, False, int((time.perf_counter() - t0) * 1000), error=f"{type(e).__name__}: {e}"[:300]
        )


async def run_spike(
    factory: AgentFactory,
    providers: list[str],
    runs: int,
    out_dir: Path,
    probes: tuple[str, ...] = PROBES,
    progress: Any = print,
) -> Path:
    reports = []
    for spec in providers:
        cfg = parse_provider(spec)
        model = build_model(cfg)
        rep = ProviderReport(spec, getattr(model, "model_name", "?"))
        for i in range(runs):
            for p in probes:
                t = await _trial(factory, model, p, i)
                rep.trials.append(t)
                progress(
                    f"{spec:24} run {i + 1:>3}/{runs} {p:10} {'PASS' if t.ok else 'FAIL'} {t.ms:>6} ms"
                    f"{'  ' + t.error[:90] if t.error else ''}"
                )
        reports.append(rep)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"spike-a-{stamp}.json"
    path.write_text(
        json.dumps(
            {
                "at": stamp,
                "runs": runs,
                "providers": [
                    {
                        "label": r.label,
                        "model": r.model,
                        "summary": r.summary(),
                        "trials": [asdict(t) for t in r.trials],
                    }
                    for r in reports
                ],
            },
            indent=1,
        )
    )
    return path


def render_table(path: Path) -> str:
    data = json.loads(path.read_text())
    rows = [
        "| provider | probe | pass | errors | p50 ms | p95 ms | tools/run | cost $ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in data["providers"]:
        for probe, s in p["summary"].items():
            rows.append(
                f"| {p['label']} | {probe} | {s['pass']}/{s['runs']} | {s['errors']} | {s['p50_ms']} | "
                f"{s['p95_ms']} | {s['avg_tool_calls']} | {s['cost_usd'] if s['cost_usd'] is not None else '—'} |"
            )
    return "\n".join(rows)
