-- M18 (docs/phases/M18.md §18.3): a path can expand from one paper of another path toward a direction.
--
-- `seed_paper_id` is that paper. It is a real foreign key, so a merge of two paper rows follows it
-- (services/library.py `_PAPER_REFS`) and deleting the paper leaves the path with NULL ("Expanded from a
-- removed paper"). The direction itself lives in `input_json` with the other build options. No backfill:
-- every existing path keeps NULL.
ALTER TABLE paths ADD COLUMN seed_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL;
CREATE INDEX ix_paths_seed_paper_id ON paths(seed_paper_id);
