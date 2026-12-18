-- M9a-2 (docs/phases/M9a.md §9.2): experiments and the research journal.

-- An experiment (an "experiment idea" in Questions is a research_items row; this is the thing you run).
-- Its folder is derived from the id (~/.paperpath/experiments/<id>/), never stored. Removing one sets
-- deleted_at and moves the folder aside. status: planned | running | done | dropped (checked in code,
-- so later phases can add states without a rebuild).
CREATE TABLE experiments (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  hypothesis TEXT,
  status TEXT NOT NULL,
  command TEXT NOT NULL DEFAULT 'python main.py',
  timeout_s INTEGER NOT NULL DEFAULT 1800,
  runner_id TEXT REFERENCES runners(id) ON DELETE SET NULL,
  env_hash TEXT,                           -- the last environment it ran with (Clean up keeps it)
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX ix_experiments_runner_id ON experiments(runner_id);
CREATE INDEX ix_experiments_updated ON experiments(updated_at) WHERE deleted_at IS NULL;

CREATE TABLE experiment_papers (
  experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  PRIMARY KEY (experiment_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX ix_experiment_papers_paper_id ON experiment_papers(paper_id);

-- The ideas (research_items) an experiment came from.
CREATE TABLE experiment_items (
  experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES research_items(id) ON DELETE CASCADE,
  PRIMARY KEY (experiment_id, item_id)
) WITHOUT ROWID;
CREATE INDEX ix_experiment_items_item_id ON experiment_items(item_id);

-- A run that belongs to an experiment (exercise runs keep level_id / workspace_id).
ALTER TABLE impl_runs ADD COLUMN experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL;
CREATE INDEX ix_impl_runs_experiment_id ON impl_runs(experiment_id, created_at);

-- The journal: notes (on an experiment, a paper, or nothing) and finished runs. A run entry keeps only
-- run_id and your note: status, runner, time, cost and log are read live from impl_runs. kind: note | run
-- (checked in code; M10 adds agent entries).
CREATE TABLE journal_entries (
  id TEXT PRIMARY KEY,
  experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
  paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  kind TEXT NOT NULL,
  body_md TEXT NOT NULL DEFAULT '',
  run_id TEXT REFERENCES impl_runs(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_journal_entries_experiment_id ON journal_entries(experiment_id, created_at);
CREATE INDEX ix_journal_entries_created ON journal_entries(created_at);
CREATE INDEX ix_journal_entries_paper_id ON journal_entries(paper_id);
CREATE UNIQUE INDEX uq_journal_entries_run_id ON journal_entries(run_id);
