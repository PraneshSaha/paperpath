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

FASTER_RCNN = "Faster R-CNN"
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
    # shape: a <shape> in the request wins; otherwise a request of one or two words names one method
    forced = re.search(r"<shape>([^<]*)</shape>", text)
    story = ("story" in forced.group(1)) if forced else len(q.split()) <= 2
    landmarks = chosen or (DETECTION_LANDMARKS if detection else [q])
    if story and detection:  # the story of Faster R-CNN: why it came, how, what fixed it
        subtopics = [
            "region proposal bottleneck",
            "region proposal networks",
            "multi-scale and mask extensions",
        ]
    elif detection:  # a map of detection: families of approaches
        subtopics = ["two-stage detectors", "feature pyramids", "instance segmentation"]
    else:
        subtopics = [f"{q} methods", f"{q} applications"]
    return {
        "shape": "story" if story else "map",
        "shape_reason": "names one method" if story else "names a field",
        "focus_method": (FASTER_RCNN if detection else landmarks[0]) if story else "",
        "title": (q[:1].upper() + q[1:])[:80],
        # "flaky" is kept so the scenario hook (registry._flaky_once) can see it in later steps
        "core_query": ("flaky " if "flaky" in q.lower() else "") + "region-based object detection"
        if detection
        else q,
        "aliases": ["two-stage detectors"] if detection else [],
        "subtopics": subtopics,
        "landmark_titles": landmarks,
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


def structured(schema_title: str | None, user_text: str) -> dict[str, Any] | None:
    fn = HANDLERS.get(schema_title or "")
    return fn(user_text) if fn else None


# ---- implementation exercises (M5) -----------------------------------------------------------------
# A deterministic three-level exercise on numpy (no torch download in CI). Level 2's first draft has a
# wrong expected value in one test, so validation fails once and the retry path runs every time.
_L1_SKEL = '''"""Level 1: the two small pieces a region-based detector is built from."""
import numpy as np


def iou(a, b):
    """Intersection over union of two boxes given as (x0, y0, x1, y1)."""
    # TODO: the intersection's area divided by the union's area; 0.0 when they don't overlap
    raise NotImplementedError


def smooth_l1(x, beta=1.0):
    """Elementwise smooth L1: 0.5 * x**2 / beta where |x| < beta, else |x| - 0.5 * beta."""
    # TODO: quadratic near zero, linear far away (bounded gradients for outliers)
    raise NotImplementedError
'''
_L1_SOL = '''"""Level 1: the two small pieces a region-based detector is built from."""
import numpy as np


def iou(a, b):
    """Intersection over union of two boxes given as (x0, y0, x1, y1)."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / union) if union > 0 else 0.0


def smooth_l1(x, beta=1.0):
    """Elementwise smooth L1: 0.5 * x**2 / beta where |x| < beta, else |x| - 0.5 * beta."""
    x = np.asarray(x, dtype=float)
    ax = np.abs(x)
    return np.where(ax < beta, 0.5 * x**2 / beta, ax - 0.5 * beta)
'''
_L1_TESTS = '''import numpy as np

from ops import iou, smooth_l1


def test_iou_identical_boxes():
    """A box overlaps itself completely: IoU 1."""
    assert iou((0, 0, 4, 4), (0, 0, 4, 4)) == 1.0, "identical boxes should give IoU 1"


def test_iou_disjoint_boxes():
    """Boxes that don't touch: IoU 0."""
    assert iou((0, 0, 1, 1), (2, 2, 3, 3)) == 0.0, "disjoint boxes should give IoU 0"


def test_iou_half_overlap():
    """Two 2x2 boxes sharing a 1x2 strip: 2 / (4 + 4 - 2)."""
    got = iou((0, 0, 2, 2), (1, 0, 3, 2))
    assert abs(got - 1 / 3) < 1e-9, f"expected 1/3, got {got}"


def test_smooth_l1_is_quadratic_near_zero():
    """Inside |x| < beta the loss is 0.5 x^2 / beta."""
    got = smooth_l1(np.array([0.5]), beta=1.0)
    assert np.allclose(got, [0.125]), f"expected 0.125, got {got}"


def test_smooth_l1_is_linear_far_away():
    """Outside it grows like |x| - beta/2, so an outlier's gradient stays bounded."""
    got = smooth_l1(np.array([-3.0, 3.0]), beta=1.0)
    assert np.allclose(got, [2.5, 2.5]), f"expected [2.5, 2.5], got {got}"


def test_smooth_l1_keeps_shape():
    """Elementwise: the output has the input's shape."""
    assert smooth_l1(np.zeros((2, 3))).shape == (2, 3), "output shape should match the input"
'''
_L2_SKEL = '''"""Level 2: RoI max pooling over a shared feature map."""
import numpy as np


def roi_pool(fmap, box, out=2, scale=1.0):
    """Max-pool the region `box` (x0, y0, x1, y1, in image pixels) of `fmap` (C, H, W) into (C, out, out).

    Project the box onto the map with `scale`, split it into an out x out grid, and take the max of
    each cell. Every cell covers at least one feature-map cell, however small the box.
    """
    # TODO: project, split into cells (never empty), max-pool each cell
    raise NotImplementedError
'''
_L2_SOL = '''"""Level 2: RoI max pooling over a shared feature map."""
import math

import numpy as np


def roi_pool(fmap, box, out=2, scale=1.0):
    """Max-pool the region `box` (x0, y0, x1, y1, in image pixels) of `fmap` (C, H, W) into (C, out, out).

    Project the box onto the map with `scale`, split it into an out x out grid, and take the max of
    each cell. Every cell covers at least one feature-map cell, however small the box.
    """
    c, h, w = fmap.shape
    x0, y0 = int(math.floor(box[0] * scale)), int(math.floor(box[1] * scale))
    x1, y1 = max(x0 + 1, int(math.ceil(box[2] * scale))), max(y0 + 1, int(math.ceil(box[3] * scale)))
    res = np.empty((c, out, out), dtype=fmap.dtype)
    for i in range(out):
        ya = y0 + (y1 - y0) * i // out
        yb = max(ya + 1, y0 + (y1 - y0) * (i + 1) // out)
        for j in range(out):
            xa = x0 + (x1 - x0) * j // out
            xb = max(xa + 1, x0 + (x1 - x0) * (j + 1) // out)
            res[:, i, j] = fmap[:, min(ya, h - 1):min(yb, h), min(xa, w - 1):min(xb, w)].max(axis=(1, 2))
    return res
'''
_L2_TESTS = '''import numpy as np

from roi import roi_pool


def fmap():
    return np.arange(2 * 4 * 4, dtype=float).reshape(2, 4, 4)


def test_output_shape():
    """Any box gives a fixed (C, out, out) feature."""
    assert roi_pool(fmap(), (0, 0, 4, 4), out=2).shape == (2, 2, 2), "expected shape (2, 2, 2)"


def test_whole_map_values():
    """The whole 4x4 map in a 2x2 grid: the max of each 2x2 quadrant."""
    got = roi_pool(fmap(), (0, 0, 4, 4), out=2)[0]
    assert np.array_equal(got, [[5, 7], [13, 15]]), f"expected [[5, 7], [13, 15]], got {got.tolist()}"


def test_tiny_box_has_no_empty_cells():
    """A box smaller than the grid still fills every cell (no -inf, no crash)."""
    got = roi_pool(fmap(), (1, 1, 2, 2), out=2)
    assert np.isfinite(got).all() and got[0].max() == 5, f"got {got[0].tolist()}"


def test_scale_projects_the_box():
    """With scale 0.5, an 8x8 image box covers the whole 4x4 map."""
    got = roi_pool(fmap(), (0, 0, 8, 8), out=2, scale=0.5)
    assert np.array_equal(got[1], [[21, 23], [29, 31]]), f"got {got[1].tolist()}"
'''
_L3_SKEL = '''"""Level 3: train a small classifier on the dataset subset you picked, logging to TensorBoard."""
import os
import time

import numpy as np

import paperpath_data


def log_scalar(writer, tag, value, step):
    from tensorboard.compat.proto.event_pb2 import Event
    from tensorboard.compat.proto.summary_pb2 import Summary

    writer.add_event(Event(wall_time=time.time(), step=step, summary=Summary(value=[Summary.Value(tag=tag, simple_value=float(value))])))


def main(steps=300, lr=0.5):
    """Logistic regression with gradient descent. Returns the final training accuracy."""
    from tensorboard.summary.writer.event_file_writer import EventFileWriter

    x, y = paperpath_data.load("train")
    writer = EventFileWriter(os.environ.get("TB_LOGDIR", "tb"))
    w, b = np.zeros(x.shape[1]), 0.0
    acc = 0.0
    for step in range(steps):
        # TODO: forward pass (sigmoid of x @ w + b), the cross-entropy gradient, the update;
        # log "loss/train" and "accuracy/train" every 10 steps
        raise NotImplementedError
    writer.flush()
    writer.close()
    return acc


if __name__ == "__main__":
    print("final accuracy", main())
'''
_L3_SOL = _L3_SKEL.replace(
    """        # TODO: forward pass (sigmoid of x @ w + b), the cross-entropy gradient, the update;
        # log "loss/train" and "accuracy/train" every 10 steps
        raise NotImplementedError""",
    """        p = 1 / (1 + np.exp(-(x @ w + b)))
        loss = -np.mean(y * np.log(p + 1e-9) + (1 - y) * np.log(1 - p + 1e-9))
        w -= lr * x.T @ (p - y) / len(y)
        b -= lr * float(np.mean(p - y))
        acc = float(np.mean((p > 0.5) == y))
        if step % 10 == 0:
            log_scalar(writer, "loss/train", loss, step)
            log_scalar(writer, "accuracy/train", acc, step)""",
)
_L3_TESTS = '''import glob
import os

import train


def test_reaches_the_sanity_threshold(tmp_path, monkeypatch):
    """A correct training loop separates the two classes: accuracy above 0.85 after 300 steps."""
    monkeypatch.setenv("TB_LOGDIR", str(tmp_path))
    acc = train.main(steps=300)
    assert acc > 0.85, f"expected accuracy > 0.85 on the subset, got {acc:.3f}"


def test_logs_to_tensorboard(tmp_path, monkeypatch):
    """The run writes TensorBoard event files."""
    monkeypatch.setenv("TB_LOGDIR", str(tmp_path))
    train.main(steps=20)
    assert glob.glob(os.path.join(str(tmp_path), "events.out.tfevents.*")), "no TensorBoard event file was written"
'''

_IMPL_LEVEL = re.compile(r"Write level (\d)")


def impl_level(text: str) -> dict[str, Any]:
    m = _IMPL_LEVEL.search(text)
    level = int(m.group(1)) if m else 1
    retry = "why your previous attempt failed validation" in text
    if level == 1:
        return {
            "title": "IoU and smooth L1",
            "spec_md": "Implement `iou` and `smooth_l1` in `ops.py`, the two measures every region-based "
            "detector trains with: overlap decides which proposals are positives, and smooth L1 regresses "
            "the box offsets (§3). Don't use a library IoU.",
            "checklist": [
                "intersection width and height, clipped at 0",
                "union = both areas minus the intersection",
                "smooth L1: quadratic below beta",
                "smooth L1: linear above beta, elementwise",
            ],
            "from_paper": "Boxes are regressed with a smooth L1 loss, which is linear for large errors and quadratic near zero.",
            "from_page": 3,
            "files": [{"path": "ops.py", "content": _L1_SKEL}],
            "tests": [{"path": "tests/test_ops.py", "content": _L1_TESTS}],
            "solution": [{"path": "ops.py", "content": _L1_SOL}],
            "requirements": ["numpy==2.5.5"],
            "threshold": "",
            "dataset": None,
        }
    if level == 2:
        tests = (
            _L2_TESTS
            if retry
            else _L2_TESTS.replace('[[5, 7], [13, 15]]), f"expected', '[[5, 7], [13, 14]]), f"expected')
        )
        return {
            "title": "RoI max pooling",
            "spec_md": "Implement `roi_pool` in `roi.py`: project a box onto the shared feature map, split it "
            "into an out x out grid and max-pool each cell, so every region gives a fixed-size feature (§2). "
            "Small boxes must not produce empty cells.",
            "checklist": [
                "project the box with `scale` (floor the start, ceil the end)",
                "split rows and columns into `out` cells",
                "make every cell at least one feature-map cell",
                "max over each cell, per channel",
            ],
            "from_paper": "GridPool divides every region of interest into a 7 by 7 grid and max-pools the shared feature map inside each cell.",
            "from_page": 2,
            "files": [{"path": "roi.py", "content": _L2_SKEL}],
            "tests": [{"path": "tests/test_roi.py", "content": tests}],
            "solution": [{"path": "roi.py", "content": _L2_SOL}],
            "requirements": ["numpy==2.5.5"],
            "threshold": "",
            "dataset": None,
        }
    return {
        "title": "Train on a subset",
        "spec_md": "Finish the training loop in `train.py` and train on the subset you picked. It logs loss and "
        "accuracy to TensorBoard; the test trains for 300 steps and checks the sanity threshold.",
        "checklist": [
            "sigmoid of x @ w + b",
            "cross-entropy loss",
            "gradient step for w and b",
            "log every 10 steps",
        ],
        "from_paper": "The detector is trained end to end with a multi-task loss.",
        "from_page": 3,
        "files": [{"path": "train.py", "content": _L3_SKEL}],
        "tests": [{"path": "tests/test_train.py", "content": _L3_TESTS}],
        "solution": [{"path": "train.py", "content": _L3_SOL}],
        "requirements": ["numpy==2.5.5", "tensorboard==2.21.0"],
        "threshold": "training accuracy above 0.85 after 300 steps",
        "dataset": {
            "name": "Two blobs (synthetic)",
            "adapter": "synthetic",
            "reported_in": "dev fixture",
            "suggested_samples": 400,
        },
    }


def impl_hint(text: str) -> dict[str, Any]:
    m = re.search(r"Explain why the test `([A-Za-z0-9_]+)` fails", text)
    if m:
        return {
            "text": f"`{m.group(1)}` compares your result with a value worked out by hand. Read its assertion "
            "message: it says what it expected and what your code returned. Re-read the spec's step "
            "that this test is about, and check the edge it names.",
            "points_at": "",
            "snippet": "",
        }
    hm = re.search(r"Give hint (\d) of 3", text)
    n = int(hm.group(1)) if hm else 1
    if n == 1:
        return {
            "text": "Think about what the paper's operation guarantees: a fixed-size output whatever the input "
            "size. Every step in the checklist serves that.",
            "points_at": "",
            "snippet": "",
        }
    if n == 2:
        return {
            "text": "Look at where you compute the cell boundaries: a cell can end up empty when the region is "
            "small, and the max of an empty slice fails.",
            "points_at": "the first TODO",
            "snippet": "",
        }
    return {
        "text": "Make each cell at least one element wide:",
        "points_at": "the first TODO",
        "snippet": "end = max(start + 1, end)",
    }


# ---- open problems and the Socratic stage (M6) ------------------------------------------------------
_OP_BANK = [
    (
        "small",
        "Small objects are still detected far less reliably than large ones.",
        "Each downsampling step throws away the fine detail a small object is made of, and feature pyramids only partly restore it.",
    ),
    (
        "domain",
        "Detectors lose much of their accuracy under domain shift (new cameras, weather, styles).",
        "Training sets cover few conditions, and boxes for a new domain are costly to label.",
    ),
    (
        "real-time",
        "Accurate detection in real time on small devices is unsolved.",
        "The best detectors spend most of their compute on dense features and many proposals.",
    ),
    (
        "rare",
        "Rare (long-tail) classes are missed or confused with common ones.",
        "A handful of examples per class can't shape good features, and the loss is dominated by frequent classes.",
    ),
    (
        "open-vocabulary",
        "Detecting classes never labelled in training (open vocabulary) is still weak.",
        "Region features and language embeddings are aligned only loosely, so new classes are recalled poorly.",
    ),
]


def open_problems(text: str) -> dict[str, Any]:
    """Four sourced problems, citing the given keys: frontier papers attack them, surveys state them."""
    keys = re.findall(r'note="(P\d+): (\w+) paper', text)
    srcs = [k for k, kind in keys if kind != "frontier"] or [k for k, _ in keys] or ["P1"]
    front = [k for k, kind in keys if kind == "frontier"]
    out = []
    for i, (_tag, st, why) in enumerate(_OP_BANK[:4]):
        out.append({"statement": st, "why_hard": why, "sources": [srcs[i % len(srcs)]],
                    "attacked_by": front[i % len(front): i % len(front) + 1] if front else []})  # fmt: skip
    return {"problems": out}


_TOUCH = {1: ("small", "tiny", "resolution"), 2: ("domain", "shift", "weather", "camera"),
          3: ("real-time", "real time", "phone", "edge", "fast", "speed"), 4: ("rare", "long-tail", "long tail", "few examples")}  # fmt: skip


def socratic_assessment(text: str) -> dict[str, Any]:
    learner = " ".join(re.findall(r"^Learner: (.*)$", text, re.M)).lower()
    touched = [n for n, words in _TOUCH.items() if any(w in learner for w in words)]
    cov = min(5, 1 + len(touched))
    depth = 4 if "because" in learner else 2
    ev = 3 if any(w in learner for w in ("fpn", "pyramid", "paper", "faster r-cnn", "yolo")) else 2
    cal = 4 if any(w in learner for w in ("not sure", "don't know", "i think", "probably")) else 3
    mis = ["Treats small-object detection as solved by feature pyramids."] if "solved" in learner else []
    return {
        "coverage": {"score": cov, "why": f"You found {len(touched)} of the 4 sourced problems."},
        "depth": {"score": depth, "why": "You explained causes." if depth > 2 else "You named problems more than you explained them."},
        "evidence": {"score": ev, "why": "You used the path's papers." if ev > 2 else "Few claims leaned on the papers you read."},
        "calibration": {"score": cal, "why": "You said where you were unsure." if cal > 3 else "Confident throughout, even on thin evidence."},
        "originality": {"score": 2, "why": "Mostly the expected problems."},
        "verdict": f"A {'solid' if cov >= 3 else 'partial'} map of what is open. Read the sourced list next, starting with the ones you missed.",
        "misconceptions": mis, "missed": [n for n in _TOUCH if n not in touched],
    }  # fmt: skip


def socratic_turn(instructions: str, user: str) -> str:
    """The dev opponent: one challenge per turn, a wrap-up on the closing turn."""
    m = re.search(r"This is (?:the last turn \()?turn (\d+)|\((\d+) of at most", instructions)
    n = int(next(g for g in (m.groups() if m else ()) if g) if m else 1)
    if "This is the last turn" in instructions:
        return ("**Wrapping up.** You argued the small-object problem well and tied it to downsampling. "
                "Think more about what changes when the test data looks nothing like the training data. "
                "The assessment and the sourced list come next.")  # fmt: skip
    qs = [
        "You say small objects are hard. *Feature pyramid networks* add high-resolution features with semantics from above. What does that **not** fix?",
        "Suppose the detector is retrained on a new camera with only 50 labelled images. Which of your problems gets worse, and why?",
        "*Faster R-CNN* made proposals nearly free. So where does the time still go on a phone, and is that an open problem or an engineering one?",
        "Which of the problems you named would you bet is solved in five years, and which not? What evidence from the path decides it?",
        "If a class has three training examples, what exactly goes wrong in the classifier head? Is more data the only fix?",
        "You haven't said anything about classes never seen in training. Is that a different problem from rare classes?",
        "Pick your weakest claim so far. What would convince you it's wrong?",
    ]  # fmt: skip
    return f"**Turn {n}.** " + qs[(n - 1) % len(qs)]


def web_scout(text: str) -> dict[str, Any]:
    """The web step's scripted finds: three papers the synthetic world has, and one that exists nowhere
    (so the build log shows a ✗ for a web find with no matching record)."""
    if not re.search(r"detect|r-cnn|rcnn", text, re.I):
        return {"papers": [], "note": "Dev web search: nothing for this topic."}
    return {
        "papers": [
            {
                "title": "Focal loss for dense object detection",
                "year": 2017,
                "why": "on most detection reading lists",
                "source_url": "https://example.org/reading-list",
            },
            {
                "title": "Cascade R-CNN: Delving into high quality object detection",
                "year": 2018,
                "why": "recommended for box quality",
                "source_url": "https://example.org/syllabus",
            },
            {
                "title": "Object detection in 20 years: A survey",
                "year": 2019,
                "why": "the survey courses assign",
                "source_url": "https://example.org/syllabus",
            },
            {
                "title": "A field guide to imaginary detectors",
                "year": 2024,
                "why": "a scripted miss",
                "source_url": "https://example.org/blog",
            },
        ],
        "note": "Dev web search: two reading lists and a syllabus.",
    }


def survey_check(text: str) -> dict[str, Any]:
    """Primary when the abstract proposes its own method; in depth when the survey teaches (teaching wording
    or 40+ pages); otherwise a survey that lists papers."""
    checks = []
    for block in re.findall(r"<survey n=(\d+)>(.*?)</survey>", text, re.S):
        n, body = int(block[0]), block[1]
        pages = re.search(r"(\d+) pages", body)
        if re.search(r"\b(?:we|and) (?:propose|introduce|present a new)\b|\bproposes\b", body, re.I):
            kind, why = "primary", "proposes its own method"
        elif re.search(r"first principles|tutorial|unified perspective", body, re.I) or (
            pages and int(pages.group(1)) >= 40
        ):
            kind, why = "in_depth", "teaches from first principles"
        else:
            kind, why = "list", "a list of papers"
        checks.append({"paper": n, "kind": kind, "reason": why})
    return {"checks": checks}


_STOP = set(
    [
        "does",
        "do",
        "did",
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "than",
        "then",
        "they",
        "them",
        "their",
        "what",
        "when",
        "where",
        "which",
        "while",
        "still",
        "have",
        "has",
        "been",
        "were",
        "will",
        "would",
        "could",
        "should",
        "about",
        "over",
        "under",
        "more",
        "most",
        "less",
        "only",
        "also",
        "after",
        "before",
        "between",
        "each",
        "every",
        "other",
        "some",
        "such",
        "these",
        "those",
        "there",
        "here",
        "your",
        "yours",
        "paper",
        "papers",
        "abstract",
    ]
)


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z-]{3,}", t.lower()) if w not in _STOP}


