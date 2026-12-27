-- M15 (docs/phases/M15.md): how long a primary paper takes, end to end and per pass; experiment milestones.
--
-- focus_slots: one row per 15 s of the learner's focus (slot = unix seconds // 15), first writer wins. The
-- paper and the experiment the slot went to are columns; pass_no is the paper's current pass at that time.
-- The backfill from activity_events 'read' rows runs once at boot (services/focus.py), not here.
CREATE TABLE focus_slots (
  slot INTEGER PRIMARY KEY,
  paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
  pass_no INTEGER CHECK (pass_no BETWEEN 1 AND 5),
  surface TEXT NOT NULL CHECK (surface IN ('read', 'passes', 'discussion', 'experiment')),
  source TEXT NOT NULL CHECK (source IN ('live', 'backfill'))
);
CREATE INDEX ix_focus_slots_paper_id_pass_no ON focus_slots(paper_id, pass_no, slot, surface);
CREATE INDEX ix_focus_slots_experiment_id ON focus_slots(experiment_id, slot);

-- the backfill's stored verdicts: a pass whose answers were written where nothing was timed is partial
CREATE TABLE pass_time (
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  pass_no INTEGER NOT NULL CHECK (pass_no BETWEEN 1 AND 5),
  partial INTEGER NOT NULL CHECK (partial IN (0, 1)),
  PRIMARY KEY (paper_id, pass_no)
) WITHOUT ROWID;

-- reading time now comes from read slots
ALTER TABLE reading_progress DROP COLUMN active_seconds;

-- experiment milestones (§15.6.5): UTC to the second, written by services/milestones.py only
ALTER TABLE experiments ADD COLUMN coding_at TEXT;
ALTER TABLE experiments ADD COLUMN coding_approx INTEGER NOT NULL DEFAULT 0 CHECK (coding_approx IN (0, 1));
ALTER TABLE experiments ADD COLUMN first_run_at TEXT;
ALTER TABLE experiments ADD COLUMN first_run_kind TEXT CHECK (first_run_kind IN ('run', 'cell'));
ALTER TABLE experiments ADD COLUMN done_at TEXT;
ALTER TABLE experiments ADD COLUMN done_day TEXT;
