-- 0006_remote_open_problems — M6: SSH and RunPod runners, open problems, the Socratic stage, Extend
-- (docs/phases/M6.md W1).

-- The runner an exercise's runs go to (NULL = the default runner).
ALTER TABLE impl_workspaces ADD COLUMN runner_id TEXT REFERENCES runners(id) ON DELETE SET NULL;
CREATE INDEX ix_impl_workspaces_runner_id ON impl_workspaces(runner_id);

-- Remote runs: where the run lives (host, folder, pid; pod id and name) is in remote_ref_json, written
-- before anything is created remotely. GPU price at start, for the cost so far.
ALTER TABLE impl_runs ADD COLUMN price_per_hr REAL;

-- Open problems (build step 9): mined after finalise, hidden until the Socratic stage's reveal.
ALTER TABLE paths ADD COLUMN op_status TEXT;          -- NULL | mining | ready | failed
ALTER TABLE paths ADD COLUMN op_job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL;
ALTER TABLE paths ADD COLUMN op_error TEXT;
CREATE INDEX ix_paths_op_job_id ON paths(op_job_id);
ALTER TABLE open_problems ADD COLUMN order_idx INTEGER;
ALTER TABLE open_problems ADD COLUMN why_hard TEXT;
ALTER TABLE open_problems ADD COLUMN created_at TEXT;
ALTER TABLE open_problems ADD COLUMN child_path_id TEXT REFERENCES paths(id) ON DELETE SET NULL;
CREATE INDEX ix_open_problems_child_path_id ON open_problems(child_path_id);

-- The Socratic session: your first answer, the conversation, the assessment, points once.
ALTER TABLE socratic_sessions ADD COLUMN turns INTEGER NOT NULL DEFAULT 0;
ALTER TABLE socratic_sessions ADD COLUMN transcript_json TEXT;   -- [{who: learner|opponent, text}] in order
ALTER TABLE socratic_sessions ADD COLUMN points_awarded REAL NOT NULL DEFAULT 0;
ALTER TABLE socratic_sessions ADD COLUMN created_at TEXT;
ALTER TABLE socratic_sessions ADD COLUMN completed_at TEXT;
