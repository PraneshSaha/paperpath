"""Open problems (build step 9) and the Socratic stage (PLAN §7.3, docs/phases/M6.md §1.4–1.6).

Mining runs as a job after finalise: the frontier papers, surveys from the candidate pool and the last
spine stage, read from their limitations / future-work / conclusion sections when a PDF is parsed (the
abstract and TL;DR otherwise). The problems stay hidden until the session's assessment.

A session: your first answer → the opponent's challenge (streamed) → your reply → … → "I'm done" or the
turn limit → the assessment (rubric 1–5) → the reveal, +15 points once per path.

The debate runs on the discussion engine (M10-3): turns stream as discussion.delta / discussion.turn /
discussion.error, tagged with the session's discussion_id.
socratic.changed {status, path_id, session_id?, discussion_id?}: mining finished, assessing, assessed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from paperpath.agents.deps import DebateCtx, Input, OpenProblemsDeps, PathCtx, SocraticDeps
from paperpath.services import paper_text, streak

log = logging.getLogger(__name__)

MIN_TURNS, MAX_TURNS = 4, 8
DONE_STATES = ("done", "needs_review")
SECTION_HINTS = (
    "limitation",
    "future",
    "open problem",
    "open question",
    "challenge",
    "discussion",
    "conclusion",
)
RunAgent = Callable[[str, Any], Awaitable[Any]]


class OPError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _j(v: str | None, d: Any = None) -> Any:
    return json.loads(v) if v else d


def _path(c: sqlite3.Connection, path_id: str) -> dict[str, Any]:
    r = c.execute(
        "SELECT id, title, status, op_status, op_error, input_json FROM paths WHERE id = ?", (path_id,)
    ).fetchone()
    if r is None:
        raise OPError("That path doesn't exist.", 404)
    return {
        "id": r[0],
        "title": r[1] or "",
        "status": r[2],
        "op_status": r[3],
        "op_error": r[4],
        "input": _j(r[5], {}),
    }


# ---- mining -------------------------------------------------------------------------------------------
def queue_mining(c: sqlite3.Connection, path_id: str) -> str | None:
    """Queue the miner unless it's already going. Returns the job id."""
    from paperpath.jobs import queue

    p = _path(c, path_id)
    if p["op_status"] == "mining":
        return None
    jid = queue.enqueue(c, "open_problems", {"path_id": path_id})
    c.execute(
        "UPDATE paths SET op_status = 'mining', op_job_id = ?, op_error = NULL WHERE id = ?", (jid, path_id)
    )
    return jid


def _sources(c: sqlite3.Connection, path_id: str) -> list[dict[str, Any]]:
    """Frontier papers, surveys and the last spine stage (at most 10), with the text to read."""
    from paperpath.services import library

    rows = c.execute(
        "SELECT n.paper_id, n.kind, n.stage_idx, n.is_on_spine, p.title, p.year, p.abstract, p.tldr FROM path_nodes n "
        "JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? ORDER BY n.stage_idx DESC, n.order_idx",
        (path_id,),
    ).fetchall()
    last_stage = max((r[2] for r in rows if r[3]), default=0)
    picked: dict[int, dict[str, Any]] = {}
    for pid, kind, st, spine, title, year, abstract, tldr in rows:
        role = "frontier" if kind == "frontier" else "survey" if re.search(r"\b(survey|review|overview)\b", title or "", re.I) else (
            "recent" if spine and st == last_stage else None
        )  # fmt: skip
        if role:
            picked[pid] = {
                "paper_id": pid,
                "kind": role,
                "title": title,
                "year": year,
                "abstract": abstract,
                "tldr": tldr,
            }
    for pid, title, year, abstract, tldr in c.execute(
        "SELECT p.id, p.title, p.year, p.abstract, p.tldr FROM candidate_pool cp JOIN papers p ON p.id = cp.paper_id "
        "WHERE cp.path_id = ? AND (lower(p.title) LIKE '%survey%' OR lower(p.title) LIKE '%review%') ORDER BY cp.score DESC LIMIT 3",
        (path_id,),
    ):
        picked.setdefault(
            pid,
            {
                "paper_id": pid,
                "kind": "survey",
                "title": title,
                "year": year,
                "abstract": abstract,
                "tldr": tldr,
            },
        )
    out = sorted(
        picked.values(),
        key=lambda x: ({"frontier": 0, "survey": 1, "recent": 2}[x["kind"]], -(x["year"] or 0)),
    )[:10]
    for i, p in enumerate(out, 1):
        p["key"] = f"P{i}"
        text, where = "", "abstract"
        f = library.current_file(c, p["paper_id"])
        if f and f.get("parse_status") in ("parsed", "partial"):
            try:
                secs = paper_text.sections(c, int(f["id"]))
                hits = [s for s in secs if any(h in (s["title"] or "").lower() for h in SECTION_HINTS)]
                text = "\n".join(paper_text.section_text(f, s, secs)[:2500] for s in hits[:3])
                where = "sections: " + ", ".join(s["title"] for s in hits[:3]) if text else where
            except Exception:
                log.debug("no sections for %s", p["paper_id"], exc_info=True)
        if not text:
            text = "\n".join(x for x in (p["abstract"], p["tldr"]) if x)
        p["text"] = text[:6000] or "(no text available)"
        p["read_from"] = where
    return out


