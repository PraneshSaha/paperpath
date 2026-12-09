"""SQLite implementation of pydantic-ai's `ConversationStore` (pydantic-ai 2.73).

Q&A threads and Socratic sessions are pydantic-ai conversations persisted here, so a follow-up
continues correctly on any provider (PLAN §3.2 item 4).

Storage model (see the comment on the tables in sql/migrations/0001_init.sql):
* `conversations` holds one row per record; `conversation_entries` holds each message once.
* Entries form a tree shared by a conversation and its forks, so they belong to a *lineage*
  (the root conversation's id, inherited by forks). Deleting a record sweeps the entries that no
  remaining record of the same lineage reaches: the cost is bounded by one lineage, not the table.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter
from pydantic_ai.conversation_store import (
    ConversationConflict,
    ConversationDetails,
    ConversationEntry,
    ConversationRecord,
    ConversationStore,
)
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import RunUsage

from paperpath.db.session import Database

_USAGE = TypeAdapter(RunUsage)
_DEFERRED = TypeAdapter(DeferredToolRequests)

_REACHABLE_SQL = """
WITH RECURSIVE
  starts(id) AS (
    SELECT head_id FROM conversations WHERE lineage_id = :lineage AND head_id IS NOT NULL
    UNION
    SELECT j.value FROM conversations c, json_each(COALESCE(c.branches_json, '[]')) j
     WHERE c.lineage_id = :lineage
  ),
  reach(id) AS (
    SELECT id FROM starts
    UNION
    SELECT e.parent_id FROM conversation_entries e JOIN reach r ON e.id = r.id WHERE e.parent_id IS NOT NULL
  )
DELETE FROM conversation_entries
 WHERE lineage_id = :lineage AND id NOT IN (SELECT id FROM reach)
