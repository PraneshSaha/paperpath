-- SQLite-only objects as designed in PLAN §10 (baseline)
CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='id');
CREATE VIRTUAL TABLE vec_chunks USING vec0(embedding float[384]);