async def mine(db: Any, path_id: str, run_agent: RunAgent) -> int:
    with db.read() as c:
        p = _path(c, path_id)
        papers = _sources(c, path_id)
    if not papers:
        raise OPError("This path has no frontier or survey papers to read open problems from.")
    deps = OpenProblemsDeps(
        path=PathCtx(title=p["title"]),
        input=Input(papers=[{k: x[k] for k in ("key", "kind", "title", "year", "text")} for x in papers]),  # type: ignore[call-arg]
    )
    out = await run_agent("open_problems", deps)
    by_key = {x["key"]: x for x in papers}

    def refs(keys: list[str]) -> list[dict[str, Any]]:
        return [{"paper_id": by_key[k]["paper_id"], "title": by_key[k]["title"], "year": by_key[k]["year"], "kind": by_key[k]["kind"],
                 "read_from": by_key[k]["read_from"]} for k in dict.fromkeys(keys) if k in by_key]  # fmt: skip

    probs = [x for x in out.problems if refs(x.sources)]
    if not probs:
        raise OPError("The model's open problems didn't cite any of the papers. Try again, or another model.")
    async with db.write() as c:
        c.execute("DELETE FROM open_problems WHERE path_id = ? AND is_revealed = 0", (path_id,))
        for i, x in enumerate(probs):
            c.execute(
                "INSERT INTO open_problems(id, path_id, statement, why_hard, sources_json, attacked_by_json, is_revealed, order_idx, created_at) "
                "VALUES (?,?,?,?,?,?,0,?,?)",
                (f"op-{uuid.uuid4().hex[:12]}", path_id, x.statement.strip(), x.why_hard.strip(), json.dumps(refs(x.sources)),
                 json.dumps(refs(x.attacked_by)), i, _now()),
            )  # fmt: skip
        c.execute("UPDATE paths SET op_status = 'ready', op_error = NULL WHERE id = ?", (path_id,))
    return len(probs)


def problems(c: sqlite3.Connection, path_id: str, *, hidden_too: bool = False) -> list[dict[str, Any]]:
    rows = c.execute(
        "SELECT id, statement, why_hard, sources_json, attacked_by_json, is_revealed, child_path_id FROM open_problems "
        "WHERE path_id = ? ORDER BY order_idx, created_at",
        (path_id,),
    ).fetchall()
    bank = {
        k: i
        for k, i in c.execute(
            "SELECT source_key, id FROM research_items WHERE path_id = ? AND source_key LIKE 'op:%'",
            (path_id,),
        )
    }
    return [
        {
            "id": r[0],
            "n": i + 1,
            "statement": r[1],
            "why_hard": r[2],
            "sources": _j(r[3], []),
            "attacked_by": _j(r[4], []),
            "revealed": bool(r[5]),
            "child_path_id": r[6],
            "bank_item_id": bank.get(f"op:{r[0]}"),  # M8: already in Questions
        }
        for i, r in enumerate(rows)
        if hidden_too or r[5]
    ]


# ---- the stage ----------------------------------------------------------------------------------------
def unlock_state(c: sqlite3.Connection, path_id: str) -> dict[str, Any]:
    spine = c.execute(
        "SELECT n.status, p.title FROM path_nodes n LEFT JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? AND n.is_on_spine = 1 "
        "ORDER BY n.stage_idx, n.order_idx",
        (path_id,),
    ).fetchall()
    left = [t for st, t in spine if st not in DONE_STATES]
    return {
        "unlocked": bool(spine) and not left,
        "spine_total": len(spine),
        "spine_left": len(left),
        "next_title": left[0] if left else None,
    }


