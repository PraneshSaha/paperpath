"""Scripted outputs for the dev `test` provider's structured calls (path builder agents, M3).

They read the rendered user message (the same text a real model sees) and answer plausibly and
deterministically, so UI scenario runs and e2e tests exercise every step without a real model.
Dev mode only: `registry._dev_fake_model` calls `structured()` by output schema title.
"""

from __future__ import annotations

import html
import re
from typing import Any

_PAPER = re.compile(r"^\[(\d+)\] (?:stage (\d+) · (\w+) · )?(.+?) \((\d{4}|None)\)(?:\.| |$).*$", re.M)
_GROUP = re.compile(r"^\[(\d+)\] (.+)$", re.M)

DETECTION_LANDMARKS = [
    "Rich feature hierarchies for accurate object detection",
    "Fast R-CNN",
    "Faster R-CNN",
    "Mask R-CNN",
]


def _question(text: str) -> str:
    m = re.findall(r"<question>(.*?)</question>", text, re.S)
    return html.unescape(m[-1].strip()) if m else ""


def _short(title: str) -> str:
    """A title up to its colon, or its first ~8 words (dev notes only)."""
    head = title.split(":")[0].strip()
    words = head.split()
    return head if len(words) <= 8 else " ".join(words[:8]) + "…"


def _concept_of(title: str) -> str:
    """A short concept name from a title (dev only): its first two meaningful words."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z-]+", title) if w.lower() not in _STOP]
    return " ".join(words[:2]).lower() or "method"


_STOP = {"a", "an", "the", "of", "for", "and", "with", "in", "on", "to", "via", "towards", "using", "from"}


def topic(text: str) -> dict[str, Any]:
    q = _question(text) or "a research topic"
    chosen = [html.unescape(m.group(4)) for m in _PAPER.finditer(text)]
    detection = re.search(r"detect|r-cnn|rcnn", q + " ".join(chosen), re.I)
    return {
        "title": (q[:1].upper() + q[1:])[:80],
        # "flaky" is kept so the scenario hook (registry._flaky_once) can see it in later steps
        "core_query": ("flaky " if "flaky" in q.lower() else "") + "region-based object detection"
        if detection
        else q,
        "aliases": ["two-stage detectors"] if detection else [],
        "subtopics": ["two-stage detectors", "feature pyramids", "instance segmentation"]
        if detection
        else [f"{q} methods", f"{q} applications"],
        "landmark_titles": chosen or (DETECTION_LANDMARKS if detection else [q]),
        "arxiv_categories": ["cs.CV"] if detection else [],
        "scope_notes": "Dev topic spec.",
    }


def concepts(text: str) -> dict[str, Any]:
    papers, defs, prev = [], {}, None
    for m in _PAPER.finditer(text):
        n, title, year = int(m.group(1)), html.unescape(m.group(4)), m.group(5)
        c = _concept_of(title)
        papers.append(
            {
                "paper": n,
                "introduces": [c],
                "uses": [prev] if prev else [],
                "improves": [prev] if prev and n % 2 == 0 else [],
                "implementability": ("full", "partial", "theory")[n % 3],
                "component": f"{c} layer",
                "dataset": "PASCAL VOC 2007" if year != "None" and int(year) < 2016 else "COCO 2017",
            }
        )
        defs[c] = f"The core idea introduced by “{title[:60]}”."
        prev = c
    return {"papers": papers, "concepts": [{"name": k, "description": v} for k, v in defs.items()]}


def merge(text: str) -> dict[str, Any]:
    groups = []
    for m in _GROUP.finditer(text):
        names = [x.strip() for x in html.unescape(m.group(2)).split(";") if x.strip()]
        if len(names) > 1:
            groups.append({"canonical": min(names, key=len), "members": names})
    return {"groups": groups}


def pedagogy(text: str) -> dict[str, Any]:
    rows = [
        (int(m.group(1)), int(m.group(2) or 1), m.group(3) or "spine", html.unescape(m.group(4)))
        for m in _PAPER.finditer(text)
    ]
    stages: dict[int, str] = {}
    for row in rows:
        stages.setdefault(row[1], row[3])
    nodes, bridges, prev_spine = [], [], None
    prev_title = None
    for n, _stage, place, title in rows:
        why = f"Dev note: {_short(title)} " + (
            f"builds on {_short(prev_title)}." if prev_title else "starts the path."
        )
        nodes.append(
            {"paper": n, "why": why, "focus": "the method section", "skip": "the appendix" if n % 2 else ""}
        )
        if place == "spine":
            if prev_spine is not None:
                bridges.append(
                    {"from_paper": prev_spine, "to_paper": n, "text": f"Dev bridge {prev_spine} → {n}."}
                )
            prev_spine = n
        prev_title = title
    return {
        "title": "Dev path",
        "stages": [
            {"stage": s, "title": _concept_of(t).capitalize(), "summary": "Dev stage summary."}
            for s, t in sorted(stages.items())
        ],
        "nodes": nodes,
        "bridges": bridges,
        "swaps": [],
    }


HANDLERS = {"TopicSpecOut": topic, "ConceptBatch": concepts, "ConceptMerge": merge, "PathPlan": pedagogy}


def structured(schema_title: str | None, user_text: str) -> dict[str, Any] | None:
    fn = HANDLERS.get(schema_title or "")
    return fn(user_text) if fn else None
