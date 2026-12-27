"""Suggested mechanisms for pass 4 (docs/phases/M16.md §16.1.3–16.1.4, §16.1.9).

"Suggest mechanisms" asks `mechanism_suggest` (role `impl`, no tools) for 2–3 core mechanisms of the paper,
built on the learner's pass 2 and 3 answers and numbered passages retrieved in code. Each candidate has the
smallest experiment that would show it working and a checkable "done when"; its quote is checked against the
passage it names (a made-up quote loses its page, the candidate stays).

- Reuse and stale: `inputs_hash` is over the paper's file and the pass 2/3 answers. Suggest reuses the latest
  done row with the current hash (or the running one); Suggest again always runs anew. One runs per paper.
- "Use this" writes p4.mechanism and p4.plan through `passes.save_answer` (never p4.result), and records the
  exact text written in `filled_json`. A differing answer is never replaced silently: the caller gets 409
  with the current texts and asks.
- An answer equal to a filled text is from a suggestion and isn't scored as the learner's; one that starts
  with it and adds text is scored on the added text only (`mark_suggested`, used by `passes.pass_review`).

Changes publish `mechanisms.changed` {paper_id, suggestion_id, status}.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

KIND = "mechanism_suggest"
TIMEOUT_S = 120.0
MIN_CANDIDATES = 2
MAX_CANDIDATES = 3
NAME_CHARS = 80
TEXT_CHARS = 600
ANSWER_CHARS = 3_000
ABSTRACT_CHARS = 2_400
P3_ORDER = ("p3.ablate", "p3.change", "p3.assumptions")
P2_WORDS = re.compile(r"architect|model|encoder|objective|loss|target|predict|train", re.I)
TOO_FEW = "Couldn't find two distinct mechanisms; try again or write your own."
MECH_KEY, PLAN_KEY = "p4.mechanism", "p4.plan"


class MechanismError(Exception):
    def __init__(self, msg: str, status: int = 409, current: dict[str, str] | None = None) -> None:
        super().__init__(msg)
        self.status = status
        self.current = current


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def fold(text: str | None) -> str:
    return " ".join((text or "").split())


# ---- from a suggestion (§16.1.9) ----------------------------------------------------------------------
def filled_texts(c: sqlite3.Connection, paper_id: int) -> dict[str, list[str]]:
    """Every text "Use this" ever wrote for this paper, per answer key (every row, not only the latest: a
    later Suggest again → Keep mine leaves an earlier fill in place)."""
    out: dict[str, list[str]] = {}
    for (fj,) in c.execute(
        "SELECT filled_json FROM mechanism_suggestions WHERE paper_id = ? AND filled_json IS NOT NULL",
        (paper_id,),
    ):
        for k, v in (json.loads(fj) or {}).items():
            out.setdefault(str(k), []).append(str(v))
    return out


def mark_suggested(item: dict[str, Any], filled: list[str]) -> dict[str, Any]:
    """An answer item against the filled texts for its key (whitespace folded): unedited → kind "own" with
    `from_suggestion`; starts with one and adds text → `suggested` (the filled text) and `added` (the rest);
    otherwise unchanged."""
    ans = fold(item["answer"])
    if not ans or not filled:
        return item
    for f in sorted({fold(x) for x in filled if fold(x)}, key=len, reverse=True):
        if ans == f:
            return {**item, "kind": "own", "from_suggestion": True}
        if ans.startswith(f):
            added = ans[len(f) :].strip()
            if added:
                return {**item, "suggested": f, "added": added}
            return {**item, "kind": "own", "from_suggestion": True}
    return item


# ---- inputs ---------------------------------------------------------------------------------------------
def _answers(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> list[dict[str, Any]]:
    """The learner's pass 2 and 3 answers (answered ones), pass 3's ablate answer first as the main signal."""
    from paperpath.services import passes

    p2 = passes.pass_review(c, paper_id, 2, path_id)["items"]
    p3 = passes.pass_review(c, paper_id, 3, None)["items"]
    p3.sort(key=lambda i: P3_ORDER.index(i["key"]) if i["key"] in P3_ORDER else len(P3_ORDER))
    out = []
    for no, items in ((3, p3), (2, p2)):
        for it in items:
            if it["answer"]:
                out.append({"key": it["key"], "pass_no": no, "question": it["question"], "answer": it["answer"],
                            "signal": "the main signal" if it["key"] == "p3.ablate" else ""})  # fmt: skip
    return out


def questions(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> dict[str, str]:
    """answer key → its question, for pass 2 and 3 (the "Builds on your answer to" chips)."""
    from paperpath.services import passes

    return {
        it["key"]: it["question"]
        for n, p in ((2, path_id), (3, None))
        for it in passes.pass_review(c, paper_id, n, p)["items"]
    }


def inputs_hash(file_id: int | None, answers: list[dict[str, Any]]) -> str:
    body = [file_id, [[a["key"], fold(a["answer"])] for a in sorted(answers, key=lambda a: a["key"])]]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()[:32]


def current_hash(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> str:
    from paperpath.services import library

    f = library.current_file(c, paper_id)
    return inputs_hash(int(f["id"]) if f else None, _answers(c, paper_id, path_id))


# ---- rows -----------------------------------------------------------------------------------------------
def _row(c: sqlite3.Connection, sid: str) -> sqlite3.Row | None:
    r: sqlite3.Row | None = c.execute("SELECT * FROM mechanism_suggestions WHERE id = ?", (sid,)).fetchone()
    return r


def latest(c: sqlite3.Connection, paper_id: int, *, done: bool = False) -> sqlite3.Row | None:
    r: sqlite3.Row | None = c.execute(
        "SELECT * FROM mechanism_suggestions WHERE paper_id = ?"
        + (" AND status = 'done'" if done else "")
        + " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (paper_id,),
    ).fetchone()
    return r


def model_reason(rt: Any) -> str | None:
    """Why suggestions can't run right now (no `impl` model), or None."""
    from paperpath.llm.registry import ProviderError

    try:
        rt.router.resolve("impl")
    except ProviderError as e:
        return f"Suggestions need an AI model: {e}"
    return None


