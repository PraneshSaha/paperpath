"""User preferences in the `settings` table (non-secret; secrets go to services/secrets.py)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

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
    # M1 library + reader
    "embedding_backend": "fastembed",  # fastembed | ollama | off (embed.BACKENDS)
    "reader_theme": "light",  # light | sepia | dark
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
    "ranking_weights": {
        "relevance": 0.35,
        "citations": 0.20,
        "influence": 0.15,
        "centrality": 0.15,
        "coverage": 0.15,
    },
}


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
    """Caller owns the transaction (use inside `db.write()`)."""
    if key not in DEFAULTS:
        raise KeyError(key)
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
