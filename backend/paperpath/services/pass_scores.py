"""A score with every pass review (docs/phases/M14.md §14.1–14.3).

One score is one grading of one pass's answers (pass 2 per path): 0–4 per scored answer against fixed
anchors, the pass out of 10 worked out here, and up to three right / wrong / missing points per answer. The
grader (`pass_score`, role `grader`, no tools) gets passages retrieved in code, so every quote is checked
against exactly what it saw (`answers.verified_span`). Wrong and missing points carry a page only: a quote
there would be the answer word for word.

A score reads the answers only, never a conversation. `answers_hash` decides reuse and stale: the same
answers are never scored twice, so a change in the number means the answers changed.

Scores run as tasks of their own (not the job queue), one per (paper, pass, path) at a time; "Discuss this
pass" waits for one before the review starts (services/qa.py). Changes publish `passes.changed`
{paper_id, pass_no, score_id, status}.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

log = logging.getLogger(__name__)

TIMEOUT_S = 120.0
MAX_POINTS = 3
PASSAGES_PER_QUESTION = 3
MAX_PASSAGES = 12
MAX_PASSAGE_CHARS = 16_000
PASSAGE_CHARS = 1_600
POINT_CHARS = 400
ANSWER_CHARS = 4_000
SCORED_KINDS = ("paper", "judgement")
NOT_ANSWERED = "(not answered)"
NOTHING_OWN = "Nothing here is your own yet: add your reason to get a score."
ANCHORS = {
    "paper": ("not answered", "mostly wrong", "partly right", "right, with a gap", "right and complete"),
    "judgement": (
        "not answered",
        "no reason given",
        "vague reasoning",
        "reasoned, with a gap",
        "well argued",
    ),
}


class ScoreError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---- the rules (pure) ---------------------------------------------------------------------------------
def answers_hash(pass_no: int, path_id: str | None, items: list[dict[str, Any]]) -> str:
    """Over the pass, its path and every (key, question, answer): adding, renaming, reordering or removing a
    dimension changes it, as does any edit to an answer. An answer from a suggestion (M16 §16.1.9) adds its
    flag and the split between the suggested text and the learner's, only when set, so a score with no
    suggestion keeps its hash."""

    def one(i: dict[str, Any]) -> list[Any]:
        row: list[Any] = [i["key"], i["question"], (i["answer"] or "").strip()]
        if i.get("from_suggestion"):
            row.append("from_suggestion")
        if i.get("suggested"):
            row += ["suggested", i["suggested"], i.get("added") or ""]
        return row

    body = [pass_no, path_id or "", [one(i) for i in items]]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()[:32]


def overall(scores: list[int]) -> float | None:
    """10 × mean / 4, rounded half-up to one decimal; None with nothing scored."""
    if not scores:
        return None
    v = Decimal(10 * sum(scores)) / Decimal(4 * len(scores))
    return float(v.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


COPY_WORDS = 6  # a run of this many words of the paper, in a wrong or missing point, is the paper's wording
LEFT_WORDS = 5  # a cut point needs this many words of its own left, or it becomes "look at p. N"
_PASSAGE_REF = re.compile(r"\b(?:see\s+)?passages?\s+(\d+(?:\s*(?:,|and|&|or)\s*\d+)*)", re.I)
_WORD = re.compile(r"\S+")


def _pages(pages: list[int]) -> str:
    """1-based pages as the learner reads them: "p. 2", "pp. 1–2", "pp. 1, 3"."""
    ps = sorted(set(pages))
    if len(ps) == 1:
        return f"p. {ps[0]}"
    if ps == list(range(ps[0], ps[-1] + 1)):
        return f"pp. {ps[0]}–{ps[-1]}"
    return "pp. " + ", ".join(str(x) for x in ps)


def _unpassage(text: str, passages: dict[int, dict[str, Any]]) -> tuple[str, int | None]:
    """The learner never sees the numbered passages: "see passage 2" / "passages 1 and 3" become the pages
    they come from ("see p. 3", "pp. 1–2"); an unknown number becomes "the paper". Also the first page named
    this way (0-based), for a point that named no passage itself."""
    first: list[int] = []

    def sub(m: re.Match[str]) -> str:
        ns = [int(x) for x in re.findall(r"\d+", m.group(1))]
        pages = [passages[n]["page0"] + 1 for n in ns if n in passages]
        if pages and not first:
            first.append(pages[0] - 1)
        lead = "see " if m.group(0).lower().startswith("see") else ""
        return lead + (_pages(pages) if pages else "the paper")

    return _PASSAGE_REF.sub(sub, text), (first[0] if first else None)


def _copied_runs(text: str, sources: list[str], keep: str) -> tuple[list[tuple[int, int]], str | None]:
    """Word ranges of `text` that reproduce COPY_WORDS or more words in a row of a source, merged; and the
    source the longest run came from. Wording the learner wrote (`keep`: their answer) isn't a copy: a point
    may quote the learner back."""
    from paperpath.services.answers import fold

    words = [m.group(0) for m in _WORD.finditer(text)]
    folded = [fold(w)[0] for w in words]
    n = COPY_WORDS
    mine = fold(keep)[0].split() if keep else []
    kept = {" ".join(mine[i : i + n]) for i in range(len(mine) - n + 1)}
    hit = [False] * len(words)
    best: tuple[int, str | None] = (0, None)
    for src in sources:
        if not src:
            continue
        sw = fold(src)[0].split()
        grams = {" ".join(sw[i : i + n]) for i in range(len(sw) - n + 1)} - kept
        count = 0
        for i in range(len(words) - n + 1):
            if " ".join(folded[i : i + n]) in grams:
                for j in range(i, i + n):
                    count += not hit[j]
                    hit[j] = True
        if count > best[0]:
            best = (count, src)
    runs: list[tuple[int, int]] = []
    i = 0
    while i < len(hit):
        if hit[i]:
            j = i
            while j < len(hit) and hit[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs, best[1]


def _cut(text: str, runs: list[tuple[int, int]]) -> str:
    """`text` with each copied run replaced by "…", the point's own words kept."""
    words = [m.group(0) for m in _WORD.finditer(text)]
    out: list[str] = []
    i = 0
    for a, b in runs:
        out.extend(words[i:a])
        if not out or out[-1] != "…":
            out.append("…")
        i = b
    out.extend(words[i:])
    return re.sub(r"\s+([,.;:!?])", r"\1", " ".join(out))


