-- M13 (docs/phases/M13.md §13.2): a reader question is pinned to its passage by an annotation of kind
-- 'question'. Several questions can share one pin (independent items, one anchor). pin_tried_sha records the
-- file version an old, pinless reader question was last searched on, so it's tried again only on a new file.

ALTER TABLE research_items ADD COLUMN annotation_id TEXT REFERENCES annotations(id) ON DELETE SET NULL;
ALTER TABLE research_items ADD COLUMN pin_tried_sha TEXT;
CREATE INDEX ix_research_items_annotation_id ON research_items(annotation_id);
