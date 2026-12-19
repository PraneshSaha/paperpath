"""Group discussions with your research agents (docs/phases/M10.md §10.2 Discussions).

A discussion is about an experiment, a question, or the journal over a range of dates. The learner writes
a message; the addressed agents (everyone, or the @mentioned ones, in member order) answer it, for 1–3
rounds. Each agent turn is one `research_agent` run with the agent's tool groups added, streamed on the
bus, and recorded (text, tool calls, tokens) as a `discussion_turns` row.

Caps hold whatever happens: a discussion's token cap is summed from `agent_runs` by discussion (failed,
cancelled and nested runs included); each turn may use only what is left; a message gets at most 3 rounds
and 12 agent turns. Everything the agents see (the context, every turn) is untrusted, each turn in its
own escaped <turn> tag. No tool changes the journal, experiments, runs or the question bank.

The Socratic debate (M10-3) runs on this engine too: a `socratic` discussion with the hidden Opponent as
its only member. A kind with a hook (`Discussions.hooks`) builds its own spec and deps for each turn and
hears about every finished turn; the gate, turn limits and assessment stay in services/open_problems.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from paperpath.agents.deps import AgentCtx, DiscussionCtx, DiscussionDeps, DiscussionScope, Input
from paperpath.services import agent_runs, research
from paperpath.services import agents as ag

log = logging.getLogger(__name__)

KINDS = ("experiment", "question", "journal")
PRESETS = ("look_back",)  # a journal discussion the Reviewer leads (M10-4)
REVIEWER_ID = "ag-reviewer"
MAX_ROUNDS = 3
MAX_TURNS = 12  # agent turns per message
MAX_MEMBERS = 6
CONTEXT_WORDS = 6000
TRANSCRIPT_WORDS = 12000
MIN_LEFT = 2000  # a turn needs at least this many tokens left under the cap
LEARNER = "Learner"


class DiscussionError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _words_cap(text: str, n: int) -> str:
    words = text.split(" ")
    return text if len(words) <= n else " ".join(words[:n]) + " … (cut here; the tools have the rest)"


# ---- escaping: a turn can't close its tag or forge another -------------------------------------------
_TAG = re.compile(r"<(/?)(turn|transcript)", re.I)


def escape(text: str) -> str:
    return _TAG.sub(lambda m: f"<{m[1]}{m[2]}_", text)


def speaker_attr(name: str) -> str:
    return re.sub(r"[^\w .'-]", "", name)[:60] or "Agent"


# ---- who speaks ---------------------------------------------------------------------------------------
def mentions(text: str) -> list[str]:
    return [h.lower() for h in re.findall(r"(?<![\w@])@([A-Za-z0-9]+)", text)]


def speakers_for(text: str, members: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(who answers, in member order; handles mentioned that aren't members). No mention, or @all:
    everyone. Deleted agents never speak."""
    live = [m for m in members if not m.get("deleted_at")]
    hs = mentions(text)
    if not hs or "all" in hs:
        return live, []
    picked = [m for m in live if m["handle"] in hs]
    known = {m["handle"] for m in live}
    return picked, [h for h in dict.fromkeys(hs) if h not in known]


def plan(speakers: list[dict[str, Any]], rounds: int) -> list[tuple[dict[str, Any], int]]:
    """(agent, round) in speaking order: each round every speaker once, at most MAX_TURNS in all."""
    rounds = max(1, min(MAX_ROUNDS, rounds))
    return [(a, r) for r in range(1, rounds + 1) for a in speakers][:MAX_TURNS]


# ---- records ------------------------------------------------------------------------------------------
_D_COLS = "id, title, kind, experiment_id, item_id, path_id, range_from, range_to, preset, token_cap, created_at, updated_at, deleted_at"


def _disc(c: sqlite3.Connection, did: str, *, socratic_ok: bool = False) -> dict[str, Any]:
    """A discussion. The generic routes never reach a Socratic one (it lives on its path's page)."""
    r = c.execute(f"SELECT {_D_COLS} FROM discussions WHERE id = ?", (did,)).fetchone()
    if r is None or r[12]:
        raise DiscussionError("No such discussion.", 404)
    d = dict(zip([x.strip() for x in _D_COLS.split(",")], r, strict=True))
    if d["kind"] == "socratic" and not socratic_ok:
        raise DiscussionError("The Socratic debate lives on its path's open-problems page.", 404)
    return d


def members(c: sqlite3.Connection, did: str) -> list[dict[str, Any]]:
    rows = c.execute(
        "SELECT a.id, a.name, a.handle, a.color, a.speciality, a.provider_id, a.tools_json, a.deleted_at, a.builtin, a.spec "
        "FROM discussion_members m JOIN agents a ON a.id = m.agent_id WHERE m.discussion_id = ? ORDER BY m.order_idx",
        (did,),
    ).fetchall()
    return [{"id": r[0], "name": r[1], "handle": r[2], "color": r[3], "speciality": r[4], "provider_id": r[5],
             "tools": json.loads(r[6] or "[]"), "deleted_at": r[7], "builtin": bool(r[8]), "spec": r[9]} for r in rows]  # fmt: skip


def paper_ids(c: sqlite3.Connection, did: str) -> list[int]:
    return [r[0] for r in c.execute("SELECT paper_id FROM discussion_papers WHERE discussion_id = ?", (did,))]