def _own_words(text: str) -> int:
    return len([w for w in re.findall(r"[A-Za-z0-9]+", text) if len(w) > 1 or w.isdigit()])


def _pastes(text: str, sources: list[str]) -> bool:
    """Whether a point's text reproduces COPY_WORDS or more words in a row of any source."""
    return bool(_copied_runs(text, sources, "")[0])


def _point(
    p: Any, side: str, passages: dict[int, dict[str, Any]], all_text: list[str], answer: str = ""
) -> dict[str, Any] | None:
    """One point as stored: {text, page?, span?, trimmed?}.

    Passage numbers in the text become pages (the learner never sees passages). A right point keeps the
    paper's own span, and its page, only when its quote is found in the passage it names (a made-up quote
    loses its page; the point stays). Wrong and missing points never carry words from the paper: a copied run
    becomes "…" and the point's own reasoning stays; only a point with nothing of its own left is cut back to
    where to look. They keep a page: the passage they name, else one they cite, else where the copied words
    came from."""
    from paperpath.services.paper_passages import quote_span

    raw = " ".join(str(getattr(p, "text", "") or "").split())[:POINT_CHARS]
    if not raw:
        return None
    text, cited = _unpassage(raw, passages)
    src = passages.get(int(getattr(p, "passage", 0) or 0))
    quote = str(getattr(p, "quote", "") or "")
    out: dict[str, Any] = {"text": text}
    if side == "right":
        span = quote_span(quote, src)
        if span and src:
            out["span"] = span
            out["page"] = src["page0"]
        return out
    page = src["page0"] if src else cited
    runs, origin = _copied_runs(text, [*all_text, quote], answer)
    if page is None and origin is not None:
        page = next((x["page0"] for x in passages.values() if x["text"] == origin), None)
    if runs:
        cut = _cut(text, runs)
        out["trimmed"] = True
        if _own_words(cut.replace("…", "")) >= LEFT_WORDS:
            out["text"] = cut
        else:
            where = f"p. {page + 1}" if page is not None else "the paper"
            out["text"] = (
                f"Look again at {where}: this answer doesn't match what the paper says there."
                if side == "wrong"
                else f"Look at {where} for what this answer leaves out."
            )
    if page is not None:
        out["page"] = page
    return out


