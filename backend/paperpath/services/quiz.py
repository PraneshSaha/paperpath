"""End-of-paper quizzes and path gating (PLAN §7.1, docs/phases/M4.md).

A quiz belongs to a path node. A retake is a new quiz row for the same node with freshly generated
questions; the node's current quiz is its latest. The answer key and rubric stay on the server until
the quiz is submitted.

Node status: locked → available → reading → done | needs_review (below 70%) | retake (below 70% with
"require a pass" on). `done` and `needs_review` count as complete for unlocking.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from paperpath.agents.deps import Input, PaperCtx, PathCtx, QuizDeps
from paperpath.jobs import queue
from paperpath.review import fsrs
from paperpath.services import mastery, prefs, streak
from paperpath.services import paper_text as pt

PASS = 0.70
MISS = 0.60  # a question scored below this becomes a review card
COMPLETE = ("done", "needs_review")
PREGEN_AT = 0.70  # share of pages seen before the quiz is written in the background
TEXT_BUDGET = 36_000  # characters of paper text sent to the quiz writer
RunAgent = Callable[[str, Any], Awaitable[Any]]


class QuizError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return queue.now()


def short_title(t: str | None) -> str:
    t = (t or "").split(":")[0].strip()
    return t if len(t) <= 60 else t[:57].rsplit(" ", 1)[0] + "…"


# ---- nodes and gating -----------------------------------------------------------------------------
NODE_COLS = ("id", "path_id", "paper_id", "stage_idx", "order_idx", "is_on_spine", "branch_of", "status")


def node(c: sqlite3.Connection, node_id: str) -> dict[str, Any]:
    r = c.execute(
        f"SELECT {', '.join('n.' + x for x in NODE_COLS)}, p.title, pa.status, pa.require_pass, pa.title "
        "FROM path_nodes n JOIN papers p ON p.id = n.paper_id JOIN paths pa ON pa.id = n.path_id WHERE n.id = ?",
        (node_id,),
    ).fetchone()
    if r is None:
        raise QuizError("That paper isn't on a path.", 404)
    d = dict(zip(NODE_COLS, r[: len(NODE_COLS)], strict=True))
    d.update(title=r[len(NODE_COLS)], path_status=r[-3], require_pass=r[-2], path_title=r[-1])
    return d


def require_pass(c: sqlite3.Connection, path_require: int | None) -> bool:
    return bool(path_require) if path_require is not None else bool(prefs.get_pref(c, "require_quiz_pass"))


def unlock_hint(nodes: list[dict[str, Any]]) -> dict[str, str]:
    """node id → what unlocks it, for locked nodes. `nodes` carry id, order, spine, branch_of, status, title."""
    out: dict[str, str] = {}
    spine = sorted((n for n in nodes if n["spine"]), key=lambda n: n["order"])
    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        if n["status"] != "locked":
            continue
        if n["spine"]:
            blocker = next(
                (s for s in spine if s["order"] < n["order"] and s["status"] not in COMPLETE), None
            )
            if blocker is not None:
                out[n["id"]] = f"Unlocks when you finish the quiz on {short_title(blocker['title'])}."
        elif (parent := by_id.get(n.get("branch_of") or "")) is not None:
            out[n["id"]] = f"Unlocks when you finish the quiz on {short_title(parent['title'])}."
        else:
            blocker = next(
                (s for s in spine if s["order"] < n["order"] and s["status"] not in COMPLETE), None
            )
            if blocker is not None:
                out[n["id"]] = f"Unlocks when you finish the quiz on {short_title(blocker['title'])}."
    return out


def refresh_unlocks(c: sqlite3.Connection, path_id: str) -> list[int]:
    """Open every locked node whose prerequisites are complete. Returns papers that need downloading."""
    rows = c.execute(
        "SELECT id, order_idx, is_on_spine, branch_of, status, stage_idx, paper_id FROM path_nodes WHERE path_id = ?",
        (path_id,),
    ).fetchall()
    status = {r[0]: r[4] for r in rows}
    spine = sorted((r for r in rows if r[2]), key=lambda r: r[1] or 0)
    opened: list[int] = []
    for nid, order, on_spine, branch_of, st, stage, pid in rows:
        if st != "locked":
            continue
        earlier_done = all(status[s[0]] in COMPLETE for s in spine if (s[1] or 0) < (order or 0))
        ok = stage == 0 or (
            earlier_done
            if on_spine or not branch_of or branch_of not in status
            else status[branch_of] in COMPLETE
        )
        if ok:
            c.execute("UPDATE path_nodes SET status = 'available' WHERE id = ?", (nid,))
            opened.append(pid)
    if not opened:
        return []
    q = ",".join("?" * len(opened))
    return [
        r[0]
        for r in c.execute(
            f"SELECT p.id FROM papers p WHERE p.id IN ({q}) AND p.is_in_library = 0 "
            "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.kind = 'paper_fetch' AND j.status IN ('queued','running') "
            "AND json_extract(j.payload_json, '$.paper_id') = p.id)",
            opened,
        )
    ]


def nodes_for_paper(c: sqlite3.Connection, paper_id: int) -> list[str]:
    """Nodes of this paper on active paths that you can read now."""
    return [
        r[0]
        for r in c.execute(
            "SELECT n.id FROM path_nodes n JOIN paths pa ON pa.id = n.path_id WHERE n.paper_id = ? "
            "AND pa.status = 'active' AND pa.archived_at IS NULL AND n.status NOT IN ('locked')",
            (paper_id,),
        )
    ]


# ---- quizzes --------------------------------------------------------------------------------------
QUIZ_COLS = (
    "id",
    "path_node_id",
    "paper_id",
    "kind",
    "status",
    "score",
    "created_at",
    "completed_at",
    "job_id",
    "error",
)


def _quiz(c: sqlite3.Connection, quiz_id: str) -> dict[str, Any]:
    r = c.execute(f"SELECT {', '.join(QUIZ_COLS)} FROM quizzes WHERE id = ?", (quiz_id,)).fetchone()
    if r is None:
        raise QuizError("No such quiz.", 404)
    return dict(zip(QUIZ_COLS, r, strict=True))


def current_quiz(c: sqlite3.Connection, node_id: str) -> dict[str, Any] | None:
    r = c.execute(
        f"SELECT {', '.join(QUIZ_COLS)} FROM quizzes WHERE path_node_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    return dict(zip(QUIZ_COLS, r, strict=True)) if r else None


def start(c: sqlite3.Connection, node_id: str, *, retake: bool = False) -> tuple[dict[str, Any], str | None]:
    """The node's quiz, creating it (and its generation job) when needed. Returns (quiz, new job id)."""
    n = node(c, node_id)
    if n["path_status"] != "active":
        raise QuizError("Quizzes open once the path is finalised.")
    if n["status"] == "locked":
        raise QuizError("This paper is still locked.")
    cur = current_quiz(c, node_id)
    if cur is not None and not retake:
        if cur["status"] == "failed":
            jid = queue.enqueue(c, "quiz_gen", {"quiz_id": cur["id"]})
            c.execute(
                "UPDATE quizzes SET status = 'generating', error = NULL, job_id = ? WHERE id = ?",
                (jid, cur["id"]),
            )
            return _quiz(c, cur["id"]), jid
        return cur, None
    if retake and (cur is None or cur["status"] != "submitted"):
        raise QuizError("Submit this quiz before retaking it.")
    if retake and cur is not None:
        g = c.execute(
            "SELECT 1 FROM quizzes WHERE path_node_id = ? AND status IN ('generating','ready')", (node_id,)
        ).fetchone()
        if g:
            raise QuizError("A retake is already being written.")
    qid = f"quiz-{uuid.uuid4().hex[:12]}"
    jid = queue.enqueue(c, "quiz_gen", {"quiz_id": qid})
    c.execute(
        "INSERT INTO quizzes(id, path_node_id, paper_id, kind, status, created_at, job_id) VALUES (?,?,?,?,?,?,?)",
        (qid, node_id, n["paper_id"], "paper", "generating", _now(), jid),
    )
    return _quiz(c, qid), jid


