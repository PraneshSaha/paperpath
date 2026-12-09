-- 0002_reader — M1 library + reader (docs/phases/M1.md W1).
-- Start offset of every page in the canonical (pypdfium2) text, as a JSON int array of length page_count.
-- Annotation text_offset values and selection-rect → text resolution are relative to this.
ALTER TABLE paper_files ADD COLUMN page_offsets_json TEXT;
-- Identification outcome: confirmed | needs_confirm | unidentified (NULL until identified).
ALTER TABLE paper_files ADD COLUMN identify_status TEXT;
-- Up to 5 candidates for the "Is this …?" prompt: [{title, year, authors, ids, score, source}].
ALTER TABLE paper_files ADD COLUMN identify_candidates_json TEXT;
-- The Library screen lists only library papers; `papers` also holds every paper seen in citation graphs.
CREATE INDEX ix_papers_in_library ON papers(id) WHERE is_in_library = 1;
