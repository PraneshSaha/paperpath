"""Your research agents (docs/phases/M10.md §10.2 Agents): the discussion members you set up.

Each agent is a name, a speciality in your own words, a model (a provider, or the Research role) and the
tool groups it may use. They all run the one `research_agent` spec; an agent's tool groups are added per
run (factory.run(capabilities=…)), so the spec's UntrustedContent and ToolCallBudget wrap them too.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from paperpath.agents.capabilities import discussion as dt
from paperpath.llm import registry as reg

MAX_NAME = 40
MAX_SPECIALITY = 4000
COLORS = range(1, 9)  # the eight agent colours (styles.css --agent-1 … --agent-8)


class AgentError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


@dataclass(frozen=True)
class ToolGroup:
    id: str
    label: str
    reaches: str  # what it reads
    writes: str  # "" when it changes nothing
    network: bool  # its queries leave this machine
    cap: type


TOOL_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup("journal", "Journal", "Your journal entries, experiments (their code and runs) and question bank", "", False, dt.JournalTools),
    ToolGroup("papers", "Papers in this discussion", "The full text of the papers linked to the discussion", "", False, dt.DiscussionPaperTools),
    ToolGroup("library", "Library", "Search your library; your highlights and notes on a paper", "", False, dt.DiscussionLibraryTools),
    ToolGroup("lookup", "Paper lookup", "Paper records from OpenAlex and Semantic Scholar", "May add paper records to your library", True, dt.LookupTools),
    ToolGroup("cited", "Read any paper", "Any paper by title, arXiv id or DOI", "May download an open-access PDF into your library", True, dt.CitedPaperTools),
    ToolGroup("web", "Web search", "The web, through your search provider", "", True, dt.WebSearchTools),
)  # fmt: skip
GROUPS = {g.id: g for g in TOOL_GROUPS}
DEFAULT_TOOLS = ["journal", "papers"]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def handle_of(name: str) -> str:
    """The @mention handle: the name's letters and digits, lower case."""
    return re.sub(r"[^a-z0-9]", "", name.lower())[:30]


def speciality_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _row(r: sqlite3.Row | tuple[Any, ...], cols: list[str]) -> dict[str, Any]:
    d = dict(zip(cols, r, strict=True))
    d["tools"] = json.loads(d.pop("tools_json") or "[]")
    d["builtin"], d["hidden"] = bool(d["builtin"]), bool(d["hidden"])
    return d


_COLS = "id, name, handle, spec, speciality, provider_id, tools_json, color, builtin, hidden, order_idx, created_at, updated_at, deleted_at"


def tools_ok(cfg: reg.ProviderConfig | None) -> bool:
    """False when the provider's last test showed it can't use tools (it then gets none)."""
    if cfg is None:
        return True
    last = (cfg.capabilities or {}).get("last_test") or {}
    for ch in last.get("checks") or []:
        if "tools" in str(ch.get("name", "")) and ch.get("ok") is False:
            return False
    return True


def model_of(c: sqlite3.Connection, a: dict[str, Any]) -> dict[str, Any]:
    """Who runs this agent: its provider, or its role's (Research; Socratic for the debate's Opponent)."""
    role = "socratic" if a.get("spec") == "socratic" else "research"
    pid = a.get("provider_id") or reg.routed_id(reg.get_routing(c), role)
    cfg = reg.get_provider(c, pid) if pid else None
    if cfg is None:
        r = c.execute(
            "SELECT id FROM providers WHERE is_default = 1 AND kind NOT IN ('claude_code', 'codex')"
        ).fetchone()
        cfg = reg.get_provider(c, r[0]) if r else None
    return {
        "provider_id": cfg.id if cfg else None,
        "label": f"{cfg.name}{f' ({cfg.model})' if cfg.model else ''}" if cfg else "No provider",
        "pinned": bool(a.get("provider_id")),
        "tools": tools_ok(cfg),
        "subscription": bool(cfg and cfg.kind in reg.SUBSCRIPTION_KINDS),
    }


def listing(c: sqlite3.Connection, *, hidden: bool = False) -> list[dict[str, Any]]:
    cols = [x.strip() for x in _COLS.split(",")]
    rows = c.execute(
        f"SELECT {_COLS} FROM agents WHERE deleted_at IS NULL {'' if hidden else 'AND hidden = 0'} ORDER BY order_idx, created_at"
    ).fetchall()
    out = []
    for r in rows:
        a = _row(r, cols)
        a["model"] = model_of(c, a)
        out.append(a)
    return out


def get(c: sqlite3.Connection, agent_id: str, *, deleted: bool = False) -> dict[str, Any]:
    cols = [x.strip() for x in _COLS.split(",")]
    r = c.execute(f"SELECT {_COLS} FROM agents WHERE id = ?", (agent_id,)).fetchone()
    if r is None or (r[cols.index("deleted_at")] and not deleted):
        raise AgentError("No such agent.", 404)
    a = _row(r, cols)
    a["model"] = model_of(c, a)
    return a