def answer_screen(text: str) -> dict[str, Any]:
    """Find answers (M12): word overlap with the question decides; the evidence is the abstract's sentence that
    overlaps most, copied as given. A paper without an abstract is at most related, with no evidence."""
    m = re.search(r"<question>(.*?)</question>", text, re.S)
    q = _words(m.group(1) if m else "")
    checks = []
    for n, body in re.findall(r"<paper n=(\d+)>(.*?)</paper>", text, re.S):
        head, _, abstract = body.strip().partition("\n")
        abstract = abstract.strip()
        if not abstract or abstract == "(no abstract)":
            hit = q & _words(head)
            checks.append({"paper": int(n), "likely": "related" if hit else "unlikely",
                           "why": "Title only: " + ", ".join(sorted(hit)[:3]) if hit else "No abstract to go on",
                           "evidence": ""})  # fmt: skip
            continue
        sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", abstract) if x.strip()]
        best = max(sents, key=lambda x: len(q & _words(x)))
        hit = q & _words(abstract)
        likely = "may_answer" if len(q & _words(best)) >= 3 else "related" if hit else "unlikely"
        why = ("Its abstract talks about " + ", ".join(sorted(hit)[:4])) if hit else "A different problem"
        checks.append({"paper": int(n), "likely": likely, "why": why, "evidence": best if hit else ""})
    return {"checks": checks}