def maybe_pregenerate(c: sqlite3.Connection, paper_id: int, share_seen: float, finished: bool) -> list[str]:
    """Reading hook: at 70% of pages (or on finishing) write the quiz for each open node of this paper."""
    if share_seen < PREGEN_AT and not finished:
        return []
    jobs = []
    for nid in nodes_for_paper(c, paper_id):
        if current_quiz(c, nid) is None:
            _, jid = start(c, nid)
            if jid:
                jobs.append(jid)
    return jobs


def mark_reading(c: sqlite3.Connection, paper_id: int) -> None:
    c.execute(
        "UPDATE path_nodes SET status = 'reading' WHERE paper_id = ? AND status = 'available' "
        "AND path_id IN (SELECT id FROM paths WHERE status = 'active')",
        (paper_id,),
    )


# the reference list starts with a "References" / "Bibliography" heading followed by the first entry
_REFS = re.compile(
    r"\b(?:References|REFERENCES|Bibliography|BIBLIOGRAPHY)\s+(?=\[1\]|1\.\s|\(1\)|[A-Z][A-Za-z'-]+,\s)"
)
# recall-style questions the prompt forbids; dropped if a model writes them anyway
_RECALL = re.compile(
    r"\[\d+\]|\breference\s*\d|\b(?:fig(?:ure)?|table|eq(?:uation)?)\.?\s*\d|\bon page\s*\d|\bpage\s*\d+\s+says"
    r"|according to (?:the )?(?:excerpt|page|text)|what does the paper say on|\bwho (?:wrote|proposed|authored)",
    re.I,
)