def _check(c: sqlite3.Connection, agent_id: str | None, f: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "name" in f:
        name = re.sub(r"\s+", " ", str(f["name"] or "")).strip()
        if not name or len(name) > MAX_NAME:
            raise AgentError(f"Give the agent a name of 1–{MAX_NAME} characters.", 422)
        handle = handle_of(name)
        if not handle or handle == "all":
            raise AgentError("The name needs a letter or digit (and can't be “all”).", 422)
        clash = c.execute(
            "SELECT name, hidden FROM agents WHERE deleted_at IS NULL AND id != ? AND (lower(name) = lower(?) OR handle = ?)",
            (agent_id or "", name, handle),
        ).fetchone()
        if clash and clash[1]:
            raise AgentError(f"“{clash[0]}” is taken by the open-problems debate. Pick another name.", 409)
        if clash:
            raise AgentError(f"You already have an agent called {clash[0]} (@{handle}).", 409)
        out["name"], out["handle"] = name, handle
    if "speciality" in f:
        sp = str(f["speciality"] or "").strip()
        if len(sp) > MAX_SPECIALITY:
            raise AgentError(f"Keep the speciality under {MAX_SPECIALITY} characters.", 422)
        out["speciality"] = sp
    if "provider_id" in f:
        pid = f["provider_id"] or None
        if pid and reg.get_provider(c, pid) is None:
            raise AgentError("That provider no longer exists.", 422)
        out["provider_id"] = pid
    if "tools" in f:
        tools = list(dict.fromkeys(f["tools"] or []))
        bad = [t for t in tools if t not in GROUPS]
        if bad:
            raise AgentError(f"Unknown tool group: {', '.join(bad)}.", 422)
        out["tools_json"] = json.dumps([g.id for g in TOOL_GROUPS if g.id in tools])
    if "color" in f:
        if int(f["color"]) not in COLORS:
            raise AgentError("Pick one of the eight colours.", 422)
        out["color"] = int(f["color"])
    return out


def create(c: sqlite3.Connection, f: dict[str, Any]) -> dict[str, Any]:
    """Caller owns the transaction."""
    vals = _check(c, None, {"tools": DEFAULT_TOOLS, "speciality": "", **f})
    if "name" not in vals:
        raise AgentError("Give the agent a name.", 422)
    if "color" not in vals:
        used = {r[0] for r in c.execute("SELECT color FROM agents WHERE deleted_at IS NULL")}
        vals["color"] = next((k for k in COLORS if k not in used), 1)
    aid = f"ag-{uuid.uuid4().hex[:10]}"
    order = c.execute("SELECT COALESCE(MAX(order_idx), 0) + 1 FROM agents").fetchone()[0]
    now = _now()
    c.execute(
        "INSERT INTO agents(id, name, handle, speciality, provider_id, tools_json, color, order_idx, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (aid, vals["name"], vals["handle"], vals["speciality"], vals.get("provider_id"), vals["tools_json"],
         vals["color"], order, now, now),
    )  # fmt: skip
    return get(c, aid)


def update(c: sqlite3.Connection, agent_id: str, f: dict[str, Any]) -> dict[str, Any]:
    a = get(c, agent_id)
    if a["hidden"]:
        raise AgentError("The Socratic opponent isn't editable.", 409)
    vals = _check(c, agent_id, f)
    if vals:
        sets = ", ".join(f"{k} = ?" for k in vals)
        c.execute(
            f"UPDATE agents SET {sets}, updated_at = ? WHERE id = ?", (*vals.values(), _now(), agent_id)
        )
    return get(c, agent_id)


def delete(c: sqlite3.Connection, agent_id: str) -> None:
    """Soft delete: its turns keep its name; discussions skip it from now on."""
    a = get(c, agent_id)
    if a["builtin"]:
        raise AgentError(f"{a['name']} is built in: edit it instead.", 409)
    c.execute("UPDATE agents SET deleted_at = ?, updated_at = ? WHERE id = ?", (_now(), _now(), agent_id))


def capabilities_for(tools: list[str]) -> list[Any]:
    """The capability objects for an agent's allowed groups (anything else is refused)."""
    return [GROUPS[t].cap() for t in tools if t in GROUPS]


def groups_info() -> list[dict[str, Any]]:
    tools_by_group: dict[str, list[str]] = {}
    for name, (grp, _net) in dt.TOOL_INFO.items():
        tools_by_group.setdefault(grp, []).append(name)
    return [
        {"id": g.id, "label": g.label, "reaches": g.reaches, "writes": g.writes, "network": g.network,
         "default": g.id in DEFAULT_TOOLS, "tools": tools_by_group.get(g.id, [])}
        for g in TOOL_GROUPS
    ]  # fmt: skip