def apply(output: Any, items: list[dict[str, Any]], passages: list[dict[str, Any]]) -> dict[str, Any]:
    """The grader's output → the stored result. Unknown or repeated numbers are ignored, points beyond three
    dropped; an empty scored answer counts 0 whatever the grader said; a scored, answered question the grader
    skipped fails the score (ScoreError)."""
    by_n = {int(x["n"]): x for x in passages}
    all_text = [x["text"] for x in passages]
    got: dict[int, Any] = {}
    for q in list(getattr(output, "questions", []) or []):
        n = int(getattr(q, "n", 0) or 0)
        if 1 <= n <= len(items) and n not in got:
            got[n] = q
    out_q: list[dict[str, Any]] = []
    scores: list[int] = []
    for n, it in enumerate(items, 1):
        q = got.get(n)
        answered = bool((it["answer"] or "").strip())
        scored = it["kind"] in SCORED_KINDS
        entry: dict[str, Any] = {"n": n, "key": it["key"], "question": it["question"], "kind": it["kind"],
                                 "answered": answered, "score": None, "right": [], "wrong": [], "missing": []}  # fmt: skip
        if it.get("from_suggestion"):
            entry["from_suggestion"] = True  # "not scored · from a suggestion" (M16)
        if scored:
            if not answered:
                entry["score"] = 0
            elif q is None or getattr(q, "score", None) is None:
                raise ScoreError(f"The grader skipped answer {n}. Try again.", 502)
            else:
                entry["score"] = max(0, min(4, int(q.score)))
            scores.append(entry["score"])
        if q is not None:
            sides = ("right", "wrong", "missing") if scored else ("missing",)
            for side in sides:
                if side == "right" and not answered:
                    continue
                pts = [
                    _point(p, side, by_n, all_text, it["answer"] or "")
                    for p in list(getattr(q, side, []) or [])
                ]
                entry[side] = [p for p in pts if p][: (MAX_POINTS if scored else 1)]
        out_q.append(entry)
    pass_missing = [
        p
        for p in (
            _point(x, "missing", by_n, all_text) for x in list(getattr(output, "pass_missing", []) or [])
        )
        if p
    ][:MAX_POINTS]
    return {
        "questions": out_q,
        "pass_missing": pass_missing,
        "overall": overall(scores),
        "answered": sum(1 for q in out_q if q["answered"]),
        "scored": len(scores),
        "total": len(out_q),
    }


# ---- the rows -----------------------------------------------------------------------------------------
def _row(c: sqlite3.Connection, score_id: str) -> sqlite3.Row | None:
    r: sqlite3.Row | None = c.execute("SELECT * FROM pass_scores WHERE id = ?", (score_id,)).fetchone()
    return r


