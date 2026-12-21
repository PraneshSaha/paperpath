-- M11-1 (docs/phases/M11.md §11.2): findings, each the learner's answer to one question with their own
-- verdict; questions tested by several experiments; a question's stage is derived (research_items.stage),
-- so the stored status is only the learner's own mark (open, answered, dropped).

CREATE TABLE findings (
  id TEXT PRIMARY KEY CHECK (id GLOB 'fd-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
  item_id TEXT NOT NULL REFERENCES research_items(id) ON DELETE CASCADE,
  verdict TEXT NOT NULL CHECK (verdict IN ('supported', 'refuted', 'mixed', 'inconclusive')),
  answers INTEGER NOT NULL DEFAULT 0 CHECK (answers IN (0, 1)),
  body_md TEXT NOT NULL,
  experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
  run_id TEXT REFERENCES impl_runs(id) ON DELETE SET NULL,
  session_id TEXT REFERENCES notebook_sessions(id) ON DELETE SET NULL,
  paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  metrics_json TEXT,
  drafted INTEGER NOT NULL DEFAULT 0 CHECK (drafted IN (0, 1)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_findings_item_id ON findings(item_id, created_at);
CREATE INDEX ix_findings_experiment_id ON findings(experiment_id);
CREATE INDEX ix_findings_run_id ON findings(run_id);
CREATE INDEX ix_findings_session_id ON findings(session_id);
CREATE INDEX ix_findings_paper_id ON findings(paper_id);
CREATE INDEX ix_findings_created_at ON findings(created_at);

-- "raised by": a question made from a finding (used from M11-3)
ALTER TABLE research_items ADD COLUMN parent_finding_id TEXT REFERENCES findings(id) ON DELETE SET NULL;
CREATE INDEX ix_research_items_parent_finding_id ON research_items(parent_finding_id);

-- the order questions were put under test
ALTER TABLE experiment_items ADD COLUMN added_at TEXT;
UPDATE experiment_items SET added_at = (SELECT created_at FROM experiments e WHERE e.id = experiment_items.experiment_id);

-- `exploring` is now derived (a path extended from it, or an experiment testing it): back to the learner's mark
UPDATE research_items SET status = 'open' WHERE status = 'exploring';
