"""User preferences in the `settings` table (non-secret; secrets go to services/secrets.py)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, ValidationError

from paperpath.config import get_settings
from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate

# known keys and their defaults; unknown keys are rejected so typos don't silently persist
DEFAULTS: dict[str, Any] = {
    "openalex_email": None,
    "daily_goal_floor": 15,
    "daily_goal_ceiling": 60,
    "require_quiz_pass": False,
    # path builder: let a provider with its own web search look for recommended papers (step 2)
    "path_web_search": True,
    "path_web_search_provider": None,  # a provider id, or None for Automatic
    # M4 habit
    "day_rollover_hour": 4,
    "reminder_enabled": False,
    "reminder_time": "21:00",
    "research_checklist": True,  # M10b: the research day card on Today
    # M1 library + reader
    "embedding_backend": "fastembed",  # fastembed | ollama | off (embed.BACKENDS)
    "reader_theme": "light",  # light | sepia | dark
    "reader_question_marks": True,  # M13: paint question marks on the page
    "reader_highlight_tags": [
        {"id": "key", "name": "Key idea", "color": "#f5d547"},
        {"id": "confusing", "name": "Confusing", "color": "#f0857a"},
        {"id": "method", "name": "Method", "color": "#7fb2f0"},
        {"id": "result", "name": "Result", "color": "#86d19a"},
        {"id": "question", "name": "Question", "color": "#c39bf0"},
    ],
    "library_ignored_sha256": [],  # watched-folder files you removed from the library: not re-imported
    "grobid_enabled": False,
    "grobid_url": "http://localhost:8070",
    # M10 discussions: tokens one discussion may use in all, across every agent turn, search and summary
    "discussion_token_cap": 300_000,
    "ranking_weights": {
        "relevance": 0.35,
        "citations": 0.20,
        "influence": 0.15,
        "centrality": 0.15,
        "coverage": 0.15,
    },
}


class _Tag(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(min_length=1, max_length=40)]
    name: Annotated[str, Field(min_length=1, max_length=60)]
    color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


_Int = Annotated[int, Field(strict=True)]
_Weight = Annotated[float, Field(ge=0, le=1)]
# What each setting may hold. Every write goes through put_pref, so no route can store a value that
# breaks a later read (a text daily goal used to crash /api/today).
TYPES: dict[str, Any] = {
    "openalex_email": Annotated[str, Field(max_length=200)] | None,
    "daily_goal_floor": Annotated[_Int, Field(ge=1, le=200)],
    "daily_goal_ceiling": Annotated[_Int, Field(ge=1, le=500)],
    "require_quiz_pass": StrictBool,
    "path_web_search": StrictBool,
    "path_web_search_provider": Annotated[str, Field(min_length=1, max_length=100)] | None,
    "day_rollover_hour": Annotated[_Int, Field(ge=0, le=6)],
    "reminder_enabled": StrictBool,
    "research_checklist": StrictBool,
    "reminder_time": Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")],
    "embedding_backend": Literal["fastembed", "ollama", "off"],
    "reader_theme": Literal["light", "sepia", "dark"],
    "reader_question_marks": StrictBool,
    "reader_highlight_tags": Annotated[list[_Tag], Field(max_length=30)],
    "library_ignored_sha256": list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]],
    "grobid_enabled": StrictBool,
    "grobid_url": Annotated[str, Field(pattern=r"^https?://\S+$", max_length=300)],
    "discussion_token_cap": Annotated[_Int, Field(ge=20_000, le=5_000_000)],
    "ranking_weights": dict[
        Literal["relevance", "citations", "influence", "centrality", "coverage"], _Weight
    ],
}
_ADAPTERS = {k: TypeAdapter(t) for k, t in TYPES.items()}


class BadPref(ValueError):
    """A setting value of the wrong type or out of range."""


def check_pref(key: str, value: Any) -> Any:
    """The value as stored (JSON-ready), or BadPref saying what's wrong."""
    if key not in DEFAULTS:
        raise KeyError(key)
    try:
        return _ADAPTERS[key].dump_python(_ADAPTERS[key].validate_python(value), mode="json")
    except ValidationError as e:
        raise BadPref(f"{key}: {e.errors()[0]['msg']}") from None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def get_pref(conn: sqlite3.Connection, key: str) -> Any:
    if key not in DEFAULTS:
        raise KeyError(key)
    row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else DEFAULTS[key]


def all_prefs(conn: sqlite3.Connection) -> dict[str, Any]:
    stored = {k: json.loads(v) for k, v in conn.execute("SELECT key, value_json FROM settings")}
    return {k: stored.get(k, d) for k, d in DEFAULTS.items()}


def put_pref(conn: sqlite3.Connection, key: str, value: Any) -> None:
    """Caller owns the transaction (use inside `db.write()`). Raises BadPref for a value it can't hold."""
    value = check_pref(key, value)
    conn.execute(
        "INSERT INTO settings(key, value_json, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (key, json.dumps(value), _now()),
    )


def set_pref(key: str, value: Any) -> None:
    """For the CLI when the server may not be running: open the DB directly (WAL makes this safe)."""
    s = get_settings()
    s.ensure_dirs()
    conn = open_connection(s.db_path)
    try:
        migrate(conn, db_path=s.db_path)
        conn.execute("BEGIN IMMEDIATE")
        put_pref(conn, key, value)
        conn.execute("COMMIT")
    finally:
        conn.close()