def _require_open(c: sqlite3.Connection, paper_id: int) -> None:
    """Pass 4 is open: on a primary paper, pass 3 is done (the order rule)."""
    from paperpath.services import steps

    try:
        steps.require_pass_order(c, paper_id, 4)
    except steps.StepsError as e:
        raise MechanismError(str(e), e.status) from None


def begin(c: sqlite3.Connection, paper_id: int, path_id: str | None, *, again: bool) -> tuple[str, bool]:
    """Claim a suggestion in the caller's write transaction: (suggestion id, started). Reuses the running one,
    or (not `again`) the latest done one for the current inputs. Refused, with nothing written, when pass 4
    is locked or the paper can't be read."""
    from paperpath.services import paper_passages

    if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
        raise MechanismError("That paper isn't in the library.", 404)
    _require_open(c, paper_id)
    try:
        f = paper_passages.readable(c, paper_id)
    except paper_passages.Unreadable as e:
        raise MechanismError(
            str(e).replace("answers can't be checked against it", "nothing can be suggested from it")
        ) from None
    h = inputs_hash(int(f["id"]), _answers(c, paper_id, path_id))
    last = latest(c, paper_id)
    if last is not None and last["status"] == "running":
        return str(last["id"]), False
    if not again:
        d = latest(c, paper_id, done=True)
        if d is not None and d["inputs_hash"] == h:
            return str(d["id"]), False
    sid = f"mch-{uuid.uuid4().hex[:12]}"
    try:
        c.execute(
            "INSERT INTO mechanism_suggestions(id, paper_id, paper_file_id, status, inputs_hash, created_at) "
            "VALUES (?,?,?,'running',?,?)",
            (sid, paper_id, f["id"], h, _now()),
        )
    except sqlite3.IntegrityError:  # another request claimed it a moment ago
        last = latest(c, paper_id)
        if last is not None and last["status"] == "running":
            return str(last["id"]), False
        raise
    return sid, True


def sweep_interrupted(c: sqlite3.Connection) -> int:
    """Boot: a suggestion can't still be running after a restart."""
    return c.execute(
        "UPDATE mechanism_suggestions SET status = 'failed', finished_at = ?, "
        "error = 'PaperPath closed while it was suggesting (interrupted). Try again.' WHERE status = 'running'",
        (_now(),),
    ).rowcount


