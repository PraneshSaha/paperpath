-- M9a-1 (docs/phases/M9a.md §9.1): runs that don't belong to an exercise, and spend per provider.

-- Spend per (month, provider). The monthly caps live in each runner's config (cap_usd was never read).
CREATE TABLE spend (
  month TEXT NOT NULL,
  provider TEXT NOT NULL,
  usd REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (month, provider)
);
INSERT INTO spend (month, provider, usd) SELECT month, 'runpod', runpod_usd FROM spend_ledger WHERE runpod_usd != 0;
DROP TABLE spend_ledger;

-- impl_runs: workspace_id becomes nullable (an experiment's run has none; M9a-2 adds experiment_id).
-- Nothing references impl_runs, so it is rebuilt in place; rows keep their rowid order, which ties are
-- broken by. Columns are listed: 0005/0006 appended some by ALTER.
CREATE TABLE impl_runs_new (
  id TEXT PRIMARY KEY, workspace_id TEXT REFERENCES impl_workspaces(id) ON DELETE CASCADE,
  runner_id TEXT NOT NULL REFERENCES runners(id) ON DELETE RESTRICT,   -- runners with runs are archived, not deleted
  level INTEGER, status TEXT NOT NULL,     -- queued|provisioning|running|succeeded|failed|cancelled|timed_out
  cmd_json TEXT, log_path TEXT, tb_logdir TEXT, result_json TEXT,
  cost_estimate REAL, cost_actual REAL, budget_cap REAL,
  remote_ref_json TEXT,                    -- where it runs; a paid machine's handle is written BEFORE it exists
  deadman_deadline TEXT, created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT,
  level_id TEXT REFERENCES impl_levels(id) ON DELETE CASCADE,
  kind TEXT,                               -- tests | train | validate (experiments: command, M9a-2)
  price_per_hr REAL
);
INSERT INTO impl_runs_new (rowid, id, workspace_id, runner_id, level, status, cmd_json, log_path, tb_logdir, result_json,
  cost_estimate, cost_actual, budget_cap, remote_ref_json, deadman_deadline, created_at, started_at, ended_at, level_id,
  kind, price_per_hr)
SELECT rowid, id, workspace_id, runner_id, level, status, cmd_json, log_path, tb_logdir, result_json,
  cost_estimate, cost_actual, budget_cap, remote_ref_json, deadman_deadline, created_at, started_at, ended_at, level_id,
  kind, price_per_hr
FROM impl_runs ORDER BY rowid;
DROP TABLE impl_runs;
ALTER TABLE impl_runs_new RENAME TO impl_runs;
CREATE INDEX ix_impl_runs_level_id ON impl_runs(level_id, created_at);
CREATE INDEX ix_impl_runs_live ON impl_runs(created_at) WHERE status IN ('queued','provisioning','running');
CREATE INDEX ix_impl_runs_runner_id ON impl_runs(runner_id);
CREATE INDEX ix_impl_runs_workspace_id_created_at ON impl_runs(workspace_id, created_at);
