-- 0003_paths — M3 path builder (docs/phases/M3.md W3).
-- One row per pipeline step of a path build: what the build log shows, and the saved result that lets a
-- re-run skip the model calls it already made (intent, concepts, pedagogy).
CREATE TABLE path_build_steps (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  step TEXT NOT NULL,                      -- intent | seeds | expand | score | select | concepts | order | pedagogy | impl | done
  idx INTEGER NOT NULL,
  status TEXT NOT NULL,                    -- running | ok | error | skipped
  detail TEXT, result_json TEXT, started_at TEXT, updated_at TEXT,
  PRIMARY KEY (path_id, step)
) WITHOUT ROWID;
-- Where the papers came from (s2 | openalex), the model the agents ran on, why a build failed,
-- and the stage names and summaries from the pedagogy pass ([{title, summary}]).
ALTER TABLE paths ADD COLUMN source TEXT;
ALTER TABLE paths ADD COLUMN model_label TEXT;
ALTER TABLE paths ADD COLUMN error TEXT;
ALTER TABLE paths ADD COLUMN stages_json TEXT;