# ---- the model's output -----------------------------------------------------------------------------------
def _plain(text: Any, n: int = TEXT_CHARS) -> str:
    """Plain text, never Markdown: emphasis, code ticks, headings and bullets stripped, whitespace folded."""
    t = str(text or "")
    t = re.sub(r"[*_`#>]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    return fold(t)[:n]


def apply(output: Any, passages: list[dict[str, Any]], known_keys: set[str]) -> list[dict[str, Any]]:
    """The model's candidates → the stored ones: at most three, each with known `from_keys` only and a page
    only when its quote is found in the passage it names. Fewer than two (or two the same) fails."""
    from paperpath.services.paper_passages import quote_span

    by_n = {int(p["n"]): p for p in passages}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cand in list(getattr(output, "candidates", []) or []):
        name = _plain(getattr(cand, "name", ""), NAME_CHARS)
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        exp = getattr(cand, "experiment", None)
        src = by_n.get(int(getattr(cand, "passage", 0) or 0))
        quote = _plain(getattr(cand, "quote", ""), 300)
        span = quote_span(quote, src)
        keys = [k for k in dict.fromkeys(getattr(cand, "from_keys", []) or []) if k in known_keys]
        out.append(
            {
                "n": len(out) + 1,
                "name": name,
                "what": _plain(getattr(cand, "what", "")),
                "why": _plain(getattr(cand, "why", "")),
                "from_keys": keys,
                "experiment": {
                    "data": _plain(getattr(exp, "data", "")),
                    "setup": _plain(getattr(exp, "setup", "")),
                    "hours": max(1, min(8, int(getattr(exp, "hours", 2) or 2))),
                },
                "done_when": _plain(getattr(cand, "done_when", "")),
                "page0": src["page0"] if span and src else None,
                "span": span,
                "quote": quote if span else "",
            }
        )
        if len(out) == MAX_CANDIDATES:
            break
    if len(out) < MIN_CANDIDATES:
        raise MechanismError(TOO_FEW, 502)
    return out


# ---- running ----------------------------------------------------------------------------------------------
async def launch(rt: Any, paper_id: int, path_id: str | None, *, again: bool) -> dict[str, Any]:
    """Claim (or reuse) a suggestion and start its task: {suggestion_id, reused}."""
    from paperpath.services import row_tasks

    async with rt.db.write() as c:
        sid, started = begin(c, paper_id, path_id, again=again)
    if started:
        row_tasks.spawn(rt, KIND, sid, run(rt, sid, path_id))
        rt.bus.publish("mechanisms.changed", paper_id=paper_id, suggestion_id=sid, status="running")
    return {"suggestion_id": sid, "reused": not started}


async def stop(rt: Any, sid: str) -> None:
    """Stop: the row ends failed ("stopped")."""
    from paperpath.services import row_tasks

    with rt.db.read() as c:
        r = _row(c, sid)
    if r is None:
        raise MechanismError("Those suggestions don't exist.", 404)
    if await row_tasks.cancel(rt, KIND, sid):
        return
    if r["status"] == "running":  # no task (it was never started here): end the row now
        async with rt.db.write() as c:
            c.execute(
                "UPDATE mechanism_suggestions SET status = 'failed', error = 'Stopped.', finished_at = ? "
                "WHERE id = ? AND status = 'running'",
                (_now(), sid),
            )
        rt.bus.publish("mechanisms.changed", paper_id=r["paper_id"], suggestion_id=sid, status="failed")


async def stop_all(rt: Any) -> None:
    from paperpath.services import row_tasks

    await row_tasks.stop_all(rt, KIND)


def _queries(answers: list[dict[str, Any]]) -> list[str]:
    """The method, the objective, the ablate answer, and pass 2 answers about the architecture, objective or
    target."""
    qs = ["method", "objective loss"]
    qs += [a["answer"][:600] for a in answers if a["key"] == "p3.ablate"]
    qs += [
        f"{a['question']} {a['answer'][:400]}"
        for a in answers
        if a["pass_no"] == 2 and P2_WORDS.search(a["question"])
    ]
    return qs


async def run(rt: Any, sid: str, path_id: str | None) -> None:
    """The task: inputs, passages, one model call, the checked candidates. Always leaves the row done or
    failed."""
    from paperpath.agents.deps import Input, MechanismDeps, PaperCtx, data_text
    from paperpath.services import agent_runs, library, paper_passages

    status, result, run_id = "failed", None, str(uuid.uuid4())
    error: str | None = "The suggestions didn't finish."
    with rt.db.read() as c:
        r = _row(c, sid)
    if r is None:
        return
    try:
        with rt.db.read() as c:
            paper = c.execute(
                "SELECT id, title, year, abstract FROM papers WHERE id = ?", (r["paper_id"],)
            ).fetchone()
            f = library.current_file(c, r["paper_id"])
            answers = _answers(c, r["paper_id"], path_id)
        if paper is None or f is None:
            raise MechanismError("The paper is gone.")
        passages = await paper_passages.retrieve(rt, f, _queries(answers))
        deps = MechanismDeps(
            paper=PaperCtx(paper_id=paper[0], title=paper[1], year=paper[2]),
            input=Input.model_validate(
                {
                    "title": data_text(paper[1], 400),
                    "abstract": data_text(paper[3], ABSTRACT_CHARS) or "(no abstract)",
                    "passages": [
                        {
                            "n": p["n"],
                            "page": p["page0"] + 1,
                            "section": data_text(p["section"], 120),
                            "text": data_text(p["text"]),
                        }
                        for p in passages
                    ],
                    "answers": [
                        {
                            "key": a["key"],
                            "pass_no": a["pass_no"],
                            "question": data_text(a["question"], 600),
                            "answer": data_text(a["answer"], ANSWER_CHARS),
                            "signal": a["signal"],
                        }
                        for a in answers
                    ],
                }
            ),
            services=rt,
        )
        async with agent_runs.slots(rt):
            fr = await asyncio.wait_for(rt.factory.run(KIND, deps, run_id=run_id), TIMEOUT_S)
        result = apply(fr.output, passages, {a["key"] for a in answers})
        status, error = "done", None
    except asyncio.CancelledError:
        error = "Stopped."
        raise
    except MechanismError as e:
        error = str(e)
    except TimeoutError:
        error = "Suggesting took longer than two minutes, so it was stopped. Try again."
    except Exception as e:
        from paperpath.services.agent_runs import error_message

        log.warning("mechanism suggestion %s failed", sid, exc_info=True)
        error = error_message(e)
    finally:
        try:
            async with rt.db.write() as c:
                c.execute(
                    "UPDATE mechanism_suggestions SET status = ?, result_json = ?, error = ?, agent_run_id = ?, "
                    "finished_at = ? WHERE id = ?",
                    (status, json.dumps(result) if result is not None else None, error, run_id, _now(), sid),
                )
        except Exception:
            log.warning("mechanism suggestion %s: saving failed", sid, exc_info=True)
        rt.bus.publish("mechanisms.changed", paper_id=r["paper_id"], suggestion_id=sid, status=status)


# ---- reading ------------------------------------------------------------------------------------------------
def card(c: sqlite3.Connection, sid: str, path_id: str | None = None) -> dict[str, Any]:
    """One suggestion for the pass 4 card: status, candidates with their "builds on" questions, chosen, stale
    (the pass 2/3 answers changed since) and whether it had no answers to build on."""
    r = _row(c, sid)
    if r is None:
        raise MechanismError("Those suggestions don't exist.", 404)
    qs = questions(c, r["paper_id"], path_id)
    cands = json.loads(r["result_json"] or "[]")
    for cand in cands:
        cand["from"] = [{"key": k, "question": qs[k]} for k in cand.pop("from_keys", []) if k in qs]
    answers = _answers(c, r["paper_id"], path_id)
    return {
        "id": r["id"],
        "paper_id": r["paper_id"],
        "status": r["status"],
        "error": r["error"],
        "candidates": cands,
        "chosen_n": r["chosen_n"],
        "chosen_at": r["chosen_at"],
        "stale": r["status"] == "done" and r["inputs_hash"] != current_hash(c, r["paper_id"], path_id),
        "paper_only": not answers,
        "created_at": r["created_at"],
    }


def latest_card(c: sqlite3.Connection, paper_id: int, path_id: str | None) -> dict[str, Any] | None:
    r = latest(c, paper_id)
    return card(c, str(r["id"]), path_id) if r is not None else None


# ---- Use this / Keep mine ---------------------------------------------------------------------------------
def fill_texts(cand: dict[str, Any]) -> dict[str, str]:
    """What "Use this" writes: the mechanism (ending in "Why this one: " for the learner's reason) and the
    plan. p4.result is never touched."""
    e = cand["experiment"]
    return {
        MECH_KEY: f"{cand['name']}: {cand['what']}\n\nWhy this one: ",
        PLAN_KEY: f"{e['setup']} Data: {e['data']}. About {e['hours']} hours.\n\nDone when: {cand['done_when']}",
    }


def choose(c: sqlite3.Connection, sid: str, n: int | None, *, replace: bool) -> dict[str, str]:
    """Use candidate `n` (None: Keep mine, which writes nothing). Answers that differ from what would be
    written are replaced only with `replace`; otherwise MechanismError 409 with the current texts. Returns
    the answers written."""
    from paperpath.services import passes

    r = _row(c, sid)
    if r is None:
        raise MechanismError("Those suggestions don't exist.", 404)
    if r["status"] != "done":
        raise MechanismError("These suggestions aren't ready.")
    now = _now()
    if n is None:
        c.execute("UPDATE mechanism_suggestions SET chosen_at = ? WHERE id = ?", (now, sid))
        return {}
    cands = json.loads(r["result_json"] or "[]")
    cand = next((x for x in cands if int(x["n"]) == n), None)
    if cand is None:
        raise MechanismError("There's no such suggestion.", 422)
    texts = fill_texts(cand)
    have = passes.answers(c, r["paper_id"])
    differs = {k: have[k] for k in texts if fold(have.get(k)) and fold(have.get(k)) != fold(texts[k])}
    if differs and not replace:
        raise MechanismError("Replace your answers?", 409, current={k: have.get(k, "") for k in texts})
    for k, t in texts.items():
        passes.save_answer(c, r["paper_id"], k, t)
    c.execute(
        "UPDATE mechanism_suggestions SET chosen_n = ?, chosen_at = ?, filled_json = ? WHERE id = ?",
        (n, now, json.dumps(texts), sid),
    )
    return texts
