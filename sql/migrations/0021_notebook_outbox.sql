-- M9b-3 (docs/phases/M9b.md §9b.4a, Fable §R3-1, R3-2): a Modal session's messages to its sandbox go over the
-- main process's stdin. Each one is recorded here first, with an id allocated in the same transaction as the
-- request it carries; the bridge applies ids strictly in order and acks them in its state.json, and anything
-- unacked is sent again. `stdin_index` is the next index of the stdin writer, kept across PaperPath restarts.

CREATE TABLE notebook_outbox (
  session_id TEXT NOT NULL REFERENCES notebook_sessions(id) ON DELETE CASCADE,
  id INTEGER NOT NULL CHECK (id >= 1),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  acked_at TEXT,
  PRIMARY KEY (session_id, id)
) WITHOUT ROWID;

ALTER TABLE notebook_sessions ADD COLUMN stdin_index INTEGER;