"""

_HISTORY_SQL = """
WITH RECURSIVE h(id, parent_id, kind, message_json, depth) AS (
  SELECT id, parent_id, kind, message_json, 0 FROM conversation_entries WHERE id = :head
  UNION ALL
  SELECT e.id, e.parent_id, e.kind, e.message_json, h.depth + 1
    FROM conversation_entries e JOIN h ON e.id = h.parent_id
   WHERE :limit < 0 OR h.depth + 1 < :limit
)
SELECT id, parent_id, kind, message_json FROM h ORDER BY depth DESC
"""


def _dump_message(msg: ModelMessage) -> str:
    return ModelMessagesTypeAdapter.dump_json([msg]).decode()


def _load_message(raw: str) -> ModelMessage:
    return ModelMessagesTypeAdapter.validate_json(raw)[0]


def _row_to_record(row: sqlite3.Row) -> ConversationRecord:
    return ConversationRecord(
        conversation_id=row["conversation_id"],
        head_id=row["head_id"],
        usage=_USAGE.validate_json(row["usage_json"]) if row["usage_json"] else RunUsage(),
        deferred_tool_requests=(
            _DEFERRED.validate_json(row["deferred_tool_requests_json"])
            if row["deferred_tool_requests_json"]
            else None
        ),
        scope=row["scope"],
        forked_from=row["forked_from"],
        forked_at=row["forked_at"],
        title=row["title"],
        metadata=json.loads(row["metadata_json"]) if row["metadata_json"] is not None else None,
        branches=json.loads(row["branches_json"]) if row["branches_json"] else [],
        revision=row["revision"],
        updated_at=datetime.fromisoformat(row["updated_at"]),
        format_version=row["format_version"],
    )


class SqliteConversationStore(ConversationStore):
    def __init__(self, db: Database) -> None:
        self.db = db

    # -- reads ---------------------------------------------------------------------------------
    async def read_record(self, conversation_id: str) -> ConversationRecord | None:
        with self.db.read() as c:
            row = c.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()
        return _row_to_record(row) if row else None

    async def read_records(
        self, *, scope: str | None = None, limit: int | None = None
    ) -> Sequence[ConversationRecord]:
        sql = "SELECT * FROM conversations"
        params: list[Any] = []
        if scope is not None:
            sql += " WHERE scope = ?"
            params.append(scope)
        sql += " ORDER BY updated_at DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self.db.read() as c:
            return [_row_to_record(r) for r in c.execute(sql, params)]

    async def read_entry(self, entry_id: str) -> ConversationEntry:
        with self.db.read() as c:
            row = c.execute(
                "SELECT id, parent_id, kind, message_json FROM conversation_entries WHERE id = ?", (entry_id,)
            ).fetchone()
        if row is None:
            raise LookupError(entry_id)
        return ConversationEntry(id=row[0], parent_id=row[1], kind=row[2], message=_load_message(row[3]))

    async def read_history(self, head_id: str | None, *, limit: int | None = None) -> list[ConversationEntry]:
        """One recursive query instead of one read per entry."""
        if head_id is None or limit == 0:
            return []
        with self.db.read() as c:
            rows = c.execute(
                _HISTORY_SQL, {"head": head_id, "limit": -1 if limit is None else limit}
            ).fetchall()
        if not rows:
            raise LookupError(head_id)
        entries = [
            ConversationEntry(id=r[0], parent_id=r[1], kind=r[2], message=_load_message(r[3])) for r in rows
        ]
        if limit is None and entries[0].parent_id is not None:
            raise LookupError(entries[0].parent_id)  # broken chain: an ancestor was released
        return entries

    # -- writes --------------------------------------------------------------------------------
    async def write_record(
        self,
        record: ConversationRecord,
        *,
        new_entries: Sequence[ConversationEntry] = (),
        expected_revision: str | None,
    ) -> None:
        # serialise outside the write lock
        payload = [(e.id, e.parent_id, e.kind, _dump_message(e.message)) for e in new_entries]
        usage_json = _USAGE.dump_json(record.usage).decode()
        deferred_json = (
            _DEFERRED.dump_json(record.deferred_tool_requests).decode()
            if record.deferred_tool_requests
            else None
        )
        new_ids = {e.id for e in new_entries}
        async with self.db.write() as c:
            stored = c.execute(
                "SELECT revision, lineage_id FROM conversations WHERE conversation_id = ?",
                (record.conversation_id,),
            ).fetchone()
            if (stored[0] if stored else None) != expected_revision:
                raise ConversationConflict(record.conversation_id)
            head_lineage = None
            if record.head_id is not None and record.head_id not in new_ids:
                r = c.execute(
                    "SELECT lineage_id FROM conversation_entries WHERE id = ?", (record.head_id,)
                ).fetchone()
                if r is None:
                    raise ConversationConflict(record.conversation_id)
                head_lineage = r[0]
            lineage = stored[1] if stored else self._lineage_for_new(c, record, head_lineage)
            now = record.updated_at.isoformat()
            c.executemany(
                "INSERT INTO conversation_entries(id, lineage_id, parent_id, kind, message_json, created_at) "
                "VALUES (?,?,?,?,?,?)",
                [(i, lineage, p, k, m, now) for i, p, k, m in payload],
            )
            values = (
                record.head_id,
                record.scope,
                record.forked_from,
                record.forked_at,
                usage_json,
                deferred_json,
                json.dumps(record.branches),
                record.revision,
                record.format_version,
                now,
            )
            if stored:
                # title/metadata are owned by write_details: a save never changes them
                c.execute(
                    "UPDATE conversations SET head_id=?, scope=?, forked_from=?, forked_at=?, usage_json=?, "
                    "deferred_tool_requests_json=?, branches_json=?, revision=?, format_version=?, updated_at=? "
                    "WHERE conversation_id=?",
                    (*values, record.conversation_id),
                )
            else:
                c.execute(
                    "INSERT INTO conversations(head_id, scope, forked_from, forked_at, usage_json, "
                    "deferred_tool_requests_json, branches_json, revision, format_version, updated_at, "
                    "conversation_id, lineage_id, title, metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        *values,
                        record.conversation_id,
                        lineage,
                        record.title,
                        json.dumps(record.metadata) if record.metadata is not None else None,
                    ),
                )

    @staticmethod
    def _lineage_for_new(c: sqlite3.Connection, record: ConversationRecord, head_lineage: str | None) -> str:
        if head_lineage is not None:
            return head_lineage
        if record.forked_from is not None:
            r = c.execute(
                "SELECT lineage_id FROM conversations WHERE conversation_id = ?", (record.forked_from,)
            ).fetchone()
            if r is not None:
                return str(r[0])
        return record.conversation_id

    async def write_details(
        self,
        conversation_id: str,
        details: ConversationDetails,
        *,
        expected_revision: str,
        expected: ConversationDetails | None = None,
    ) -> ConversationRecord:
        sets, params = [], []
        if "title" in details:
            sets.append("title = ?")
            params.append(details["title"])
        if "metadata" in details:
            sets.append("metadata_json = ?")
            md = details["metadata"]
            params.append(json.dumps(md) if md is not None else None)
        where: list[str] = ["conversation_id = ?", "revision = ?"]
        wparams: list[Any] = [conversation_id, expected_revision]
        for key, value in (expected or {}).items():
            col = {"title": "title", "metadata": "metadata_json"}.get(key)
            if col is None:
                raise NotImplementedError(key)
            v = json.dumps(value) if key == "metadata" and value is not None else value
            where.append(f"{col} IS ?")
            wparams.append(v)
        async with self.db.write() as c:
            if sets:
                cur = c.execute(
                    f"UPDATE conversations SET {', '.join(sets)} WHERE {' AND '.join(where)}",
                    [*params, *wparams],
                )
                if cur.rowcount != 1:
                    raise ConversationConflict(conversation_id)
            row = c.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()
            if row is None or (not sets and row["revision"] != expected_revision):
                raise ConversationConflict(conversation_id)
        return _row_to_record(row)

    async def delete_record(self, conversation_id: str, *, expected_revision: str) -> None:
        async with self.db.write() as c:
            row = c.execute(
                "SELECT lineage_id FROM conversations WHERE conversation_id = ? AND revision = ?",
                (conversation_id, expected_revision),
            ).fetchone()
            if row is None:
                raise ConversationConflict(conversation_id)
            c.execute("DELETE FROM conversations WHERE conversation_id = ?", (conversation_id,))
            c.execute(_REACHABLE_SQL, {"lineage": row[0]})


__all__ = ["SqliteConversationStore"]
