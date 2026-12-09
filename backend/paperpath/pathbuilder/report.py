"""Self-contained HTML report for a built path (Spike B review)."""

from __future__ import annotations

import html
from datetime import date

from paperpath.pathbuilder.builder import BuildResult
from paperpath.pathbuilder.checks import run_checks
from paperpath.pathbuilder.graph import cos
from paperpath.pathbuilder.score import is_frontier
from paperpath.pathbuilder.select import MIN_RELEVANCE

CSS = """
:root{--bg:#fbfaf7;--fg:#1d1c1a;--mut:#6b675f;--line:#e4e0d8;--card:#fff;--ok:#1f7a4d;--bad:#b3261e;--acc:#3456c8}
@media (prefers-color-scheme:dark){:root{--bg:#151513;--fg:#ece9e2;--mut:#9c978d;--line:#2d2c28;--card:#1d1c1a;--ok:#5fc48f;--bad:#f08a80;--acc:#8ea6ff}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0;padding:24px 16px}
main{max-width:980px;margin:0 auto}h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px}
.mut{color:var(--mut)}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:8px 0}
.branch{margin-left:28px;border-style:dashed}.prelude{margin-left:28px;border-style:dotted}
.tag{font-size:12px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;margin-left:6px;color:var(--mut)}
.ok{color:var(--ok)}.bad{color:var(--bad)}table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.bars{font:12px ui-monospace,monospace;color:var(--mut)}.stage{color:var(--acc);font-weight:600;margin-top:18px}
"""


def _bd(scores: dict[str, float]) -> str:
    keys = ("relevance", "citations", "influence", "centrality", "coverage")
    return " · ".join(f"{k[:3]} {scores.get(k, 0):.2f}" for k in keys)


def render_report(res: BuildResult, today: date | None = None) -> str:
    pool, o, spec = res.pool, res.ordered, res.spec
    e = html.escape
    sel = set(res.selected)
    stage_of = {k: i for i, st in enumerate(o.stages) for k in st}
    prelude = {k for k, p in o.branches.items() if o.order.index(k) < o.order.index(p)}
    rows = []
    last_stage = None
    for k in o.order:
        c = pool.cands[k]
        on_spine = k not in o.branches
        st = stage_of.get(k) if on_spine else None
        if st is not None and st != last_stage:
            rows.append(f'<div class="stage">Stage {st + 1}</div>')
            last_stage = st
        tags = []
        if k in pool.anchors:
            tags.append("anchor")
        if is_frontier(c, today):
            tags.append("frontier")
        if not on_spine:
            tags.append(
                "prelude to " + e(pool.cands[o.branches[k]].rec.title[:40])
                if k in prelude
                else "branch of " + e(pool.cands[o.branches[k]].rec.title[:40])
            )
        cls = "card" + ("" if on_spine else (" prelude" if k in prelude else " branch"))
        rows.append(
            f'<div class="{cls}"><b>{e(c.rec.title)}</b> <span class="mut">({c.rec.year})</span>'
            + "".join(f'<span class="tag">{t}</span>' for t in tags)
            + f'<div class="bars">score {c.score:.3f} — {_bd(c.scores)} · cites {c.rec.citation_count}</div>'
            + f'<div class="mut">{e(c.reason)}</div></div>'
        )
    checks = "".join(
        f'<tr><td class="{"ok" if ok else "bad"}">{"PASS" if ok else "FAIL"}</td><td>{e(n)}</td><td>{e(d)}</td></tr>'
        for n, ok, d in run_checks(res, today)
    )
    rejected = sorted(
        (c for k, c in pool.cands.items() if k not in sel), key=lambda c: c.score, reverse=True
    )[:15]

    def why(c) -> str:  # type: ignore[no-untyped-def]
        if c.scores.get("relevance", 0) < MIN_RELEVANCE:
            return f"off-topic: relevance {c.scores.get('relevance', 0):.2f} < {MIN_RELEVANCE}"
        if is_frontier(c, today):
            return "frontier quota already filled by higher frontier scores"
        near = max(
            (
                (cos(c.vec, pool.cands[k].vec), k)
                for k in sel
                if c.vec is not None and pool.cands[k].vec is not None
            ),
            default=(0.0, None),
        )
        nt = pool.cands[near[1]].rec.title[:50] if near[1] else "—"
        return f"budget full; closest selected: {e(nt)} (cos {near[0]:.2f})"

    rej = "".join(
        f"<tr><td>{e(c.rec.title)}</td><td>{c.rec.year}</td><td>{c.score:.3f}</td><td>{why(c)}</td></tr>"
        for c in rejected
    )
    timings = ", ".join(f"{k} {v}s" for k, v in res.timings.items())
    log = "".join(f"<li>{e(x)}</li>" for x in pool.log)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Path: {e(spec.title)}</title>
<style>{CSS}</style></head><body><main>
<h1>{e(spec.title)}</h1><div class="mut">depth {spec.depth} · pool {len(pool.cands)} · selected {len(sel)} ·
spine {len(o.spine)} · {timings}</div>
<h2>Quality checks</h2><table>{checks}</table>
<h2>Reading order</h2>{"".join(rows)}
<h2>Why not? (top rejected)</h2><table><tr><th>paper</th><th>year</th><th>score</th><th>reason</th></tr>{rej}</table>
<h2>Build log</h2><ul class="mut">{log}</ul>
</main></body></html>"""
