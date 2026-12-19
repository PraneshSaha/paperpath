-- M10a (docs/phases/M10a.md): primary papers follow the steps (passes → quiz → implementation → finish).
-- steps_met_at: finished through the steps (never rechecked); reopened_at / reopen_seen_at: finished before
-- the rule and reopened, with a one-time notice in the reader.
ALTER TABLE reading_progress ADD COLUMN steps_met_at TEXT;
ALTER TABLE reading_progress ADD COLUMN reopened_at TEXT;
ALTER TABLE reading_progress ADD COLUMN reopen_seen_at TEXT;