def latest(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> sqlite3.Row | None:
    r: sqlite3.Row | None = c.execute(
        "SELECT * FROM pass_scores WHERE paper_id = ? AND pass_no = ? AND ifnull(path_id, '') = ? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (paper_id, pass_no, path_id or ""),
    ).fetchone()
    return r


def _review(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> dict[str, Any]:
    from paperpath.services import passes

    try:
        return passes.pass_review(c, paper_id, pass_no, path_id)
    except passes.PassError as e:
        raise ScoreError(str(e), e.status) from None


def current_hash(
    c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None
) -> tuple[str, str | None]:
    r = _review(c, paper_id, pass_no, path_id)
    return answers_hash(pass_no, r["path_id"], r["items"]), r["path_id"]


def latest_done(
    c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None
) -> sqlite3.Row | None:
    r: sqlite3.Row | None = c.execute(
        "SELECT * FROM pass_scores WHERE paper_id = ? AND pass_no = ? AND ifnull(path_id, '') = ? "
        "AND status = 'done' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (paper_id, pass_no, path_id or ""),
    ).fetchone()
    return r


def summary(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> dict[str, Any] | None:
    """The pass's score in brief, or None: the latest row's id and status (running, done, failed) beside the
    number and stale state of the latest *done* row (M14 §14.6), so a running or failed re-score keeps the
    last number on the badges. `overall` is None until a score is done."""
    h, pid = current_hash(c, paper_id, pass_no, path_id)
    r = latest(c, paper_id, pass_no, pid)
    if r is None:
        return None
    done = r if r["status"] == "done" else latest_done(c, paper_id, pass_no, pid)
    return {
        "score_id": r["id"],
        "status": r["status"],
        "overall": done["overall"] if done is not None else None,
        "stale": done is not None and done["answers_hash"] != h,
    }


TREND_POINTS = 5


def _keys(row: sqlite3.Row) -> list[str]:
    res = json.loads(row["result_json"] or "{}")
    return [str(q["key"]) for q in (res.get("questions") or res.get("items") or [])]


def trend(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> list[dict[str, Any]]:
    """The pass's last five done scores, oldest first, ending at the latest done one (M14 §14.6). Answers
    scored twice (A → B → A) appear once, as their newest score. `break` marks a point whose set of question
    keys differs from the point before it (a dimension added or removed; a rename or reorder isn't one)."""
    seen: set[str] = set()
    rows: list[sqlite3.Row] = []
    for r in c.execute(
        "SELECT * FROM pass_scores WHERE paper_id = ? AND pass_no = ? AND ifnull(path_id, '') = ? "
        "AND status = 'done' AND overall IS NOT NULL ORDER BY created_at DESC, rowid DESC",
        (paper_id, pass_no, path_id or ""),
    ):
        if r["answers_hash"] in seen:
            continue
        seen.add(r["answers_hash"])
        rows.append(r)
        if len(rows) == TREND_POINTS:
            break
    out: list[dict[str, Any]] = []
    prev: set[str] | None = None
    for r in reversed(rows):
        keys = set(_keys(r))
        out.append(
            {
                "score_id": r["id"],
                "overall": r["overall"],
                "created_at": r["created_at"],
                "break": prev is not None and keys != prev,
            }
        )
        prev = keys
    return out


def summaries(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> dict[str, Any]:
    """{"1": summary, …} for the passes that have a score (pass 2 for its path)."""
    out: dict[str, Any] = {}
    for n in (1, 2, 3, 4, 5):
        try:
            s = summary(c, paper_id, n, path_id)
        except ScoreError:
            s = None
        if s is not None:
            out[str(n)] = s
    return out


def readable(c: sqlite3.Connection, paper_id: int) -> dict[str, Any]:
    """The paper's current file, if answers can be checked against it; else ScoreError with the reason."""
    from paperpath.services import paper_passages

    try:
        return paper_passages.readable(c, paper_id)
    except paper_passages.Unreadable as e:
        raise ScoreError(str(e)) from None


def grader_reason(rt: Any) -> str | None:
    """Why scoring can't run right now (no grader model), or None."""
    from paperpath.llm.registry import ProviderError

    try:
        rt.router.resolve("grader")
    except ProviderError as e:
        return f"Scoring needs a grader model: {e}"
    return None


def begin(
    c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None, *, again: bool
) -> tuple[str, bool]:
    """Claim a score, in the caller's write transaction: (score_id, started). Reuses the latest done score
    for the current answers (Discuss), or the running one; otherwise inserts a running row. `again` is Score
    again: refused when the answers haven't changed since the latest score (a failed one may be retried)."""
    if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
        raise ScoreError("That paper isn't in the library.", 404)
    r = _review(c, paper_id, pass_no, path_id)
    if pass_no == 2 and not r["items"]:
        raise ScoreError(
            "Pass 2 has no dimensions to score yet. Add some in the wide view."
            if r["path_id"]
            else "Pass 2 uses a path's dimensions. Mark this paper primary on a path to get them."
        )
    if not any(i["answer"] for i in r["items"]):
        raise ScoreError("Answer at least one question to get a score.")
    if any(i.get("from_suggestion") or i.get("suggested") for i in r["items"]) and not any(
        i["kind"] in SCORED_KINDS and i["answer"] for i in r["items"]
    ):  # model text is never graded as the learner's (M16 §16.1.9)
        raise ScoreError(NOTHING_OWN)
    f = readable(c, paper_id)
    h = answers_hash(pass_no, r["path_id"], r["items"])
    last = latest(c, paper_id, pass_no, r["path_id"])
    if last is not None and last["status"] == "running":
        return str(last["id"]), False
    if last is not None and last["status"] == "done" and last["answers_hash"] == h:
        if again:
            raise ScoreError("Answers haven't changed since this score.")
        return str(last["id"]), False
    sid = f"psc-{uuid.uuid4().hex[:12]}"
    try:
        c.execute(
            "INSERT INTO pass_scores(id, paper_id, pass_no, path_id, paper_file_id, status, answers_hash, "
            "result_json, created_at) VALUES (?,?,?,?,?,'running',?,?,?)",
            (sid, paper_id, pass_no, r["path_id"], f["id"], h,
             json.dumps({"title": r["title"], "items": r["items"]}), _now()),
        )  # fmt: skip
    except sqlite3.IntegrityError:  # another request claimed it a moment ago
        last = latest(c, paper_id, pass_no, r["path_id"])
        if last is not None and last["status"] == "running":
            return str(last["id"]), False
        raise
    return sid, True


def sweep_interrupted(c: sqlite3.Connection) -> int:
    """Boot: a score can't still be running after a restart."""
    return c.execute(
        "UPDATE pass_scores SET status = 'failed', finished_at = ?, "
        "error = 'PaperPath closed while it was scoring. Score again.' WHERE status = 'running'",
        (_now(),),
    ).rowcount


# ---- running ------------------------------------------------------------------------------------------
KIND = "pass_score"


async def launch(rt: Any, paper_id: int, pass_no: int, path_id: str | None, *, again: bool) -> dict[str, Any]:
    """Claim (or reuse) a score and start its task: {score_id, reused}."""
    from paperpath.services import row_tasks

    async with rt.db.write() as c:
        sid, started = begin(c, paper_id, pass_no, path_id, again=again)
    if started:
        row_tasks.spawn(rt, KIND, sid, run(rt, sid))
        rt.bus.publish("passes.changed", paper_id=paper_id, pass_no=pass_no, score_id=sid, status="running")
    return {"score_id": sid, "reused": not started}


async def wait(rt: Any, score_id: str, timeout: float = TIMEOUT_S) -> sqlite3.Row | None:
    """Wait for a score to finish (shielded: the waiter giving up never stops the score). The row after."""
    from paperpath.services import row_tasks

    await row_tasks.wait(rt, KIND, score_id, timeout)
    with rt.db.read() as c:
        return _row(c, score_id)


async def stop_all(rt: Any) -> None:
    from paperpath.services import row_tasks

    await row_tasks.stop_all(rt, KIND)


async def _passages(rt: Any, f: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Top passages per scored question (query: the question and the answer), deduplicated and capped."""
    from paperpath.services import paper_passages

    queries = [
        f"{it['question']} {(it.get('added') or it['answer'])[:600]}"
        for it in items
        if it["kind"] in SCORED_KINDS or it["answer"]
    ]
    return await paper_passages.retrieve(
        rt,
        f,
        queries,
        per_query=PASSAGES_PER_QUESTION,
        max_passages=MAX_PASSAGES,
        max_chars=MAX_PASSAGE_CHARS,
    )


def _grader_answer(it: dict[str, Any]) -> str:
    """What the grader reads as the learner's answer. An answer that starts with a suggestion's text and adds
    to it: only the added text, with the suggestion in a <suggested> tag marked as not the learner's (M16
    §16.1.9). The tag is added after neutralising both parts, so neither can close it."""
    from paperpath.agents.deps import data_text

    if it.get("suggested"):
        added = data_text(it.get("added") or "", ANSWER_CHARS) or NOT_ANSWERED
        sugg = data_text(it["suggested"], ANSWER_CHARS)
        return (
            f"{added}\n<suggested note=\"text filled from a model's suggestion: NOT the learner's words, "
            f'do not grade it">{sugg}</suggested>'
        )
    return data_text(it["answer"], ANSWER_CHARS) or NOT_ANSWERED


async def run(rt: Any, score_id: str) -> None:
    """The task: passages, one grader call, the result. Always leaves the row done or failed."""
    from paperpath.agents.deps import Input, PaperCtx, PassScoreDeps, data_text
    from paperpath.services import agent_runs, library

    status, result, run_id = "failed", None, str(uuid.uuid4())
    error: str | None = "The score didn't finish."
    with rt.db.read() as c:
        r = _row(c, score_id)
    if r is None:
        return
    try:
        snap = json.loads(r["result_json"] or "{}")
        items: list[dict[str, Any]] = snap.get("items") or []
        with rt.db.read() as c:
            paper = c.execute("SELECT id, title, year FROM papers WHERE id = ?", (r["paper_id"],)).fetchone()
            f = library.current_file(c, r["paper_id"])
        if paper is None or f is None:
            raise ScoreError("The paper is gone.")
        passages = await _passages(rt, f, items)
        deps = PassScoreDeps(
            paper=PaperCtx(paper_id=paper[0], title=paper[1], year=paper[2]),
            input=Input.model_validate(
                {
                    "items": [
                        {
                            "n": n,
                            "kind": it["kind"],
                            "question": data_text(it["question"], 600),
                            "answer": _grader_answer(it),
                        }
                        for n, it in enumerate(items, 1)
                    ],
                    "passages": [
                        {
                            "n": p["n"],
                            "page": p["page0"] + 1,
                            "section": data_text(p["section"], 120),
                            "text": data_text(p["text"]),
                        }
                        for p in passages
                    ],
                }
            ),
            services=rt,
        )
        async with agent_runs.slots(rt):
            fr = await asyncio.wait_for(rt.factory.run("pass_score", deps, run_id=run_id), TIMEOUT_S)
        result = apply(fr.output, items, passages)
        result["title"] = snap.get("title")
        status, error = "done", None
    except asyncio.CancelledError:
        error = "Scoring was stopped. Score again."
        raise
    except ScoreError as e:
        error = str(e)
    except TimeoutError:
        error = "Scoring took longer than two minutes, so it was stopped. Score again."
    except Exception as e:
        log.warning("pass score %s failed", score_id, exc_info=True)
        error = _message(e)
    finally:
        with contextlib.suppress(Exception):
            async with rt.db.write() as c:
                if status == "done" and result is not None:
                    c.execute(
                        "UPDATE pass_scores SET status = 'done', overall = ?, answered = ?, scored = ?, "
                        "result_json = ?, agent_run_id = ?, error = NULL, finished_at = ? WHERE id = ?",
                        (result["overall"], result["answered"], result["scored"], json.dumps(result),
                         run_id, _now(), score_id),
                    )  # fmt: skip
                else:
                    c.execute(
                        "UPDATE pass_scores SET status = 'failed', error = ?, agent_run_id = ?, finished_at = ? "
                        "WHERE id = ?",
                        (error, run_id, _now(), score_id),
                    )
        rt.bus.publish("passes.changed", paper_id=r["paper_id"], pass_no=r["pass_no"], score_id=score_id,
                       status=status)  # fmt: skip


def _message(e: BaseException) -> str:
    """The card's own words (Ask's "needed more steps" doesn't fit a score)."""
    from pydantic_ai.exceptions import UsageLimitExceeded

    from paperpath.services.agent_runs import error_message

    if isinstance(e, UsageLimitExceeded):
        return (
            "The grader couldn't finish the score. Score again, or pick another grader model in Preferences."
        )
    return error_message(e)


# ---- reading ------------------------------------------------------------------------------------------
def card(c: sqlite3.Connection, score_id: str) -> dict[str, Any]:
    """One score for the scorecard: status, numbers, the questions and points, whether it's stale and
    whether its page chips point at an earlier version of the PDF."""
    from paperpath.services import library

    r = _row(c, score_id)
    if r is None:
        raise ScoreError("That score doesn't exist.", 404)
    res = json.loads(r["result_json"] or "{}")
    try:
        h, _ = current_hash(c, r["paper_id"], r["pass_no"], r["path_id"])
    except ScoreError:
        h = None
    cur = library.current_file(c, r["paper_id"])
    questions = res.get("questions") or [
        {
            "n": n,
            "key": it["key"],
            "question": it["question"],
            "kind": it["kind"],
            "answered": bool(it["answer"]),
            "score": None,
            "right": [],
            "wrong": [],
            "missing": [],
        }
        for n, it in enumerate(res.get("items") or [], 1)
    ]
    for q in questions:
        q["anchor"] = (
            ANCHORS.get(q["kind"], ANCHORS["paper"])[q["score"]] if q.get("score") is not None else None
        )
    return {
        "id": r["id"],
        "paper_id": r["paper_id"],
        "pass_no": r["pass_no"],
        "path_id": r["path_id"],
        "status": r["status"],
        "error": r["error"],
        "overall": r["overall"],
        "answered": r["answered"]
        if r["answered"] is not None
        else sum(1 for q in questions if q["answered"]),
        "scored": r["scored"],
        "total": len(questions),
        "title": res.get("title"),
        "questions": questions,
        "pass_missing": res.get("pass_missing") or [],
        "stale": h is not None and r["answers_hash"] != h,
        "older_pdf": bool(r["paper_file_id"] and cur and int(cur["id"]) != int(r["paper_file_id"])),
        "created_at": r["created_at"],
        "finished_at": r["finished_at"],
    }


def history(c: sqlite3.Connection, paper_id: int, pass_no: int, path_id: str | None) -> list[dict[str, Any]]:
    """That pass's scores, newest first (cards)."""
    if path_id is None and pass_no == 2:
        _, path_id = current_hash(c, paper_id, pass_no, None)
    ids = [
        r[0]
        for r in c.execute(
            "SELECT id FROM pass_scores WHERE paper_id = ? AND pass_no = ? AND ifnull(path_id, '') = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 20",
            (paper_id, pass_no, path_id or ""),
        )
    ]
    return [card(c, i) for i in ids]


def scorecard_for_prompt(card_: dict[str, Any], numbering: dict[str, int]) -> list[dict[str, Any]]:
    """The scorecard as review input, re-keyed to the thread's answer numbers (by key): one plain line per
    answer, neutralised (the points are model text about the learner's answers)."""
    from paperpath.agents.deps import data_text

    out = []
    for q in card_["questions"]:
        n = numbering.get(q["key"])
        if n is None:
            continue
        parts = [
            f"{side}: "
            + data_text(p["text"], POINT_CHARS)
            + (f" (p. {p['page'] + 1})" if p.get("page") is not None else "")
            for side in ("right", "wrong", "missing")
            for p in q.get(side) or []
        ]
        out.append(
            {
                "n": n,
                "score": "not scored" if q.get("score") is None else f"{q['score']}/4",
                "notes": " ".join(parts) or "no notes",
            }
        )
    return out