def is_recall(prompt: str) -> bool:
    """A question about the paper's wording or apparatus rather than its ideas."""
    return bool(_RECALL.search(prompt))


def strip_references(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the reference list (and anything after it) so questions come from the ideas, not citations.
    Only a heading in the second half of the paper counts, so a "References" word early on is kept."""
    half = len(pages) // 2
    for i, p in enumerate(pages):
        if i < half and len(pages) > 1:
            continue
        m = _REFS.search(p["text"])
        if m:
            head = p["text"][: m.start()].strip()
            return pages[:i] + ([{"page": p["page"], "text": head}] if head else []) or pages
    return pages


def _pages_for(c: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    from paperpath.services import library as lib

    f = lib.current_file(c, paper_id)
    if f is None or not f.get("page_count"):
        raise QuizError(
            "This paper's PDF isn't in the library yet, so there is nothing to write a quiz from."
        )
    n = int(f["page_count"])
    per = max(800, TEXT_BUDGET // n)
    pages = []
    for i in range(n):
        try:
            t = " ".join(pt.page_text(f, i).split())
        except (IndexError, OSError):
            continue
        if t:
            pages.append({"page": i + 1, "text": t})
    pages = [{"page": p["page"], "text": p["text"][:per]} for p in strip_references(pages)]
    if not pages:
        raise QuizError("This paper has no text layer, so a quiz can't be written from it.")
    return pages


async def generate(db: Any, quiz_id: str, run_agent: RunAgent) -> int:
    """Write the questions (job body). Raises QuizError with a sentence for the UI on failure."""
    with db.read() as c:
        q = _quiz(c, quiz_id)
        n = node(c, q["path_node_id"])
        pages = _pages_for(c, n["paper_id"])
        concepts = [
            r[0]
            for r in c.execute(
                "SELECT DISTINCT k.name FROM paper_concepts pc JOIN concepts k ON k.id = pc.concept_id "
                "WHERE pc.paper_id IN (SELECT paper_id FROM path_nodes WHERE path_id = ?) "
                "ORDER BY (pc.paper_id = ?) DESC, k.name LIMIT 30",
                (n["path_id"], n["paper_id"]),
            )
        ]
        avoid = [
            r[0]
            for r in c.execute(
                "SELECT qq.prompt FROM quiz_questions qq JOIN quizzes z ON z.id = qq.quiz_id "
                "WHERE z.path_node_id = ? AND z.id != ?",
                (q["path_node_id"], quiz_id),
            )
        ]
    deps = QuizDeps(
        paper=PaperCtx(paper_id=n["paper_id"], title=n["title"] or ""),
        path=PathCtx(title=n["path_title"] or ""),
        input=Input.model_validate({"pages": pages, "concepts": concepts, "avoid": avoid}),
    )
    draft = await run_agent("quiz_gen", deps)
    qs = []
    for x in draft.questions:
        if x.kind == "mcq" and (len(x.options) != 4 or len(set(x.options)) != 4):
            continue
        if is_recall(x.prompt):
            continue
        qs.append(x)
    if len(qs) < 3:
        raise QuizError("The model's quiz didn't have enough usable questions. Try again.", 502)
    last_page = pages[-1]["page"]
    async with db.write() as c:
        from paperpath.services.paths import find_concept

        c.execute("DELETE FROM quiz_questions WHERE quiz_id = ?", (quiz_id,))
        for i, x in enumerate(qs[:8]):
            c.execute(
                "INSERT INTO quiz_questions(id, quiz_id, idx, qtype, prompt, options_json, answer_key_json, rubric, "
                "concept_id, source_page) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    f"qq-{uuid.uuid4().hex[:12]}",
                    quiz_id,
                    i,
                    x.kind,
                    x.prompt.strip(),
                    json.dumps(x.options) if x.kind == "mcq" else None,
                    json.dumps({"correct": x.correct, "answer": x.answer}),
                    x.rubric,
                    find_concept(c, x.concept) if x.concept else None,
                    min(max(1, x.page), last_page),
                ),
            )
        c.execute("UPDATE quizzes SET status = 'ready', error = NULL WHERE id = ?", (quiz_id,))
        c.execute(
            "INSERT INTO quiz_sessions(id, quiz_id, attempt_no, started_at, draft_json) VALUES (?,?,?,?,?)",
            (
                f"qs-{uuid.uuid4().hex[:12]}",
                quiz_id,
                attempt_no(c, q["path_node_id"], quiz_id),
                _now(),
                "{}",
            ),
        )
    return len(qs)


def attempt_no(c: sqlite3.Connection, node_id: str, quiz_id: str) -> int:
    (n,) = c.execute(
        "SELECT COUNT(*) FROM quizzes WHERE path_node_id = ? AND created_at <= (SELECT created_at FROM quizzes WHERE id = ?)",
        (node_id, quiz_id),
    ).fetchone()
    return int(n)


def fail(c: sqlite3.Connection, quiz_id: str, msg: str) -> None:
    c.execute("UPDATE quizzes SET status = 'failed', error = ? WHERE id = ?", (msg, quiz_id))


def _session(c: sqlite3.Connection, quiz_id: str) -> dict[str, Any] | None:
    r = c.execute(
        "SELECT id, attempt_no, score, started_at, submitted_at, draft_json FROM quiz_sessions WHERE quiz_id = ? "
        "ORDER BY attempt_no DESC LIMIT 1",
        (quiz_id,),
    ).fetchone()
    if r is None:
        return None
    return {
        "id": r[0],
        "attempt_no": r[1],
        "score": r[2],
        "started_at": r[3],
        "submitted_at": r[4],
        "draft": json.loads(r[5] or "{}"),
    }


def view(c: sqlite3.Connection, quiz_id: str) -> dict[str, Any]:
    """The quiz as the learner sees it: no key or rubric until it has been submitted."""
    q = _quiz(c, quiz_id)
    n = node(c, q["path_node_id"])
    s = _session(c, quiz_id)
    submitted = q["status"] == "submitted"
    attempts: dict[str, dict[str, Any]] = {}
    if submitted and s:
        for qid, resp, score, fb, mis in c.execute(
            "SELECT question_id, response, score, feedback, misconception FROM quiz_attempts WHERE session_id = ?",
            (s["id"],),
        ):
            attempts[qid] = {"response": resp, "score": score, "feedback": fb, "misconception": mis}
    questions = []
    for qid, idx, kind, prompt, opts, key, rubric, cid, page, cname in c.execute(
        "SELECT qq.id, qq.idx, qq.qtype, qq.prompt, qq.options_json, qq.answer_key_json, qq.rubric, qq.concept_id, "
        "qq.source_page, k.name FROM quiz_questions qq LEFT JOIN concepts k ON k.id = qq.concept_id "
        "WHERE qq.quiz_id = ? ORDER BY qq.idx",
        (quiz_id,),
    ):
        item: dict[str, Any] = {
            "id": qid,
            "n": idx + 1,
            "kind": kind,
            "prompt": prompt,
            "options": json.loads(opts) if opts else [],
            "page": page,
            "concept": {"id": cid, "name": cname} if cid else None,
            "response": (s or {}).get("draft", {}).get(qid, ""),
        }
        if submitted:
            k = json.loads(key or "{}")
            item.update(
                correct=k.get("correct") if kind == "mcq" else None,
                answer=k.get("answer", ""),
                rubric=rubric or "",
                result=attempts.get(qid),
            )
        questions.append(item)
    total = c.execute("SELECT COUNT(*) FROM quizzes WHERE path_node_id = ?", (q["path_node_id"],)).fetchone()[
        0
    ]
    from paperpath.services import steps

    locked = steps.quiz_lock(c, q["path_node_id"])  # a primary paper's passes come first (M10a)
    if locked and not submitted:
        questions = []
    nxt = _next_spine(c, n)
    return {
        "id": q["id"],
        "status": q["status"],
        "error": q["error"],
        "job_id": q["job_id"],
        "score": q["score"],
        "passed": q["score"] is not None and q["score"] >= PASS,
        "pass_mark": PASS,
        "attempt": s["attempt_no"] if s else total,
        "attempts": total,
        "created_at": q["created_at"],
        "completed_at": q["completed_at"],
        "node": {
            "id": n["id"],
            "status": n["status"],
            "path_id": n["path_id"],
            "path_title": n["path_title"],
            "paper_id": n["paper_id"],
            "title": n["title"],
            "spine": bool(n["is_on_spine"]),
        },
        "require_pass": require_pass(c, n["require_pass"]),
        "next": nxt,
        "locked": locked if not submitted else None,
        "questions": questions,
        "cards_added": c.execute(
            "SELECT COUNT(*) FROM review_cards WHERE source_kind = 'quiz' AND source_id IN "
            "(SELECT id FROM quiz_questions WHERE quiz_id = ?)",
            (quiz_id,),
        ).fetchone()[0]
        if submitted
        else 0,
    }


def _next_spine(c: sqlite3.Connection, n: dict[str, Any]) -> dict[str, Any] | None:
    r = c.execute(
        "SELECT n.id, n.status, p.title, n.paper_id FROM path_nodes n JOIN papers p ON p.id = n.paper_id "
        "WHERE n.path_id = ? AND n.is_on_spine = 1 AND n.order_idx > ? ORDER BY n.order_idx LIMIT 1",
        (n["path_id"], n["order_idx"] or 0),
    ).fetchone()
    return {"id": r[0], "status": r[1], "title": r[2], "paper_id": r[3]} if r else None


def require_open(c: sqlite3.Connection, node_id: str) -> None:
    """The quiz gate for a primary paper (M10a): taking, answering, submitting and retaking need the passes."""
    from paperpath.services import steps

    try:
        steps.require_quiz_open(c, node_id)
    except steps.StepsError as e:
        raise QuizError(str(e), e.status) from None


def save_answer(c: sqlite3.Connection, quiz_id: str, question_id: str, response: str) -> None:
    q = _quiz(c, quiz_id)
    require_open(c, q["path_node_id"])
    if q["status"] != "ready":
        raise QuizError(
            "This quiz can't take answers now."
            if q["status"] != "submitted"
            else "This quiz is already submitted."
        )
    if not c.execute(
        "SELECT 1 FROM quiz_questions WHERE id = ? AND quiz_id = ?", (question_id, quiz_id)
    ).fetchone():
        raise QuizError("No such question.", 404)
    s = _session(c, quiz_id)
    assert s is not None
    s["draft"][question_id] = response[:4000]
    c.execute("UPDATE quiz_sessions SET draft_json = ? WHERE id = ?", (json.dumps(s["draft"]), s["id"]))


async def submit(db: Any, quiz_id: str, answers: dict[str, str], run_agent: RunAgent) -> dict[str, Any]:
    """Grade, record, make cards for misses, update mastery and points, and unlock what follows."""
    with db.read() as c:
        q = _quiz(c, quiz_id)
        if q["status"] != "ready":
            raise QuizError(
                "This quiz is already submitted."
                if q["status"] == "submitted"
                else "This quiz isn't ready yet."
            )
        require_open(c, q["path_node_id"])
        n = node(c, q["path_node_id"])
        s = _session(c, quiz_id)
        assert s is not None
        resp = {**s["draft"], **{k: v[:4000] for k, v in answers.items()}}
        qs = [
            dict(
                zip(
                    ("id", "idx", "kind", "prompt", "options", "key", "rubric", "concept_id", "page"),
                    r,
                    strict=True,
                )
            )
            for r in c.execute(
                "SELECT id, idx, qtype, prompt, options_json, answer_key_json, rubric, concept_id, source_page "
                "FROM quiz_questions WHERE quiz_id = ? ORDER BY idx",
                (quiz_id,),
            )
        ]
    results: dict[str, dict[str, Any]] = {}
    to_grade = []
    for x in qs:
        key = json.loads(x["key"] or "{}")
        r = (resp.get(x["id"]) or "").strip()
        if x["kind"] == "mcq":
            opts = json.loads(x["options"] or "[]")
            ok = r.isdigit() and int(r) == key.get("correct")
            right = opts[key.get("correct", 0)] if opts else ""
            results[x["id"]] = {
                "score": 1.0 if ok else 0.0,
                "feedback": ("Correct. " if ok else f"Not quite: the answer is “{right}”. ")
                + key.get("answer", ""),
                "misconception": "",
            }
        elif not r:
            results[x["id"]] = {"score": 0.0, "feedback": "No answer given.", "misconception": ""}
        else:
            to_grade.append(x)
    if to_grade:
        items = [
            {
                "n": i + 1,
                "page": x["page"],
                "prompt": x["prompt"],
                "key": json.loads(x["key"] or "{}").get("answer", ""),
                "rubric": x["rubric"] or "",
                "response": resp.get(x["id"], ""),
            }
            for i, x in enumerate(to_grade)
        ]
        deps = QuizDeps(
            paper=PaperCtx(paper_id=n["paper_id"], title=n["title"] or ""),
            input=Input.model_validate({"items": items}),
        )
        out = await run_agent("quiz_grade", deps)
        by_n = {g.n: g for g in out.grades}
        for i, x in enumerate(to_grade):
            g = by_n.get(i + 1)
            if g is None:
                raise QuizError("The grader skipped an answer. Submit again to retry.", 502)
            results[x["id"]] = {
                "score": round(max(0.0, min(1.0, g.score)), 2),
                "feedback": g.feedback,
                "misconception": g.misconception,
            }
    score = round(sum(r["score"] for r in results.values()) / max(1, len(qs)), 3)
    now = _now()
    async with db.write() as c:
        q2 = _quiz(c, quiz_id)
        if q2["status"] != "ready":
            raise QuizError("This quiz is already submitted.")
        for x in qs:
            r = results[x["id"]]
            c.execute(
                "INSERT INTO quiz_attempts(id, session_id, question_id, response, score, feedback, misconception, graded_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    f"qa-{uuid.uuid4().hex[:12]}",
                    s["id"],
                    x["id"],
                    resp.get(x["id"], ""),
                    r["score"],
                    r["feedback"],
                    r["misconception"] or None,
                    now,
                ),
            )
            if x["concept_id"]:
                mastery.observe(c, int(x["concept_id"]), r["score"], "quiz", now)
            if r["score"] < MISS:
                key = json.loads(x["key"] or "{}")
                front = x["prompt"]
                back = key.get("answer", "")
                if x["kind"] == "mcq":
                    opts = json.loads(x["options"] or "[]")
                    front += "\n" + "\n".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(opts))
                    back = f"{'ABCD'[key.get('correct', 0)]}. {opts[key.get('correct', 0)]}\n{back}"
                fsrs.create(
                    c,
                    source_kind="quiz",
                    source_id=x["id"],
                    front=front,
                    back=back,
                    concept_id=x["concept_id"],
                    paper_id=n["paper_id"],
                    page=x["page"],
                )
        c.execute(
            "UPDATE quiz_sessions SET score = ?, submitted_at = ?, draft_json = ? WHERE id = ?",
            (score, now, json.dumps(resp), s["id"]),
        )
        c.execute(
            "UPDATE quizzes SET status = 'submitted', score = ?, completed_at = ? WHERE id = ?",
            (score, now, quiz_id),
        )
        from paperpath.services.carry import record_quiz

        record_quiz(c, n["paper_id"], score, n.get("path_title"))  # outlives this node (M8 carry-over)
        passed = score >= PASS
        if passed:
            new_status = "done"
        elif require_pass(c, n["require_pass"]):
            new_status = "retake"
        else:
            new_status = "needs_review"
        if (
            n["status"] not in COMPLETE or passed
        ):  # a later pass clears "needs review"; a fail never undoes "done"
            c.execute("UPDATE path_nodes SET status = ? WHERE id = ?", (new_status, n["id"]))
        points = streak.record(
            c,
            "quiz",
            5 + 10 * score,
            f"quiz:{n['id']}:first_completion",
            paper_id=n["paper_id"],
            path_id=n["path_id"],
        )
        fetch = refresh_unlocks(c, n["path_id"])
        jobs = [queue.enqueue(c, "paper_fetch", {"paper_id": pid}) for pid in fetch]
        c.execute("UPDATE paths SET updated_at = ? WHERE id = ?", (now, n["path_id"]))
        out = view(c, quiz_id)
    out["points"] = points
    out["fetch_jobs"] = jobs
    return out