def _session(c: sqlite3.Connection, sid: str) -> dict[str, Any]:
    """A session; its transcript and turn count come from its discussion (M10-3)."""
    r = c.execute(
        "SELECT id, path_id, initial_answer, discussion_id, assessment_json, status, points_awarded, "
        "created_at, completed_at FROM socratic_sessions WHERE id = ?",
        (sid,),
    ).fetchone()
    if r is None:
        raise OPError("That session doesn't exist.", 404)
    transcript, turns = _debate(c, r[3])
    return {"id": r[0], "path_id": r[1], "initial_answer": r[2], "discussion_id": r[3], "assessment": _j(r[4]),
            "status": r[5], "turns": turns, "transcript": transcript, "points_awarded": r[6], "created_at": r[7],
            "completed_at": r[8]}  # fmt: skip


def _debate(c: sqlite3.Connection, did: str | None) -> tuple[list[dict[str, str]], int]:
    """(the transcript as {who, text}, the opponent's answered turns). A stopped or failed opponent turn
    isn't shown and doesn't count; learner messages in a row (a reply after a Stop) read as one."""
    from paperpath.services import discussions as ds

    if not did:
        return [], 0
    out: list[dict[str, str]] = []
    n = 0
    for t in ds.turns(c, did):
        if t["speaker"] == "learner":
            if out and out[-1]["who"] == "learner":
                out[-1] = {"who": "learner", "text": out[-1]["text"] + "\n\n" + t["text"]}
            else:
                out.append({"who": "learner", "text": t["text"]})
        elif t["status"] == "ok":
            out.append({"who": "opponent", "text": t["text"]})
            n += 1
    return out, n


def stage(c: sqlite3.Connection, path_id: str, running: set[str] | None = None) -> dict[str, Any]:
    """`running`: the discussion ids with a turn going, and the sessions being assessed."""
    p = _path(c, path_id)
    st = unlock_state(c, path_id)
    s = c.execute(
        "SELECT id FROM socratic_sessions WHERE path_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (path_id,),
    ).fetchone()
    sess = _session(c, s[0]) if s else None
    if sess:
        sess["running"] = bool(running and (sess["discussion_id"] in running or sess["id"] in running))
    hidden = problems(c, path_id, hidden_too=True)
    return {
        "path_id": path_id, "title": p["title"], "path_status": p["status"], **st,
        "prompt": f"Based on everything you've read, what are the main open problems in {p['title']}, and why are they hard?",
        "mining": {"status": p["op_status"], "error": p["op_error"], "count": len(hidden)},
        "session": sess, "min_turns": MIN_TURNS, "max_turns": MAX_TURNS,
        "problems": [x for x in hidden if x["revealed"]],
    }  # fmt: skip


def _papers_ctx(c: sqlite3.Connection, path_id: str) -> list[dict[str, Any]]:
    out = []
    for title, year, tldr, abstract in c.execute(
        "SELECT p.title, p.year, p.tldr, p.abstract FROM path_nodes n JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? "
        "ORDER BY n.stage_idx, n.order_idx LIMIT 30",
        (path_id,),
    ):
        summary = (tldr or (abstract or "")[:240]).strip()
        out.append({"title": title, "year": year, "summary": summary})
    return out


