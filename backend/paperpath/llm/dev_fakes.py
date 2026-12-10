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


# ---- M4 quizzes and review ------------------------------------------------------------------------
_PAGE = re.compile(r"^\[page (\d+)\]\n(.*?)(?=^\[page \d+\]|</paper_excerpt>)", re.M | re.S)
_SENT = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]{3,}")
_COMMON = {
    "that",
    "this",
    "with",
    "from",
    "which",
    "their",
    "there",
    "these",
    "those",
    "into",
    "than",
    "then",
    "when",
    "what",
    "where",
    "because",
    "about",
    "does",
    "each",
    "every",
    "while",
    "they",
    "them",
    "have",
    "been",
    "were",
    "will",
    "would",
    "could",
    "should",
    "also",
    "only",
    "more",
    "most",
    "such",
    "over",
    "after",
    "before",
    "paper",
    "uses",
    "used",
    "using",
    "makes",
    "your",
}
_DISTRACTORS = [
    "It removes the need for any labelled training data.",
    "It only applies when images are processed in grayscale.",
    "It replaces the network with a hand-tuned decision tree.",
    "It trades all accuracy for a smaller model file.",
    "It requires a separate network for every object class.",
]
# conceptual, like the real prompt asks for: why / what-if / how it connects, never "what does page N say"
_MCQ_T = [
    "Which idea best explains why {c} works in this paper's approach?",
    "What is the key reason {c} helps here?",
]
_SHORT_T = [
    "Explain why {c} matters to the paper's approach, and what would go wrong without it.",
    "How would the method behave if {c} were changed or removed? Reason from the paper's argument.",
]


def _excerpt(text: str, note: str) -> list[str]:
    m = re.search(rf'<paper_excerpt note="{note}[^"]*">(.*?)</paper_excerpt>', text, re.S)
    return [
        html.unescape(x[2:].strip()) for x in (m.group(1).splitlines() if m else []) if x.startswith("- ")
    ]


def _terms(s: str) -> list[str]:
    out: list[str] = []
    for w in _WORD.findall(s.lower()):
        if w not in _COMMON and w not in out:
            out.append(w)
    return out


def quiz_draft(text: str) -> dict[str, Any]:
    pages = [(int(p), html.unescape(t).strip()) for p, t in _PAGE.findall(text)]
    sents = [(p, s.strip()) for p, t in pages for s in _SENT.split(t) if len(s.split()) >= 6]
    if not sents:
        sents = [(pages[0][0] if pages else 1, "The paper introduces its method and evaluates it.")]
    concepts, avoid = _excerpt(text, "concepts"), set(_excerpt(text, "avoid"))
    off = len(avoid)
    qs: list[dict[str, Any]] = []
    for i in range(6):
        p, s = sents[(off + i) % len(sents)]
        clip = s if len(s) <= 140 else s[:137].rsplit(" ", 1)[0] + "…"
        concept = concepts[i % len(concepts)] if concepts else ""
        t = (off // 6 + i) % 2
        if i < 3:
            correct = (off + i) % 4
            opts = [_DISTRACTORS[(off + i + k) % len(_DISTRACTORS)] for k in range(3)]
            opts.insert(correct, clip)
            prompt = _MCQ_T[t].format(c=concept or "the paper's method")
            q = {
                "kind": "mcq",
                "prompt": prompt,
                "options": opts,
                "correct": correct,
                "answer": f"Page {p} says: {clip}",
                "rubric": "",
                "concept": concept,
                "page": p,
            }
        else:
            prompt = _SHORT_T[t].format(c=concept or "the paper's main idea")
            terms = _terms(s)[:3]
            q = {
                "kind": "short",
                "prompt": prompt,
                "options": [],
                "correct": 0,
                "answer": s,
                "rubric": "mentions " + ", ".join(terms),
                "concept": concept,
                "page": p,
            }
        n = 2
        while q["prompt"] in avoid or any(x["prompt"] == q["prompt"] for x in qs):
            q["prompt"] = f"{prompt} (angle {n})"
            n += 1
        qs.append(q)
    return {"questions": qs}


def _score(response: str, reference: str) -> float:
    r = response.strip().lower()
    if not r or any(x in r for x in ("no idea", "don't know", "dont know", "not sure")):
        return 0.0
    terms = _terms(reference)
    hits = sum(1 for w in terms if w in r)
    return round(min(1.0, hits / max(1, min(3, len(terms)))), 2)


_ITEM = re.compile(
    r'<passage note="question (\d+)[^"]*">(.*?)</passage>\s*<question note="[^"]*">(.*?)</question>', re.S
)


def quiz_grades(text: str) -> dict[str, Any]:
    out = []
    for n, passage, resp in _ITEM.findall(text):
        passage, resp = html.unescape(passage), html.unescape(resp)
        key = passage.split("Model answer:", 1)[-1]
        s = _score(resp, key)
        fb = (
            "Correct: you covered the main point."
            if s >= 0.85
            else "Partly right; the model answer adds more."
            if s > 0
            else "This misses the point; reread the page."
        )
        out.append({"n": int(n), "score": s, "feedback": fb, "misconception": ""})
    return {"grades": out}


def review_grade(text: str) -> dict[str, Any]:
    ps = re.findall(r"<passage[^>]*>(.*?)</passage>", text, re.S)
    ans = re.findall(r"<question[^>]*>(.*?)</question>", text, re.S)
    back = html.unescape(ps[-1]) if ps else ""
    s = _score(html.unescape(ans[-1]) if ans else "", back)
    return {
        "score": s,
        "feedback": "You recalled the main idea."
        if s >= 0.6
        else "Some of it is missing; compare with the answer.",
    }


HANDLERS = {
    "TopicSpecOut": topic,
    "ConceptBatch": concepts,
    "ConceptMerge": merge,
    "PathPlan": pedagogy,
    "QuizDraft": quiz_draft,
    "QuizGrades": quiz_grades,
    "ReviewGrade": review_grade,
}


def structured(schema_title: str | None, user_text: str) -> dict[str, Any] | None:
    fn = HANDLERS.get(schema_title or "")
    return fn(user_text) if fn else None