def tokens_used(c: sqlite3.Connection, did: str) -> int:
    r = c.execute(
        "SELECT COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) FROM agent_runs WHERE discussion_id = ?",
        (did,),
    ).fetchone()
    return int(r[0])


def cost_used(c: sqlite3.Connection, did: str) -> float | None:
    r = c.execute("SELECT SUM(cost_usd) FROM agent_runs WHERE discussion_id = ?", (did,)).fetchone()
    return float(r[0]) if r[0] is not None else None


_T_COLS = "t.id, t.seq, t.speaker, t.agent_id, t.agent_name, t.model, t.text, t.tools_json, t.status, t.error, t.input_tokens, t.output_tokens, t.cost_usd, t.created_at, a.color, a.handle"


def _turn(r: Any) -> dict[str, Any]:
    return {"id": r[0], "seq": r[1], "speaker": r[2], "agent_id": r[3], "agent_name": r[4], "model": r[5],
            "text": r[6], "tools": json.loads(r[7] or "[]"), "status": r[8], "error": r[9],
            "input_tokens": r[10], "output_tokens": r[11], "cost_usd": r[12], "created_at": r[13],
            "color": r[14], "handle": r[15]}  # fmt: skip


def turns(c: sqlite3.Connection, did: str) -> list[dict[str, Any]]:
    rows = c.execute(
        f"SELECT {_T_COLS} FROM discussion_turns t LEFT JOIN agents a ON a.id = t.agent_id WHERE t.discussion_id = ? ORDER BY t.seq",
        (did,),
    ).fetchall()
    return [_turn(r) for r in rows]


def turn(c: sqlite3.Connection, tid: str) -> dict[str, Any]:
    r = c.execute(
        f"SELECT {_T_COLS} FROM discussion_turns t LEFT JOIN agents a ON a.id = t.agent_id WHERE t.id = ?",
        (tid,),
    ).fetchone()
    if r is None:
        raise DiscussionError("No such turn.", 404)
    return _turn(r)


def _about(c: sqlite3.Connection, d: dict[str, Any]) -> dict[str, Any]:
    """What it's about, for lists and the header."""
    if d["kind"] == "experiment":
        r = c.execute(
            "SELECT title, deleted_at FROM experiments WHERE id = ?", (d["experiment_id"],)
        ).fetchone()
        return {"label": r[0] if r else "experiment removed", "removed": not r or bool(r[1])}
    if d["kind"] == "question":
        r = c.execute("SELECT text, kind FROM research_items WHERE id = ?", (d["item_id"],)).fetchone()
        return {"label": r[0][:120] if r else "question removed", "removed": r is None,
                "item_kind": r[1] if r else None}  # fmt: skip
    return {"label": f"Journal, {d['range_from']} to {d['range_to']}", "removed": False}


def default_title(c: sqlite3.Connection, kind: str, target: str | None, rng: tuple[str, str] | None) -> str:
    if kind == "experiment":
        r = c.execute("SELECT title FROM experiments WHERE id = ?", (target,)).fetchone()
        return str(r[0]) if r else "Experiment"
    if kind == "question":
        r = c.execute("SELECT text FROM research_items WHERE id = ?", (target,)).fetchone()
        t = re.sub(r"\s+", " ", str(r[0] if r else "Question")).strip()
        return t if len(t) <= 80 else t[:79].rsplit(" ", 1)[0] + "…"
    assert rng
    a, b = date.fromisoformat(rng[0]), date.fromisoformat(rng[1])
    return f"Journal, {a:%-d %b} – {b:%-d %b %Y}"


def _range_label(rng: tuple[str, str]) -> str:
    a, b = date.fromisoformat(rng[0]), date.fromisoformat(rng[1])
    return f"{a:%-d %b} – {b:%-d %b %Y}"


def _papers_for(
    c: sqlite3.Connection, kind: str, target: str | None, rng: tuple[str, str] | None
) -> list[int]:
    args: tuple[Any, ...]
    if kind == "experiment":
        q, args = "SELECT paper_id FROM experiment_papers WHERE experiment_id = ?", (target,)
    elif kind == "question":
        q, args = "SELECT paper_id FROM research_item_papers WHERE item_id = ?", (target,)
    else:
        assert rng
        q = ("SELECT paper_id FROM journal_entries WHERE paper_id IS NOT NULL AND created_at >= ? AND created_at < date(?, '+1 day') "
             "UNION SELECT ep.paper_id FROM experiment_papers ep JOIN journal_entries j ON j.experiment_id = ep.experiment_id "
             "WHERE j.created_at >= ? AND j.created_at < date(?, '+1 day')")  # fmt: skip
        args = (rng[0], rng[1], rng[0], rng[1])
    return [r[0] for r in c.execute(q, args)][:40]