def pass_score(text: str) -> dict[str, Any]:
    """Pass scores (M14): an answer's score grows with the words it shares with the passages. Right points
    quote the passages as given (real quotes), except answer 2's, which is made up (so "no page" shows); wrong
    and missing points name a passage with no quote. Own answers get no score."""
    passages = re.findall(r'<passage n="(\d+)" page="(\d+)"[^>]*>\s*(.*?)\s*</passage>', text, re.S)
    words = _words(" ".join(t for _, _, t in passages))
    qs = re.findall(
        r'<passage note="question (\d+) · kind (\w+)">(.*?)</passage>\s*<question note="the learner\'s answer to \d+">(.*?)</question>',
        text,
        re.S,
    )
    out = []
    for i, (n, kind, _q, ans) in enumerate(qs):
        pn = passages[i % len(passages)] if passages else None
        ref = int(pn[0]) if pn else 0
        if kind == "own":
            out.append(
                {
                    "n": int(n),
                    "score": None,
                    "missing": [{"text": "Say what the paper's results suggest about it.", "passage": ref}],
                }
            )
            continue
        ans = "" if ans.strip() == "(not answered)" else ans
        hit = len(_words(ans) & words)
        score = 0 if not ans.strip() else min(4, 1 + hit // 4)
        quote = " ".join(pn[2].split()[:8]) if pn else ""
        if n == "2":
            quote = "a sentence this paper never wrote at all"
        item: dict[str, Any] = {"n": int(n), "score": score, "right": [], "wrong": [], "missing": []}
        if ans.strip():
            item["right"].append(
                {"text": "You name the problem the paper sets out to solve.", "passage": ref, "quote": quote}
            )
        if score < 4:
            item["wrong"].append(
                {"text": "The cost you describe isn't the one the paper measures.", "passage": ref}
            )
            item["missing"].append({"text": "What the paper compares against.", "passage": ref})
        out.append(item)
    return {
        "questions": out,
        "pass_missing": [
            {
                "text": "How the results change with region size.",
                "passage": int(passages[0][0]) if passages else 0,
            }
        ],
    }


def mechanism_suggest(text: str) -> dict[str, Any]:
    """Pass 4 suggestions (M16): three candidates. The first two quote their passage as given (real quotes on
    whatever paper is open), the third's quote is made up (so "no page" shows). Each builds on the answers
    given, the pass 3 ablate answer first, plus one unknown key that the server drops."""
    passages = re.findall(r'<passage n="(\d+)" page="(\d+)"[^>]*>\s*(.*?)\s*</passage>', text, re.S)
    keys = re.findall(r'<question note="the learner\'s answer, key ([^"]+)">', text)
    ablate = [k for k in keys if k == "p3.ablate"]
    p2 = [k for k in keys if k.startswith("p2.")]

    def quote(i: int) -> tuple[int, str]:
        if not passages:
            return 0, ""
        n, _page, body = passages[i % len(passages)]
        return int(n), " ".join(body.split()[:8])

    names = [
        (
            "The core loss, on toy data",
            "The objective the paper trains with, written from scratch and checked on synthetic data.",
        ),
        (
            "One component removed",
            "The same model with the component your pass 3 answer names taken out, compared with the full one.",
        ),
        ("Prediction horizon", "How far ahead the model predicts, varied on a toy sequence task."),
    ]
    out = []
    for i, (name, what) in enumerate(names):
        n, q = quote(i)
        if i == 2:
            q = "a sentence this paper never wrote at all"
        from_keys = (ablate if i == 1 else p2[:1]) + (["p9.bogus"] if i == 0 else [])
        out.append(
            {
                "name": name,
                "what": what,
                "why": "It is the idea the paper's main result rests on, and your answers already point at it.",
                "from_keys": from_keys,
                "experiment": {
                    "data": "Synthetic sequences: two sines with a hidden frequency (2,000 x 256 steps)",
                    "setup": "Build the smallest version in one notebook. Vary one setting and probe what the representation keeps.",
                    "hours": 2 + i,
                },
                "done_when": "The loss falls below its chance level and the probe beats a random encoder by 20 points.",
                "passage": n,
                "quote": q,
            }
        )
    return {"candidates": out}


_DIMS = [
    ("Input representation", "What raw inputs become the model's representation, and through what encoder?"),
    ("What is predicted", "What exactly does the model output or predict?"),
    ("Training objective", "What loss is used, and what stops it from collapsing or cheating?"),
    ("Data", "What data is it trained on, how much, and how mixed?"),
    ("Generalization", "What happens on unseen settings, and how is it measured?"),
    ("Efficiency", "What runs at training time versus inference, and how fast?"),
    ("Failure modes", "Where does it fail, and does the paper say why?"),
]


def pass_dimensions(text: str) -> dict[str, Any]:
    """Five dimensions, skipping any name the learner already has (listed in <existing>)."""
    have = (
        {
            n.strip().lower()
            for n in re.findall(r"^- (.+)$", text.split("<existing>")[-1].split("</existing>")[0], re.M)
        }
        if "<existing>" in text
        else set()
    )
    out = [{"name": n, "question": q} for n, q in _DIMS if n.lower() not in have][:5]
    return {"dimensions": out if len(out) >= 3 else [{"name": n, "question": q} for n, q in _DIMS[-3:]]}


HANDLERS = {
    "PassScore": pass_score,
    "MechanismCandidates": mechanism_suggest,
    "PassDimensionsOut": pass_dimensions,
    "SurveyChecks": survey_check,
    "AnswerScreen": answer_screen,
    "WebScoutOut": web_scout,
    "TopicSpecOut": topic,
    "ConceptBatch": concepts,
    "ConceptMerge": merge,
    "PathPlan": pedagogy,
    "QuizDraft": quiz_draft,
    "QuizGrades": quiz_grades,
    "ReviewGrade": review_grade,
    "ImplLevelOut": impl_level,
    "ImplHintOut": impl_hint,
    "OpenProblemsOut": open_problems,
    "SocraticAssessment": socratic_assessment,
}


RESEARCH_MARKER = "a research agent in a PaperPath discussion"
SUMMARY_MARKER = "You summarise a research discussion"
FINDING_MARKER = "You draft a short finding"


def research_turn(instructions: str, user: str, journal: str | None) -> str:
    """The dev research agent (M10): names itself and the previous speaker, so a test can read the order.
    `journal` is what its journal tool returned, when it called it."""
    name = (re.search(r"You are (.+?), a research agent", instructions) or [None, "Agent"])[1]
    speakers = re.findall(r'<turn speaker="([^"]+)">', user)
    prev = next((s for s in reversed(speakers) if s != "PaperPath"), "nobody")
    if "Nobody has spoken yet: you open it" in instructions:  # a Look back's opening question
        n = len(re.findall(r"^- \d{4}-\d\d-\d\d", user, re.M))  # dated entry lines, not paper lines
        return (f"**{name}** (opening): you wrote {n} entr{'y' if n == 1 else 'ies'} in this range. What did you set out "
                "to do, and did the runs answer it?")  # fmt: skip
    m = re.search(r"This is round (\d+) of (\d+)", instructions)
    head = f"**{name}** (round {m[1]}, after {prev})" if m else f"**{name}** (after {prev})"
    body = [f"{head}: the weakest point is the single seed; run it three times before trusting the number."]
    if journal is not None:
        n = len(re.findall(r"^- ", journal, re.M))
        body.append(f"I checked the journal: {n} entr{'y' if n == 1 else 'ies'} in range.")
    if "slowly" in user.lower():
        body.append(" ".join(["Still thinking."] * 30))
    return " ".join(body)


def discussion_summary(instructions: str, user: str) -> str:
    speakers = sorted(set(re.findall(r'<turn speaker="([^"]+)">', user)) - {"PaperPath"})
    if "What I set out to do" in instructions:
        return ("## What I set out to do\n- Test a smaller pooling grid.\n\n## What the runs showed\n"
                "- One run, one seed: not enough yet.\n\n## What's next\n- Three seeds of the 4x4 grid.")  # fmt: skip
    return (f"## Decisions\n- Run three seeds first (agreed by {', '.join(speakers) or 'nobody'}).\n\n"
            "## Open questions\n- Is 4x4 enough for small objects?\n\n"
            "## Next experiments\n- 4x4 vs 7x7, three seeds each: a gap over 1 mAP changes the plan.")  # fmt: skip


def finding_draft(user: str) -> str:
    """'Draft from this run' (M11-3): names the run's metrics, never a verdict."""
    m = re.search(r"^Metrics: (.+)$", user, re.M)
    st = re.search(r"^Run \S+: (\w+)", user, re.M)
    if st and st[1] != "succeeded":
        return f"The run {st[1].replace('_', ' ')}, so it says nothing about the questions yet. Next: fix it and run again."
    nums = m[1] if m else "no metrics"
    return (f"One run reported {nums}. That is a single seed, so it can't separate a real effect from noise yet. "
            "Next: run three seeds and compare.")  # fmt: skip
