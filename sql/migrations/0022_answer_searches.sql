-- M12-1 (docs/phases/M12.md §12.3): "Find answers" for a question. One search per question: its live state
-- (status, stage, attempt) and its last good result kept apart, so a failed Search again keeps the last list.
-- Candidates are works from OpenAlex that may answer the question; they become `papers` rows only on Read now.

CREATE TABLE answer_searches (
  item_id TEXT PRIMARY KEY REFERENCES research_items(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
  stage TEXT,
  attempt_at TEXT NOT NULL,
  error TEXT,
  ok_at TEXT,
  ranked TEXT CHECK (ranked IN ('ai', 'similarity', 'ai_failed')),
  wider INTEGER NOT NULL DEFAULT 0 CHECK (wider IN (0, 1)),
  seeds_json TEXT,
  agent_run_id TEXT
) WITHOUT ROWID;

CREATE TABLE answer_candidates (
  id TEXT PRIMARY KEY CHECK (id GLOB 'ac-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
  item_id TEXT NOT NULL REFERENCES research_items(id) ON DELETE CASCADE,
  work_key TEXT NOT NULL,
  record_json TEXT NOT NULL,
  origin TEXT NOT NULL CHECK (origin IN ('follow_up', 'wider')),
  cites_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  similarity REAL,
  likely TEXT CHECK (likely IN ('may_answer', 'related', 'unlikely')),
  why TEXT,
  evidence TEXT,
  screened INTEGER NOT NULL DEFAULT 0 CHECK (screened IN (0, 1)),
  paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  dismissed_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (item_id, work_key)
);
CREATE INDEX ix_answer_candidates_paper_id ON answer_candidates(paper_id);
CREATE INDEX ix_answer_candidates_cites_paper_id ON answer_candidates(cites_paper_id);
