-- M8 (docs/phases/M8.md): a quiz result that outlives its path, combined paths, a question's path.

-- Each paper's best submitted quiz score, on any path. Quiz rows go when their node does (a rebuild or a
-- deleted path), so carry-over reads this instead. path_title is frozen: the path may be gone.
CREATE TABLE paper_quiz_best (
  paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
  best_score REAL NOT NULL,
  at TEXT NOT NULL,
  path_title TEXT
);
INSERT INTO paper_quiz_best (paper_id, best_score, at, path_title)
SELECT q.paper_id, q.score, coalesce(q.completed_at, q.created_at),
       (SELECT pa.title FROM path_nodes n JOIN paths pa ON pa.id = n.path_id WHERE n.id = q.path_node_id)
FROM quizzes q
WHERE q.status = 'submitted' AND q.score IS NOT NULL AND q.paper_id IS NOT NULL
  AND q.score = (SELECT max(q2.score) FROM quizzes q2 WHERE q2.paper_id = q.paper_id AND q2.status = 'submitted')
GROUP BY q.paper_id;

-- A combined path's parents (an extension keeps using paths.parent_path_id).
CREATE TABLE path_parents (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  parent_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  PRIMARY KEY (path_id, parent_id),
  CHECK (path_id != parent_id)
);
CREATE INDEX ix_path_parents_parent ON path_parents(parent_id);

-- The path built toward a question (one live child per item).
ALTER TABLE research_items ADD COLUMN child_path_id TEXT REFERENCES paths(id) ON DELETE SET NULL;
CREATE INDEX ix_research_items_child_path_id ON research_items(child_path_id);