def create(
    c: sqlite3.Connection,
    *,
    kind: str,
    member_ids: list[str],
    experiment_id: str | None = None,
    item_id: str | None = None,
    range_from: str | None = None,
    range_to: str | None = None,
    title: str | None = None,
    preset: str | None = None,
) -> str:
    """Caller owns the transaction."""
    from paperpath.services import prefs

    if kind not in KINDS:
        raise DiscussionError("Discuss an experiment, a question or the journal.", 422)
    if preset is not None and (preset not in PRESETS or kind != "journal"):
        raise DiscussionError("Look back is for the journal over a range of dates.", 422)
    target: str | None = None
    rng: tuple[str, str] | None = None
    if kind == "experiment":
        r = c.execute("SELECT deleted_at FROM experiments WHERE id = ?", (experiment_id,)).fetchone()
        if r is None or r[0]:
            raise DiscussionError("That experiment doesn't exist.", 404)
        target = experiment_id
    elif kind == "question":
        if c.execute("SELECT 1 FROM research_items WHERE id = ?", (item_id,)).fetchone() is None:
            raise DiscussionError("That question doesn't exist.", 404)
        target = item_id
    else:
        try:
            a = date.fromisoformat(str(range_from)[:10])
            b = date.fromisoformat(str(range_to)[:10])
        except ValueError:
            raise DiscussionError("Pick the dates to discuss.", 422) from None
        if b < a or (b - a).days > 366:
            raise DiscussionError("Pick a range of up to a year, earliest date first.", 422)
        rng = (a.isoformat(), b.isoformat())
    ids = list(dict.fromkeys(member_ids))
    if preset == "look_back":  # the Reviewer leads, so it's always in and speaks first
        ids = [REVIEWER_ID, *[i for i in ids if i != REVIEWER_ID]]
    if not ids or len(ids) > MAX_MEMBERS:
        raise DiscussionError(f"Pick 1–{MAX_MEMBERS} agents.", 422)
    ok = {r[0] for r in c.execute(
        f"SELECT id FROM agents WHERE deleted_at IS NULL AND hidden = 0 AND id IN ({','.join('?' * len(ids))})", ids)}  # fmt: skip
    if missing := [i for i in ids if i not in ok]:
        raise DiscussionError(f"Unknown agent: {', '.join(missing)}.", 422)
    did = f"ds-{uuid.uuid4().hex[:12]}"
    now = _now()
    t = re.sub(r"\s+", " ", (title or "").strip())[:200] or (
        f"Look back: {_range_label(rng)}"
        if preset == "look_back" and rng
        else default_title(c, kind, target, rng)
    )
    c.execute(
        "INSERT INTO discussions(id, title, kind, experiment_id, item_id, range_from, range_to, preset, token_cap, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (did, t, kind, experiment_id if kind == "experiment" else None, item_id if kind == "question" else None,
         rng[0] if rng else None, rng[1] if rng else None, preset, int(prefs.get_pref(c, "discussion_token_cap")), now, now),
    )  # fmt: skip
    for i, aid in enumerate(ids):
        c.execute(
            "INSERT INTO discussion_members(discussion_id, agent_id, order_idx) VALUES (?,?,?)", (did, aid, i)
        )
    for pid in _papers_for(c, kind, target, rng):
        c.execute("INSERT OR IGNORE INTO discussion_papers(discussion_id, paper_id) VALUES (?,?)", (did, pid))
    return did


def create_socratic(c: sqlite3.Connection, path_id: str, title: str) -> str:
    """The discussion behind a new Socratic session: its path, the hidden Opponent. Caller owns the
    transaction."""
    from paperpath.services import prefs

    did = f"ds-{uuid.uuid4().hex[:12]}"
    now = _now()
    c.execute(
        "INSERT INTO discussions(id, title, kind, path_id, token_cap, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (did, title[:200] or "Open problems", "socratic", path_id, int(prefs.get_pref(c, "discussion_token_cap")), now, now),
    )  # fmt: skip
    c.execute(
        "INSERT INTO discussion_members(discussion_id, agent_id, order_idx) VALUES (?, ?, 0)",
        (did, OPPONENT_ID),
    )
    return did


OPPONENT_ID = "ag-opponent"


def opponent(c: sqlite3.Connection, did: str) -> dict[str, Any]:
    return next(m for m in members(c, did) if m["id"] == OPPONENT_ID)


