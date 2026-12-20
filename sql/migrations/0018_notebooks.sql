-- M9b-1b (docs/phases/M9b.md §9b.2, §9b.3): notebook kernel sessions and the requests sent to them.
-- One live session per notebook (the partial unique index), even from two tabs. A session's machine is a
-- runner (RESTRICT: a runner can't be removed under a session). Paid columns are filled from M9b-2.

CREATE TABLE notebook_sessions (
  id TEXT PRIMARY KEY CHECK (id GLOB 'nbs-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
  experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  notebook TEXT NOT NULL,
  runner_id TEXT NOT NULL REFERENCES runners(id) ON DELETE RESTRICT,
  kind TEXT NOT NULL,                      -- local | ssh | runpod | modal
  status TEXT NOT NULL CHECK (status IN ('starting', 'ready', 'ended')),
  end_reason TEXT,                         -- stopped | idle | deadline | crashed | lost | failed
  ref_json TEXT,
  env_hash TEXT NOT NULL,
  idle_timeout_s INTEGER NOT NULL,
  deadline_at TEXT,
  price_per_hr REAL,
  cost_estimate REAL,
  budget_cap REAL,
  cost_actual REAL,
  gen INTEGER NOT NULL DEFAULT 0,
  last_seen_at TEXT,
  last_activity_at TEXT,
  started_at TEXT NOT NULL,
  ended_at TEXT
);
CREATE UNIQUE INDEX uq_notebook_sessions_live ON notebook_sessions(experiment_id, notebook) WHERE status != 'ended';
CREATE INDEX ix_notebook_sessions_runner_id ON notebook_sessions(runner_id);
CREATE INDEX ix_notebook_sessions_status ON notebook_sessions(status);

CREATE TABLE notebook_requests (
  session_id TEXT NOT NULL REFERENCES notebook_sessions(id) ON DELETE CASCADE,
  gen INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  batch TEXT NOT NULL,
  cell_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'ok', 'error', 'aborted')),
  execution_count INTEGER,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  PRIMARY KEY (session_id, gen, seq)
) WITHOUT ROWID;

ALTER TABLE journal_entries ADD COLUMN session_id TEXT REFERENCES notebook_sessions(id) ON DELETE SET NULL;
CREATE INDEX ix_journal_entries_session_id ON journal_entries(session_id);
CREATE UNIQUE INDEX uq_journal_entries_session_id ON journal_entries(session_id);
