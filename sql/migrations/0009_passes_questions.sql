-- 0009_passes_questions — M7: primary papers, the five passes, the question bank (docs/phases/M7.md).

-- The learner's primary decision per path and paper. Keyed on the paper, because a rebuild mints new node
-- ids. A row exists only once the learner decides: 1 = primary, 0 = a dismissed suggestion or an unmarked
-- paper. Suggestions themselves are read live from path_nodes.is_anchor on topic paths.
CREATE TABLE path_primary (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  is_primary INTEGER NOT NULL,
  decided_at TEXT NOT NULL,
  PRIMARY KEY (path_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX ix_path_primary_paper_id ON path_primary(paper_id);

-- Pass 2's dimensions belong to a path. Soft-deleted, so removing one never drops an answer.
-- source: agent | learner. dims_status on paths tracks the proposing job.
CREATE TABLE path_dimensions (
  id TEXT PRIMARY KEY,
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  name TEXT NOT NULL, question TEXT NOT NULL, source TEXT NOT NULL, order_idx INTEGER NOT NULL,
  is_suggestion INTEGER NOT NULL DEFAULT 0,   -- proposed again after the learner had dimensions: Keep / Skip
  created_at TEXT NOT NULL, deleted_at TEXT
);
CREATE INDEX ix_path_dimensions_path_id ON path_dimensions(path_id, order_idx);
ALTER TABLE paths ADD COLUMN dims_status TEXT;      -- NULL | proposing | ready | failed | no_model
ALTER TABLE paths ADD COLUMN dims_job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL;
ALTER TABLE paths ADD COLUMN dims_error TEXT;
CREATE INDEX ix_paths_dims_job_id ON paths(dims_job_id);

-- The learner's pass answers, per paper (passes are about the paper). question_key: p1.problem,
-- p2.dim-<dimension id>, p3.assumptions, p5.next, …
CREATE TABLE pass_answers (
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  question_key TEXT NOT NULL,
  text TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (paper_id, question_key)
) WITHOUT ROWID;

-- A pass the learner marked done (pass 1–5).
CREATE TABLE pass_progress (
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  pass_no INTEGER NOT NULL,
  done_at TEXT NOT NULL,
  PRIMARY KEY (paper_id, pass_no)
) WITHOUT ROWID;

-- The question bank: questions and experiment ideas, across paths. Made from a selection in a pass answer
-- (source_paper_id + source_key + source_quote), from a revealed open problem (source_key 'op:<id>'), or typed.
CREATE TABLE research_items (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,                 -- question | experiment
  text TEXT NOT NULL,
  status TEXT NOT NULL,               -- open | exploring | answered | dropped
  notes TEXT,
  path_id TEXT REFERENCES paths(id) ON DELETE SET NULL,
  source_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  source_key TEXT, source_quote TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX ix_research_items_path_id ON research_items(path_id);
CREATE INDEX ix_research_items_source_paper_id ON research_items(source_paper_id);
CREATE INDEX ix_research_items_status_updated_at ON research_items(status, updated_at);

CREATE TABLE research_item_papers (
  item_id TEXT NOT NULL REFERENCES research_items(id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX ix_research_item_papers_paper_id ON research_item_papers(paper_id);

-- "Discuss this pass": a thread that reviews one pass of the learner's answers (Socratic, not an answer
-- key). Later turns in it stay in review mode and see the learner's latest answers.
ALTER TABLE threads ADD COLUMN pass_no INTEGER;
