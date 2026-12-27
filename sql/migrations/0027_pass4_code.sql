-- M16 (docs/phases/M16.md): pass 4 implements one core mechanism in code; full reproduction is its own goal.
--
-- No existing row's content changes: every experiment_papers row reads purpose = NULL, and the learner's
-- answers, passes and experiments are untouched. Nothing is linked as pass 4's or Reproduce's until the
-- learner presses a button.

-- suggested mechanisms for pass 4 (§16.1.3); filled_json keeps the exact text "Use this" wrote, per answer
-- key, so an unedited suggestion is never graded as the learner's own (§16.1.9)
CREATE TABLE mechanism_suggestions (
  id TEXT PRIMARY KEY,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  paper_file_id INTEGER REFERENCES paper_files(id) ON DELETE SET NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
  inputs_hash TEXT NOT NULL,
  result_json TEXT,
  chosen_n INTEGER,
  chosen_at TEXT,
  filled_json TEXT,
  error TEXT,
  agent_run_id TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX ix_mechanism_suggestions_paper_id ON mechanism_suggestions(paper_id, created_at);
CREATE INDEX ix_mechanism_suggestions_paper_file_id ON mechanism_suggestions(paper_file_id);
CREATE UNIQUE INDEX uq_mechanism_suggestions_running ON mechanism_suggestions(paper_id) WHERE status = 'running';

-- why an experiment is linked to a paper: its pass 4 code, or toward the Reproduce goal; set only by the
-- learner. An experiment is pass 4's for at most one paper.
ALTER TABLE experiment_papers ADD COLUMN purpose TEXT CHECK (purpose IN ('pass4', 'reproduce'));
CREATE UNIQUE INDEX uq_experiment_papers_pass4 ON experiment_papers(experiment_id) WHERE purpose = 'pass4';

-- the optional Reproduce goal, per paper (§16.1.6): never gates the steps
CREATE TABLE reproduce_goals (
  paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK (status IN ('active', 'done')),
  note TEXT,
  started_at TEXT NOT NULL,
  done_at TEXT
);
