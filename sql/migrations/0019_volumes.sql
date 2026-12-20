-- M9c-1 (docs/phases/M9c.md §c.6): managed volumes, their immutable versions, and what runs and notebook
-- sessions attach. Folders live in ~/.paperpath/volumes/<id>/ and are always derived from the id.

CREATE TABLE volumes (
  id TEXT PRIMARY KEY CHECK (id GLOB 'vol-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
  name TEXT NOT NULL,
  env_name TEXT NOT NULL,
  keep_versions INTEGER NOT NULL DEFAULT 3 CHECK (keep_versions BETWEEN 1 AND 50),
  checkpoint_glob TEXT,
  created_at TEXT NOT NULL,
  archived_at TEXT
);
CREATE UNIQUE INDEX uq_volumes_name ON volumes(name) WHERE archived_at IS NULL;
CREATE UNIQUE INDEX uq_volumes_env_name ON volumes(env_name) WHERE archived_at IS NULL;

CREATE TABLE volume_versions (
  volume_id TEXT NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
  n INTEGER NOT NULL CHECK (n >= 1),
  files INTEGER NOT NULL,
  bytes INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'local' CHECK (state IN ('local', 'remote_only')),
  run_id TEXT REFERENCES impl_runs(id) ON DELETE SET NULL,
  session_id TEXT REFERENCES notebook_sessions(id) ON DELETE SET NULL,
  note TEXT,                               -- empty | outputs of run-… | continue
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY (volume_id, n)
) WITHOUT ROWID;
CREATE INDEX ix_volume_versions_run_id ON volume_versions(run_id);
CREATE INDEX ix_volume_versions_session_id ON volume_versions(session_id);

CREATE TABLE volume_attachments (
  id TEXT PRIMARY KEY,
  run_id TEXT REFERENCES impl_runs(id) ON DELETE CASCADE,
  session_id TEXT REFERENCES notebook_sessions(id) ON DELETE CASCADE,
  volume_id TEXT NOT NULL REFERENCES volumes(id) ON DELETE RESTRICT,
  mount_name TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('ro', 'rw')),
  version_in INTEGER NOT NULL,
  version_out INTEGER,
  resume_from TEXT,
  state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'syncing', 'released')),
  sync_state TEXT CHECK (sync_state IN ('synced', 'partial', 'failed')),
  last_sync_at TEXT,
  message TEXT,
  created_at TEXT NOT NULL,
  CHECK ((run_id IS NULL) != (session_id IS NULL)),
  UNIQUE (run_id, volume_id),
  UNIQUE (session_id, volume_id)
);
CREATE UNIQUE INDEX uq_volume_attachments_writer ON volume_attachments(volume_id) WHERE mode = 'rw' AND state != 'released';
CREATE INDEX ix_volume_attachments_volume_id ON volume_attachments(volume_id);

CREATE TABLE volume_caches (
  volume_id TEXT NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
  runner_id TEXT NOT NULL REFERENCES runners(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  synced_at TEXT NOT NULL,
  PRIMARY KEY (volume_id, runner_id)
) WITHOUT ROWID;
CREATE INDEX ix_volume_caches_runner_id ON volume_caches(runner_id);

CREATE TABLE experiment_volumes (
  experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  volume_id TEXT NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
  mode TEXT NOT NULL CHECK (mode IN ('ro', 'rw')),
  PRIMARY KEY (experiment_id, volume_id)
) WITHOUT ROWID;
CREATE INDEX ix_experiment_volumes_volume_id ON experiment_volumes(volume_id);
