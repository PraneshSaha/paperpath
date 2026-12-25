-- M14a (docs/phases/M14.md §14.2): a score with every pass review. One row per scoring of one pass's
-- answers (pass 2 per path). result_json snapshots the questions, the per-question scores and points, and
-- only verified evidence. A thread keeps the score its review started from (pass_score_id, never changed)
-- and the numbering of its answers (review_items_json: [{n, key, question}], append-only, §14.1.8).

CREATE TABLE pass_scores (
  id TEXT PRIMARY KEY,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  pass_no INTEGER NOT NULL CHECK (pass_no BETWEEN 1 AND 5),
  path_id TEXT REFERENCES paths(id) ON DELETE CASCADE,
  paper_file_id INTEGER REFERENCES paper_files(id) ON DELETE SET NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
  answers_hash TEXT NOT NULL,
  overall REAL,
  answered INTEGER,
  scored INTEGER,
  result_json TEXT,
  error TEXT,
  agent_run_id TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX ix_pass_scores_paper_id_pass_no ON pass_scores(paper_id, pass_no, created_at);
CREATE INDEX ix_pass_scores_path_id ON pass_scores(path_id);
CREATE INDEX ix_pass_scores_paper_file_id ON pass_scores(paper_file_id);
CREATE UNIQUE INDEX uq_pass_scores_running ON pass_scores(paper_id, pass_no, ifnull(path_id, ''))
  WHERE status = 'running';

ALTER TABLE threads ADD COLUMN pass_score_id TEXT REFERENCES pass_scores(id) ON DELETE SET NULL;
CREATE INDEX ix_threads_pass_score_id ON threads(pass_score_id);
ALTER TABLE threads ADD COLUMN review_items_json TEXT;