class Socratic:
    """The open-problems debate on the discussion engine (M10-3): a `socratic` discussion with the hidden
    Opponent. This class keeps the debate's own rules (the gate, the turn limits, the closing turn, the
    assessment, points and the reveal) and is the engine's hook for that kind."""

    spec = "socratic"
    role = "socratic"

    def __init__(self, rt: Any) -> None:
        from paperpath.services import discussions as ds

        self.rt = rt
        self.engine = ds.service(rt)
        self.engine.hooks["socratic"] = self
        self.tasks: dict[str, asyncio.Task[Any]] = {}  # assessments started by "I'm done", per session

    def running(self) -> set[str]:
        """Discussion ids with an opponent turn going, and session ids being assessed."""
        return self.engine.running() | {k for k, t in self.tasks.items() if not t.done()}

    def _busy(self, s: dict[str, Any]) -> bool:
        return s["discussion_id"] in self.engine.running() or s["id"] in self.running()

    async def start(self, path_id: str, answer: str) -> str:
        from paperpath.services import discussions as ds

        answer = answer.strip()
        if len(answer) < 40:
            raise OPError("Write a few sentences first: what is still unsolved, and why is it hard?", 422)
        with self.rt.db.read() as c:
            p = _path(c, path_id)
            if p["status"] != "active" and p["status"] != "completed":
                raise OPError("Finalise the path first.")
            if not unlock_state(c, path_id)["unlocked"]:
                raise OPError("The open-problems stage opens once every spine paper's quiz is done.")
            if p["op_status"] != "ready":
                raise OPError("The open problems are still being gathered. Try again in a minute.")
            live = c.execute(
                "SELECT id FROM socratic_sessions WHERE path_id = ? AND status = 'debating'", (path_id,)
            ).fetchone()
        if live:
            raise OPError("A session is already going on this path.")
        sid = f"soc-{uuid.uuid4().hex[:12]}"
        async with self.rt.db.write() as c:
            did = ds.create_socratic(c, path_id, p["title"])
            c.execute(
                "INSERT INTO socratic_sessions(id, path_id, initial_answer, discussion_id, status, turns, created_at) "
                "VALUES (?,?,?,?, 'debating', 0, ?)",
                (sid, path_id, answer, did, _now()),
            )
            opp = ds.opponent(c, did)
        await self.engine.say(did, answer, opp)
        return sid

    async def reply(self, sid: str, text: str) -> None:
        text = text.strip()
        if not text:
            raise OPError("Write a reply, or press I'm done.", 422)
        await self._say(sid, text)

    async def again(self, sid: str) -> None:
        """Ask again: re-run the opponent on the learner's last message (after a Stop or a failure)."""
        with self.rt.db.read() as c:
            s = _session(c, sid)
        if s["transcript"] and s["transcript"][-1]["who"] != "learner":
            raise OPError("The opponent has already answered. Reply to go on.")
        await self._say(sid, None)

    async def _say(self, sid: str, text: str | None) -> None:
        from paperpath.services import discussions as ds

        with self.rt.db.read() as c:
            s = _session(c, sid)
            opp = ds.opponent(c, s["discussion_id"]) if s["discussion_id"] else None
        if s["status"] != "debating" or opp is None:
            raise OPError("This session is over.")
        if self._busy(s):
            raise OPError("Wait for the opponent to finish.")
        try:
            await self.engine.say(s["discussion_id"], text, opp)
        except ds.DiscussionError as e:
            raise OPError(str(e), e.status) from None

    async def stop(self, sid: str) -> bool:
        """Stop the opponent's turn. It isn't shown and doesn't count (its tokens do); Ask again re-runs it."""
        with self.rt.db.read() as c:
            s = _session(c, sid)
        return bool(s["discussion_id"]) and await self.engine.stop(s["discussion_id"])

    async def stop_all(self) -> None:
        """Opponent turns end with the engine's stop_all; assessments run to the end or fail cleanly."""

    # ---- the engine's hook for the socratic kind ------------------------------------------------------
    def deps(self, c: sqlite3.Connection, d: dict[str, Any], all_turns: list[dict[str, Any]]) -> SocraticDeps:
        """The opponent is given the papers, the hidden problems and the whole debate on every turn (no
        conversation store: the transcript is its memory)."""
        from paperpath.services import discussions as ds

        p = _path(c, d["path_id"])
        hidden = problems(c, d["path_id"], hidden_too=True)
        _, done = _debate(c, d["id"])
        turn = done + 1
        tr, omitted = ds.transcript_for(all_turns, None)
        return SocraticDeps(
            path=PathCtx(title=p["title"]),
            debate=DebateCtx(turn=turn, min_turns=MIN_TURNS, max_turns=MAX_TURNS, closing=turn >= MAX_TURNS),
            input=Input(papers=_papers_ctx(c, d["path_id"]), transcript=tr, omitted=omitted,  # type: ignore[call-arg]
                        problems=[{"n": x["n"], "statement": x["statement"], "why_hard": x["why_hard"]} for x in hidden]),
            services=self.rt,
        )  # fmt: skip

    async def after_turn(self, did: str, row: dict[str, Any]) -> None:
        """The closing turn goes straight on to the assessment."""
        if row["status"] != "ok":
            return
        with self.rt.db.read() as c:
            r = c.execute("SELECT id FROM socratic_sessions WHERE discussion_id = ?", (did,)).fetchone()
            turns = _debate(c, did)[1]
        if r and turns >= MAX_TURNS:
            await self._assess(r[0])

    async def done(self, sid: str) -> None:
        """I'm done: straight to the assessment."""
        with self.rt.db.read() as c:
            s = _session(c, sid)
        if s["status"] != "debating":
            raise OPError("This session is over.")
        if self._busy(s):
            raise OPError("Wait for the opponent to finish.")
        self.tasks[sid] = asyncio.create_task(self._assess(sid))

    async def _assess(self, sid: str) -> None:
        bus, db = self.rt.bus, self.rt.db
        async with db.write() as c:
            c.execute("UPDATE socratic_sessions SET status = 'assessing' WHERE id = ?", (sid,))
            s = _session(c, sid)
            p = _path(c, s["path_id"])
            hidden = problems(c, s["path_id"], hidden_too=True)
        bus.publish(
            "socratic.changed",
            session_id=sid,
            discussion_id=s["discussion_id"],
            path_id=s["path_id"],
            status="assessing",
        )
        deps = SocraticDeps(
            path=PathCtx(title=p["title"]),
            input=Input(problems=[{"n": x["n"], "statement": x["statement"]} for x in hidden],  # type: ignore[call-arg]
                        transcript=[{"who": "Learner" if t["who"] == "learner" else "Opponent", "text": t["text"]} for t in s["transcript"]]),
        )  # fmt: skip
        try:
            out = (await self.rt.factory.run("socratic_assess", deps)).output
        except Exception as e:
            from paperpath.services.agent_runs import error_message

            async with db.write() as c:
                c.execute("UPDATE socratic_sessions SET status = 'debating' WHERE id = ?", (sid,))
            bus.publish(
                "socratic.error",
                session_id=sid,
                message=error_message(e) + " Press I'm done to try the assessment again.",
            )
            return
        a = out.model_dump()
        a["missed"] = [n for n in a.get("missed", []) if 1 <= n <= len(hidden)]
        a["total"] = sum(
            a[k]["score"] for k in ("coverage", "depth", "evidence", "calibration", "originality")
        )
        async with db.write() as c:
            got = streak.record(
                c,
                "open_problems",
                streak.POINTS["open_problems"],
                f"open_problems:{s['path_id']}",
                path_id=s["path_id"],
            )
            c.execute("UPDATE socratic_sessions SET status = 'assessed', assessment_json = ?, points_awarded = ?, completed_at = ? WHERE id = ?",
                      (json.dumps(a), got, _now(), sid))  # fmt: skip
            c.execute("UPDATE open_problems SET is_revealed = 1 WHERE path_id = ?", (s["path_id"],))
        bus.publish(
            "socratic.changed",
            session_id=sid,
            discussion_id=s["discussion_id"],
            path_id=s["path_id"],
            status="assessed",
        )
        if got:
            bus.publish("habit.changed", kind="open_problems", points=got)


