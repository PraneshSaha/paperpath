-- 0004_m4 — M4 quizzes, review and streak (docs/phases/M4.md W1).
-- Path setting: a sub-70% quiz keeps the next paper locked (PLAN §7.1; off by default, default from prefs).
ALTER TABLE paths ADD COLUMN require_pass INTEGER;
-- Quiz generation runs as a job: which one, and why it failed (a sentence for the UI).
ALTER TABLE quizzes ADD COLUMN job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL;
ALTER TABLE quizzes ADD COLUMN error TEXT;
-- Answers saved while you work, before submit: {question_id: response}.
ALTER TABLE quiz_sessions ADD COLUMN draft_json TEXT;
-- Where a review card points back to (feedback links to the page), and the highlight it came from.
ALTER TABLE review_cards ADD COLUMN paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL;
ALTER TABLE review_cards ADD COLUMN page INTEGER;
ALTER TABLE review_cards ADD COLUMN annotation_id TEXT REFERENCES annotations(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX uq_review_cards_source ON review_cards(source_kind, source_id);
CREATE INDEX ix_review_cards_due ON review_cards(is_suspended, due_at);
CREATE INDEX ix_review_logs_card ON review_logs(card_id, reviewed_at);
-- Mastery history for the concept card: one row per observation.
CREATE TABLE mastery_events (
  id INTEGER PRIMARY KEY, concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  source TEXT NOT NULL, value REAL NOT NULL, mastery REAL NOT NULL, at TEXT NOT NULL
);
CREATE INDEX ix_mastery_events_concept ON mastery_events(concept_id, at);
-- The goal is frozen at day start; so is its explanation ("Why is today's goal N?").
ALTER TABLE daily_stats ADD COLUMN why_json TEXT;
CREATE INDEX ix_quizzes_job_id ON quizzes(job_id);
CREATE INDEX ix_review_cards_annotation_id ON review_cards(annotation_id);
CREATE INDEX ix_review_cards_paper_id ON review_cards(paper_id);
