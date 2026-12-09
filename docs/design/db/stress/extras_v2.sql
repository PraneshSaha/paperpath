-- SQLite-only objects, v2
-- vectors partitioned by file so per-paper KNN is exact and only scans that paper's chunks
CREATE VIRTUAL TABLE vec_chunks USING vec0(embedding float[384], paper_file_n integer partition key, chunk_size=128);
-- FTS over chunks; per-paper search uses rowid BETWEEN paper_files.chunk_lo AND chunk_hi (pushed into FTS5)
CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER trg_chunks_ai AFTER INSERT ON chunks BEGIN INSERT INTO chunks_fts(rowid,text) VALUES (new.id,new.text); END;
CREATE TRIGGER trg_chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES ('delete',old.id,old.text);
  DELETE FROM vec_chunks WHERE rowid=old.id;
END;
-- library search over titles/abstracts (all known papers; filter is_in_library for the Library screen)
CREATE VIRTUAL TABLE papers_fts USING fts5(title, abstract, content='papers', content_rowid='id', tokenize='porter unicode61');