# ---- Extend: child paths ------------------------------------------------------------------------------
def extend_topic(
    c: sqlite3.Connection, path_id: str, kind: str, ref: str | None
) -> tuple[str, dict[str, Any]]:
    """→ (topic, options) for a child path of this one."""
    p = _path(c, path_id)
    base = (p["input"] or {}).get("topic") or p["title"]
    if kind == "frontier":
        return base, {"frontier_months": 12}
    if kind == "deeper":
        r = c.execute(
            "SELECT DISTINCT stage_title FROM path_nodes WHERE path_id = ? AND stage_idx = ?",
            (path_id, int(ref or 0)),
        ).fetchone()
        if r is None or not r[0]:
            raise OPError("That stage doesn't exist.", 404)
        row = c.execute("SELECT stages_json FROM paths WHERE id = ?", (path_id,)).fetchone()
        stages = _j(row[0] if row else None, []) or []
        i = int(ref or 0)
        approach = (stages[i] or {}).get("approach", "") if 0 <= i < len(stages) else ""
        inp = p["input"] or {}
        keep = {k: inp[k] for k in ("recency", "from_year", "keep_foundations") if k in inp}
        if approach:  # a map's stage is one family of approaches: the deeper path is a map of that family
            return f"{approach} (one family of approaches in {base})", keep
        return f"{r[0]} (going deeper, after {base})", keep
    if kind == "weak_concept":
        r = c.execute("SELECT name FROM concepts WHERE id = ?", (int(ref or 0),)).fetchone()
        if r is None:
            raise OPError("That concept doesn't exist.", 404)
        return f"{r[0]} (in {base})", {}
    if kind == "open_problem":
        r = c.execute(
            "SELECT statement, is_revealed, child_path_id FROM open_problems WHERE id = ? AND path_id = ?",
            (ref, path_id),
        ).fetchone()
        if r is None:
            raise OPError("That open problem doesn't exist.", 404)
        if not r[1]:
            raise OPError("Open problems are revealed at the end of the open-problems stage.")
        if r[2]:
            raise OPError("There's already a path for this problem.")
        return r[0], {"frontier_months": 24}
    raise OPError("Unknown kind of extension.", 422)
