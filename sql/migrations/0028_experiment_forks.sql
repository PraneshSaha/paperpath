-- M17 (docs/phases/M17.md §17.2): fork an experiment from one or more earlier ones.
--
-- Two new tables, both empty after the migration: no existing row changes. An experiment's parents are
-- fixed when it's created (no cycle can form). The child-side keys cascade; the parent-side keys
-- (`parent_id`, `source_experiment_id`) RESTRICT, so a hard delete of a parent can never silently erase its
-- children's lineage and provenance. Soft delete (`deleted_at`) leaves both tables alone.

-- the parents a fork was made from, in the order given, with how many files came from each
CREATE TABLE experiment_parents (
  child_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  parent_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE RESTRICT,
  position INTEGER NOT NULL CHECK (position BETWEEN 0 AND 3),
  files INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY (child_id, parent_id),
  CHECK (child_id != parent_id)
) WITHOUT ROWID;
CREATE INDEX ix_experiment_parents_parent_id ON experiment_parents(parent_id);

-- one row per copied file: where it came from and the hash, size and mtime of the bytes the child got
CREATE TABLE experiment_file_sources (
  experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  source_experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE RESTRICT,
  source_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (experiment_id, path)
) WITHOUT ROWID;
CREATE INDEX ix_experiment_file_sources_source_experiment_id ON experiment_file_sources(source_experiment_id);
