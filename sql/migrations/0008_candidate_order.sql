-- 0008_candidate_order — what ordering needs to know about a candidate, saved with the draft so an
-- edit orders the path the way the build did: its family of approaches (a map's stages), whether it is
-- the method a story is about, and the survey check's verdict / companion status.
ALTER TABLE candidate_pool ADD COLUMN order_json TEXT;
