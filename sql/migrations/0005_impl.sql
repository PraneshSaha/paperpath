-- 0005_impl — M5 implementation exercises, local runner and environments (docs/phases/M5.md W1).
-- One exercise per path node holds up to three levels; each level is authored (and validated) on its own.
CREATE TABLE impl_levels (
  id TEXT PRIMARY KEY, exercise_id TEXT NOT NULL REFERENCES impl_exercises(id) ON DELETE CASCADE,
  level INTEGER NOT NULL,                  -- 1 components · 2 assemble · 3 train on a subset
  status TEXT NOT NULL,                    -- authoring | ready | failed
  title TEXT, spec_md TEXT, checklist_json TEXT, from_paper TEXT,
  files_json TEXT,                         -- skeleton {path: text}
  tests_json TEXT,                         -- hidden pytest files {path: text}; shown read-only, never editable
  solution_json TEXT,                      -- hidden until "Show solution"
  requirements_json TEXT, env_hash TEXT, threshold_json TEXT, dataset_json TEXT,
  attempts INTEGER NOT NULL DEFAULT 0, error TEXT, job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
  passed_at TEXT, assisted INTEGER NOT NULL DEFAULT 0, solution_seen INTEGER NOT NULL DEFAULT 0,
  points_awarded REAL NOT NULL DEFAULT 0,
  timeout_s INTEGER,                       -- L3: your choice (default 10 min, up to 2 h)
  subset_id TEXT REFERENCES dataset_subsets(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_impl_levels_exercise_level ON impl_levels(exercise_id, level);
CREATE INDEX ix_impl_levels_job_id ON impl_levels(job_id);
CREATE INDEX ix_impl_levels_subset_id ON impl_levels(subset_id);

-- Hints and failure explanations, in order (hint levels escalate 1 → 3).
CREATE TABLE impl_hints (
  id TEXT PRIMARY KEY, level_id TEXT NOT NULL REFERENCES impl_levels(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                      -- hint | explain
  n INTEGER NOT NULL, test_name TEXT, text TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX ix_impl_hints_level ON impl_hints(level_id, created_at);
-- A uv venv per requirements hash (~/.paperpath/envs/<hash>), installed once after you confirm it.
CREATE TABLE impl_envs (
  hash TEXT PRIMARY KEY, path TEXT NOT NULL, packages_json TEXT NOT NULL,
  status TEXT NOT NULL,                    -- pending | installing | ready | failed
  size_bytes INTEGER, error TEXT, job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, used_at TEXT
);
CREATE INDEX ix_impl_envs_job_id ON impl_envs(job_id);
-- Runs belong to a level (tests or training) as well as a workspace.
ALTER TABLE impl_runs ADD COLUMN level_id TEXT REFERENCES impl_levels(id) ON DELETE CASCADE;
ALTER TABLE impl_runs ADD COLUMN kind TEXT;   -- tests | train | validate
CREATE INDEX ix_impl_runs_level_id ON impl_runs(level_id, created_at);
CREATE UNIQUE INDEX uq_impl_exercises_node ON impl_exercises(path_node_id);
CREATE UNIQUE INDEX uq_impl_workspaces_exercise ON impl_workspaces(exercise_id);
-- The local runner always exists (SSH and RunPod are added in M6).
INSERT INTO runners(id, kind, name, config_json, is_default, created_at)
  VALUES ('local', 'local', 'Local', '{}', 1, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