def listing(
    c: sqlite3.Connection,
    *,
    experiment_id: str | None = None,
    item_id: str | None = None,
    paper_id: int | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Newest first. Hides discussions of removed experiments (as the journal does) and Socratic ones."""
    where = ["d.deleted_at IS NULL", "d.kind != 'socratic'",
             "(d.experiment_id IS NULL OR d.experiment_id NOT IN (SELECT id FROM experiments WHERE deleted_at IS NOT NULL))"]  # fmt: skip
    args: list[Any] = []
    for col, v in (("d.experiment_id", experiment_id), ("d.item_id", item_id), ("d.kind", kind)):
        if v:
            where.append(f"{col} = ?")
            args.append(v)
    if paper_id is not None:
        where.append("d.id IN (SELECT discussion_id FROM discussion_papers WHERE paper_id = ?)")
        args.append(paper_id)
    rows = c.execute(
        f"SELECT {', '.join('d.' + x.strip() for x in _D_COLS.split(','))}, "
        "(SELECT COUNT(*) FROM discussion_turns t WHERE t.discussion_id = d.id), "
        "EXISTS (SELECT 1 FROM journal_entries j WHERE j.discussion_id = d.id AND json_extract(j.source_json, '$.summary') = 1) "
        f"FROM discussions d WHERE {' AND '.join(where)} ORDER BY d.updated_at DESC LIMIT 200",
        args,
    ).fetchall()
    out = []
    for r in rows:
        d = dict(zip([x.strip() for x in _D_COLS.split(",")], r[:13], strict=True))
        ms = members(c, d["id"])
        out.append({"id": d["id"], "title": d["title"], "kind": d["kind"], "preset": d["preset"],
                    "experiment_id": d["experiment_id"], "item_id": d["item_id"],
                    "range_from": d["range_from"], "range_to": d["range_to"], "updated_at": d["updated_at"],
                    "turns": r[13], "written_up": bool(r[14]), "about": _about(c, d),
                    "members": [{"id": m["id"], "name": m["name"], "color": m["color"]} for m in ms]})  # fmt: skip
    return out


def view(c: sqlite3.Connection, did: str) -> dict[str, Any]:
    d = _disc(c, did)
    ms = members(c, did)
    for m in ms:
        m["model"] = ag.model_of(c, m)
    pids = paper_ids(c, did)
    papers = c.execute(
        f"SELECT id, title, year FROM papers WHERE id IN ({','.join('?' * len(pids))}) ORDER BY year, title", pids
    ).fetchall() if pids else []  # fmt: skip
    counts = None
    if d["kind"] == "journal":
        r = c.execute(
            "SELECT COUNT(*), COUNT(DISTINCT j.experiment_id) FROM journal_entries j LEFT JOIN experiments e ON e.id = j.experiment_id "
            "WHERE (e.id IS NULL OR e.deleted_at IS NULL) AND j.created_at >= ? AND j.created_at < date(?, '+1 day')",
            (d["range_from"], d["range_to"]),
        ).fetchone()
        counts = {"entries": r[0], "experiments": r[1]}
    return {**d, "about": _about(c, d), "members": ms, "counts": counts,
            "papers": [{"id": p[0], "title": p[1], "year": p[2]} for p in papers],
            "turns": turns(c, did), "tokens": tokens_used(c, did), "cost_usd": cost_used(c, did)}  # fmt: skip


def rename(c: sqlite3.Connection, did: str, title: str) -> None:
    _disc(c, did)
    t = re.sub(r"\s+", " ", title or "").strip()[:200]
    if not t:
        raise DiscussionError("Give it a title.", 422)
    c.execute("UPDATE discussions SET title = ?, updated_at = ? WHERE id = ?", (t, _now(), did))


def delete(c: sqlite3.Connection, did: str) -> None:
    _disc(c, did)
    c.execute("UPDATE discussions SET deleted_at = ?, updated_at = ? WHERE id = ?", (_now(), _now(), did))


def set_members(c: sqlite3.Connection, did: str, agent_ids: list[str]) -> None:
    """New members join at the end; removing one keeps its turns."""
    _disc(c, did)
    ids = list(dict.fromkeys(agent_ids))
    if not ids or len(ids) > MAX_MEMBERS:
        raise DiscussionError(f"A discussion has 1–{MAX_MEMBERS} agents.", 422)
    ok = {r[0] for r in c.execute(
        f"SELECT id FROM agents WHERE deleted_at IS NULL AND hidden = 0 AND id IN ({','.join('?' * len(ids))})", ids)}  # fmt: skip
    if missing := [i for i in ids if i not in ok]:
        raise DiscussionError(f"Unknown agent: {', '.join(missing)}.", 422)
    old = [
        r[0]
        for r in c.execute(
            "SELECT agent_id FROM discussion_members WHERE discussion_id = ? ORDER BY order_idx", (did,)
        )
    ]
    order = [a for a in old if a in ids] + [a for a in ids if a not in old]
    c.execute("DELETE FROM discussion_members WHERE discussion_id = ?", (did,))
    for i, aid in enumerate(order):
        c.execute(
            "INSERT INTO discussion_members(discussion_id, agent_id, order_idx) VALUES (?,?,?)", (did, aid, i)
        )
    c.execute("UPDATE discussions SET updated_at = ? WHERE id = ?", (_now(), did))


def set_papers(c: sqlite3.Connection, did: str, ids: list[int]) -> None:
    _disc(c, did)
    ids = list(dict.fromkeys(int(i) for i in ids))[:40]
    if ids:
        known = {
            r[0] for r in c.execute(f"SELECT id FROM papers WHERE id IN ({','.join('?' * len(ids))})", ids)
        }
        if missing := [i for i in ids if i not in known]:
            raise DiscussionError(f"Unknown paper: {', '.join(map(str, missing))}.", 422)
    c.execute("DELETE FROM discussion_papers WHERE discussion_id = ?", (did,))
    for pid in ids:
        c.execute("INSERT INTO discussion_papers(discussion_id, paper_id) VALUES (?,?)", (did, pid))


# ---- what the agents see ------------------------------------------------------------------------------
def _first_sentence(text: str | None) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.{20,300}?[.!?])(\s|$)", t)
    return m[1] if m else t[:300]


def _paper_lines(c: sqlite3.Connection, ids: list[int]) -> str:
    if not ids:
        return "none"
    rows = c.execute(
        f"SELECT id, title, year, abstract FROM papers WHERE id IN ({','.join('?' * len(ids))}) ORDER BY year, title",
        ids,
    ).fetchall()
    return "\n".join(f"- paper {i}: {t} ({y or '?'}). {_first_sentence(a)}" for i, t, y, a in rows)


def context(c: sqlite3.Connection, home: Path, did: str) -> str:
    """What the discussion is about, rendered once per message (untrusted; ~6000 words, more via tools)."""
    from paperpath.agents.capabilities.discussion import _entry_line
    from paperpath.services import experiments as ex

    d = _disc(c, did)
    papers = _paper_lines(c, paper_ids(c, did))
    if d["kind"] == "experiment":
        try:
            e = ex.get(c, home, d["experiment_id"])
        except ex.ExperimentError:
            return f"The experiment this discussion was about has been removed.\nPapers:\n{papers}"
        es = ex.entries(c, home, experiment_id=e["id"], limit=20)
        files = [f["path"] for f in ex.files(home, e["id"])][:40]
        text = (f"Experiment {e['id']}: {e['title']}\nStatus: {e['status']} · command: {e['command']}\n"
                f"Hypothesis: {e['hypothesis'] or '(none yet)'}\nFiles: {', '.join(files) or 'none'}\n"
                f"Papers:\n{papers}\n\nRecent journal, runs included (oldest first):\n"
                + ("\n".join(_entry_line(x) for x in reversed(es)) or "(nothing yet)"))  # fmt: skip
    elif d["kind"] == "question":
        r = c.execute(
            "SELECT i.id, i.kind, i.text, i.status, i.notes, i.source_quote, p.title FROM research_items i "
            "LEFT JOIN paths p ON p.id = i.path_id WHERE i.id = ?",
            (d["item_id"],),
        ).fetchone()
        if r is None:
            return f"The question this discussion was about has been removed.\nPapers:\n{papers}"
        text = (f"{'Question' if r[1] == 'question' else 'Experiment idea'} {r[0]} ({r[3]}): {r[2]}\n"
                + (f"Quote it came from: “{r[5]}”\n" if r[5] else "") + (f"Notes: {r[4]}\n" if r[4] else "")
                + (f"From the reading path: {r[6]}\n" if r[6] else "") + f"Papers:\n{papers}")  # fmt: skip
    else:
        es = ex.entries(c, home, since=d["range_from"], until=d["range_to"], limit=200)
        text = (f"The learner's journal from {d['range_from']} to {d['range_to']} (oldest first):\n"
                + ("\n".join(_entry_line(x) for x in reversed(es)) or "(no entries in this range)")
                + f"\n\nPapers linked to these entries:\n{papers}")  # fmt: skip
    return _words_cap(text, CONTEXT_WORDS)


def _tool_note(tools: list[dict[str, Any]]) -> str:
    if not tools:
        return ""
    calls = "; ".join(f"{t['tool']}({t.get('args', '')}) → {t.get('out', '')}" for t in tools[:8])
    return f"\n(Your tool calls in this turn: {calls})"


def transcript_for(all_turns: list[dict[str, Any]], me: str | None) -> tuple[list[dict[str, str]], int]:
    """Each turn as {speaker, text}, escaped; the agent's own turns carry its tool calls (so it remembers
    its searches). Keeps the first learner message and the latest turns within TRANSCRIPT_WORDS;
    returns (turns, how many were left out)."""
    rows = []
    for t in all_turns:
        if t["speaker"] == "learner":
            rows.append({"speaker": LEARNER, "text": escape(t["text"])})
        elif t["status"] == "ok" and t["text"].strip():
            note = _tool_note(t["tools"]) if me and t["agent_id"] == me else ""
            rows.append(
                {"speaker": speaker_attr(t["agent_name"] or "Agent"), "text": escape(t["text"] + note)}
            )
    if not rows:
        return [], 0
    first = next((i for i, r in enumerate(rows) if r["speaker"] == LEARNER), 0)
    budget = TRANSCRIPT_WORDS - len(rows[first]["text"].split())
    keep: list[int] = []
    for i in range(len(rows) - 1, first, -1):
        n = len(rows[i]["text"].split())
        if n > budget:
            break
        budget -= n
        keep.append(i)
    kept = [first, *reversed(keep)]
    return [rows[i] for i in kept], len(rows) - len(kept)


# ---- the engine ---------------------------------------------------------------------------------------
class Discussions:
    """Runs a message's agent turns in the background, one discussion at a time; Stop ends them."""

    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        self.tokens: dict[str, Any] = {}  # the live turn's CancellationToken, per discussion
        self.stopped: set[str] = set()
        self.hooks: dict[str, Any] = {}  # kind → its turn hook (Socratic registers itself)

    def running(self) -> set[str]:
        return {k for k, t in self.tasks.items() if not t.done()}

    async def post(self, did: str, text: str, rounds: int = 1) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise DiscussionError("Write a message first.", 422)
        if len(text) > 20_000:
            raise DiscussionError("Keep a message under 20,000 characters.", 422)
        if did in self.running():
            raise DiscussionError("The agents are still talking. Wait, or press Stop.")
        with self.rt.db.read() as c:
            d = _disc(c, did)
            ms = members(c, did)
            used = tokens_used(c, did)
        speakers, unknown = speakers_for(text, ms)
        if unknown and not speakers:
            raise DiscussionError(f"@{unknown[0]} isn't in this discussion: add them first.", 422)
        if not speakers:
            raise DiscussionError("Nobody here can answer: add an agent first.", 422)
        if used >= d["token_cap"] - MIN_LEFT:
            raise DiscussionError(self._cap_msg(used, d["token_cap"]))
        todo = plan(speakers, rounds)
        learner = await self._learner_turn(did, text)
        self._start(did, todo, max(1, min(MAX_ROUNDS, rounds)))
        return {"turn": learner, "speakers": [a["name"] for a, _ in todo], "not_members": unknown}

    async def say(self, did: str, text: str | None, agent: dict[str, Any]) -> None:
        """For a kind with a hook (the Socratic debate): the learner's message, if any, then one turn by
        `agent`. The hook's owner has already checked its own rules."""
        if did in self.running():
            raise DiscussionError("Wait for the answer to finish.")
        if text is not None:
            await self._learner_turn(did, text)
        self._start(did, [(agent, 1)], 1)

    async def _learner_turn(self, did: str, text: str) -> dict[str, Any]:
        async with self.rt.db.write() as c:
            seq = c.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM discussion_turns WHERE discussion_id = ?", (did,)
            ).fetchone()[0]
            tid = f"dt-{uuid.uuid4().hex[:12]}"
            c.execute(
                "INSERT INTO discussion_turns(id, discussion_id, seq, speaker, text, status, created_at) VALUES (?,?,?,?,?,?,?)",
                (tid, did, seq, "learner", text, "ok", _now()),
            )
            c.execute("UPDATE discussions SET updated_at = ? WHERE id = ?", (_now(), did))
            learner = turn(c, tid)
            d = c.execute("SELECT title, kind FROM discussions WHERE id = ?", (did,)).fetchone()
            research.tick(c, "uncertainty", source="debate" if d[1] == "socratic" else "discussion",
                          label=f"Your turn in “{research.short(d[0], 60)}”",
                          link={"to": "discussion", "id": did})  # fmt: skip
        self.rt.bus.publish("discussion.turn", discussion_id=did, turn=learner)
        return learner

    @staticmethod
    def _cap_msg(used: int, cap: int) -> str:
        return (f"This discussion has used {used:,} of its {cap:,} tokens. Raise the cap in Preferences → Agents "
                "(it applies to new discussions), or start a new discussion.")  # fmt: skip

    def _start(self, did: str, todo: list[tuple[dict[str, Any], int]], rounds: int) -> None:
        from pydantic_ai import CancellationToken

        self.stopped.discard(did)
        self.tokens[did] = CancellationToken()  # before the task starts, so an early Stop still reaches it
        self.tasks[did] = asyncio.create_task(self._run(did, todo, rounds), name=did)

    async def stop(self, did: str) -> bool:
        """Stop the discussion: the turn being written ends as cancelled (its tokens still count) and the
        rest of the message's turns don't start. Within CANCEL_WAIT_S."""
        task = self.tasks.get(did)
        if task is None or task.done():
            return False
        self.stopped.add(did)
        tok = self.tokens.get(did)
        if tok is not None:
            await agent_runs.cancel(tok, task)
        return True

    async def stop_all(self) -> None:
        for did in list(self.running()):
            await self.stop(did)

    async def _run(self, did: str, todo: list[tuple[dict[str, Any], int]], rounds: int) -> None:
        from paperpath.agents.factory.factory import CURRENT_DISCUSSION

        bus = self.rt.bus
        CURRENT_DISCUSSION.set(did)  # this task's runs, nested ones too, count toward the cap
        bus.publish("discussion.changed", discussion_id=did, running=True)
        try:
            with self.rt.db.read() as c:
                kind = _disc(c, did, socratic_ok=True)["kind"]
                ctx_text = "" if kind in self.hooks else context(c, Path(self.rt.settings.home), did)
            for agent, rnd in todo:
                if did in self.stopped:
                    break
                if not await self._one_turn(did, agent, rnd, rounds, ctx_text):
                    break
        except Exception:
            log.warning("discussion %s failed", did, exc_info=True)
            bus.publish(
                "discussion.error",
                discussion_id=did,
                message="Something went wrong. The details are in PaperPath's log.",
            )
        finally:
            self.tokens.pop(did, None)
            async with self.rt.db.write() as c:  # a turn cut off by a hard stop ends as cancelled
                c.execute(
                    "UPDATE discussion_turns SET status = 'cancelled' WHERE discussion_id = ? AND status = 'running'",
                    (did,),
                )
                c.execute("UPDATE discussions SET updated_at = ? WHERE id = ?", (_now(), did))
            bus.publish("discussion.changed", discussion_id=did, running=False)

    async def _one_turn(self, did: str, agent: dict[str, Any], rnd: int, rounds: int, ctx_text: str) -> bool:
        """One agent's turn. False: stop this message (stopped, or the cap is reached)."""
        from pydantic_ai import CancellationToken
        from pydantic_ai.exceptions import UsageLimitExceeded
        from pydantic_ai.messages import FunctionToolCallEvent, FunctionToolResultEvent
        from pydantic_ai.usage import RunUsage

        from paperpath.agents.capabilities.discussion import TOOL_INFO
        from paperpath.llm.registry import ProviderError

        rt, bus = self.rt, self.rt.bus
        with rt.db.read() as c:
            d = _disc(c, did, socratic_ok=True)
            cur = c.execute("SELECT deleted_at FROM agents WHERE id = ?", (agent["id"],)).fetchone()
            if cur is None or cur[0]:
                return True  # deleted since the message was sent: skip it
            model_info = ag.model_of(c, agent)
            used = tokens_used(c, did)
            all_turns = turns(c, did)
            others = [m["name"] for m in members(c, did) if m["id"] != agent["id"] and not m["deleted_at"]]
            scope = DiscussionScope(did, tuple(paper_ids(c, did)))
        left = d["token_cap"] - used
        async with rt.db.write() as c:
            seq = c.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM discussion_turns WHERE discussion_id = ?", (did,)
            ).fetchone()[0]
            tid = f"dt-{uuid.uuid4().hex[:12]}"
            c.execute(
                "INSERT INTO discussion_turns(id, discussion_id, seq, speaker, agent_id, agent_name, model, speciality_hash, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tid, did, seq, "agent", agent["id"], agent["name"], model_info["label"],
                 ag.speciality_hash(agent["speciality"]), "running", _now()),
            )  # fmt: skip
            row = turn(c, tid)
        bus.publish("discussion.turn", discussion_id=did, turn=row)
        if left < MIN_LEFT:
            await self._end_turn(did, tid, status="error", error=self._cap_msg(used, d["token_cap"]))
            return False
        hook = self.hooks.get(d["kind"])
        tools_ok = bool(model_info["tools"]) and hook is None
        tr, omitted = transcript_for(all_turns, agent["id"])
        spec, role = (hook.spec, hook.role) if hook else ("research_agent", "research")
        deps: Any
        if hook is not None:  # the kind builds what its agent is given
            with rt.db.read() as c:
                deps = hook.deps(c, d, all_turns)
        else:
            deps = DiscussionDeps(
                discussion=DiscussionCtx(
                    agent=AgentCtx(name=agent["name"], speciality=agent["speciality"]),
                    others=[AgentCtx(name=n) for n in others],
                    kind=d["kind"], about=_ABOUT[d["preset"] or d["kind"]], round=rnd, rounds=rounds,
                    later_round=rnd > 1, look_back=d["preset"] == "look_back", tools=tools_ok,
                    opening=not any(t["speaker"] == "learner" for t in all_turns),
                ),
                input=Input(context=ctx_text, transcript=tr, omitted=omitted),  # type: ignore[call-arg]
                services=rt,
            )  # fmt: skip
            deps.learner.name = "the learner"
            deps.scope = scope
        calls: dict[str, dict[str, Any]] = {}

        def on_event(ev: Any) -> None:
            if isinstance(ev, FunctionToolCallEvent):
                name = ev.part.tool_name
                args = (
                    ev.part.args
                    if isinstance(ev.part.args, str)
                    else json.dumps(ev.part.args or {}, ensure_ascii=False)
                )
                calls[ev.part.tool_call_id] = {"tool": name, "args": args[:200], "out": "",
                                               "network": TOOL_INFO.get(name, ("", False))[1]}  # fmt: skip
            elif isinstance(ev, FunctionToolResultEvent):
                c_ = calls.get(ev.part.tool_call_id)
                if c_ is not None:
                    out = re.sub(r"</?tool_result[^>]*>", "", str(getattr(ev.part, "content", "") or ""))
                    c_["out"] = re.sub(r"\s+", " ", out).strip()[:160]

        stream = agent_runs.TextStream(
            bus, "discussion.delta", on_event=on_event, discussion_id=did, turn_id=tid, agent_id=agent["id"]
        )
        token = self.tokens.get(did) or CancellationToken()
        self.tokens[did] = token
        usage = RunUsage()
        run_id = str(uuid.uuid4())
        status, error, text, go_on = "ok", None, "", True
        try:
            if agent.get("provider_id"):
                provider_id, model = agent["provider_id"], rt.router.model_for(agent["provider_id"])
            else:
                provider_id, model = rt.router.for_role(role)
            async with agent_runs.slots(rt):
                fr = await rt.factory.run(
                    spec, deps, model=model, provider_id=provider_id, run_id=run_id,
                    event_stream_handler=stream, cancellation_token=token,
                    capabilities=ag.capabilities_for(agent["tools"]) if tools_ok else [],
                    usage=usage, total_tokens_limit=left, discussion_id=did,
                )  # fmt: skip
            stream.flush()
            text = str(fr.output).strip()  # the final answer replaces streamed pre-tool preambles
        except (Exception, asyncio.CancelledError) as e:
            stream.flush()
            text = stream.text.strip()
            if agent_runs.is_cancelled(e):
                status, go_on = "cancelled", False
            elif isinstance(e, UsageLimitExceeded):
                status, go_on = "error", False
                error = "This turn reached the discussion's token cap. Raise the cap in Preferences → Agents, or start a new discussion."
            elif isinstance(e, ProviderError):
                status, error = "error", str(e)
            else:
                log.warning("discussion %s: %s's turn failed", did, agent["name"], exc_info=True)
                status, error = "error", agent_runs.error_message(e)
        row = await self._end_turn(
            did,
            tid,
            status=status,
            error=error,
            text=text,
            tools=list(calls.values()),
            run_id=run_id,
            usage=usage,
        )
        if hook is not None:
            await hook.after_turn(did, row)
        if did in self.stopped:
            return False
        # a later turn gets a fresh token (the cancelled one stays cancelled)
        self.tokens[did] = CancellationToken()
        return go_on

    async def _end_turn(
        self,
        did: str,
        tid: str,
        *,
        status: str,
        error: str | None = None,
        text: str = "",
        tools: list[dict[str, Any]] | None = None,
        run_id: str | None = None,
        usage: Any = None,
    ) -> dict[str, Any]:
        async with self.rt.db.write() as c:
            run = c.execute(
                "SELECT input_tokens, output_tokens, cost_usd FROM agent_runs WHERE id = ?", (run_id,)
            ).fetchone() if run_id else None  # fmt: skip
            inp = run[0] if run and run[0] is not None else (getattr(usage, "input_tokens", None) or None)
            out = run[1] if run and run[1] is not None else (getattr(usage, "output_tokens", None) or None)
            c.execute(
                "UPDATE discussion_turns SET text = ?, tools_json = ?, status = ?, error = ?, agent_run_id = ?, "
                "input_tokens = ?, output_tokens = ?, cost_usd = ? WHERE id = ?",
                (text, json.dumps(tools or [], ensure_ascii=False), status, error, run_id if run else None,
                 inp, out, run[2] if run else None, tid),
            )  # fmt: skip
            row = turn(c, tid)
            total = tokens_used(c, did)
        self.rt.bus.publish("discussion.turn", discussion_id=did, turn=row, tokens=total)
        if status == "error" and error:
            self.rt.bus.publish("discussion.error", discussion_id=did, message=error)
        return row

    # ---- turning talk into work -------------------------------------------------------------------
    async def summary(self, did: str) -> str:
        """A draft summary (decisions, open questions, next experiments) the learner edits before saving."""
        from paperpath.agents.factory.factory import CURRENT_DISCUSSION

        with self.rt.db.read() as c:
            d = _disc(c, did)
            ts = turns(c, did)
            used = tokens_used(c, did)
            ctx_text = context(c, Path(self.rt.settings.home), did)
        if not any(t["speaker"] == "agent" and t["status"] == "ok" for t in ts):
            raise DiscussionError("Nothing to summarise yet: let the agents answer first.")
        if used >= d["token_cap"] - MIN_LEFT:
            raise DiscussionError(self._cap_msg(used, d["token_cap"]))
        tr, _ = transcript_for(ts, None)
        deps = DiscussionDeps(
            discussion=DiscussionCtx(
                kind=d["kind"], about=_ABOUT[d["kind"]], look_back=d["preset"] == "look_back"
            ),
            input=Input(context=ctx_text, transcript=tr),  # type: ignore[call-arg]
            services=self.rt,
        )
        deps.learner.name = "the learner"
        token = CURRENT_DISCUSSION.set(did)
        try:
            async with agent_runs.slots(self.rt):
                fr = await self.rt.factory.run(
                    "discussion_summary", deps, total_tokens_limit=d["token_cap"] - used, discussion_id=did
                )
        except Exception as e:
            raise DiscussionError(agent_runs.error_message(e), 502) from None
        finally:
            CURRENT_DISCUSSION.reset(token)
        return str(fr.output).strip()


_ABOUT = {
    "experiment": "one of the learner's experiments",
    "question": "a question from the learner's question bank",
    "journal": "the learner's research journal over a range of dates",
    "look_back": "a Look back: the learner reviewing their own research journal over a range of dates",
}


def to_journal(
    c: sqlite3.Connection, did: str, *, turn_id: str | None = None, text: str | None = None
) -> str:
    """Save an agent's turn (or an edited summary) as a journal note that says where it came from."""
    from paperpath.services import experiments as ex

    d = _disc(c, did)
    if turn_id:
        t = turn(c, turn_id)
        if t["speaker"] != "agent" or not t["text"].strip():
            raise DiscussionError("Only an agent's answer can be saved.", 422)
        body = text if text and text.strip() else t["text"]
        source = {"agent": t["agent_name"], "model": t["model"], "discussion": d["title"], "turn_id": t["id"]}
    else:
        body = text or ""
        source = {"summary": True, "discussion": d["title"]}
    exp = d["experiment_id"]
    if exp and c.execute("SELECT deleted_at FROM experiments WHERE id = ?", (exp,)).fetchone()[0]:
        exp = None
    try:
        jid = ex.add_note(c, body, experiment_id=exp, discussion_id=did, source=source)
    except ex.ExperimentError as e:
        raise DiscussionError(str(e), e.status) from None
    own = not turn_id or body.strip() != t["text"].strip()  # a summary you wrote up, or an answer you edited
    if own:
        research.tick(c, "learned", source="journal", label=f"Journal: {research.short(body)}",
                      link={"to": "entry", "id": jid})  # fmt: skip
    return jid


def sweep_interrupted(c: sqlite3.Connection) -> int:
    """At start-up: turns left without an end (a crash, a hard stop) end as cancelled."""
    return c.execute("UPDATE discussion_turns SET status = 'cancelled' WHERE status = 'running'").rowcount


def default_range(today: date | None = None) -> tuple[str, str]:
    t = today or date.today()
    return (t - timedelta(days=6)).isoformat(), t.isoformat()


def service(rt: Any) -> Discussions:
    s: Discussions | None = rt.parts.get("discussions")
    if s is None:
        s = rt.parts["discussions"] = Discussions(rt)
    return s
