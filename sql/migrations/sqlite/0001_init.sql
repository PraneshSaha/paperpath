-- 0001_init (SQLite companion) — FTS5, sqlite-vec and the triggers that keep them in sync.
-- Runs right after sql/migrations/0001_init.sql in the same transaction.
-- vectors partitioned by file so per-paper KNN is exact and only scans that paper's chunks
CREATE VIRTUAL TABLE vec_chunks USING vec0(embedding float[384], paper_file_n integer partition key, chunk_size=128);
CREATE VIRTUAL TABLE vec_library_papers USING vec0(embedding float[768]);   -- SPECTER2
-- FTS over chunks; per-paper search uses rowid BETWEEN paper_files.chunk_lo AND chunk_hi (pushed into FTS5)
CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER trg_chunks_ai AFTER INSERT ON chunks BEGIN INSERT INTO chunks_fts(rowid,text) VALUES (new.id,new.text); END;
CREATE TRIGGER trg_chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES ('delete',old.id,old.text);
  DELETE FROM vec_chunks WHERE rowid=old.id;
END;
-- Library search: indexes ONLY library papers (2.5 ms vs 79 ms when all 60k known papers were indexed)
CREATE VIRTUAL TABLE library_fts USING fts5(title, abstract, content='papers', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER trg_papers_lib_ai AFTER INSERT ON papers WHEN new.is_in_library = 1 BEGIN
  INSERT INTO library_fts(rowid,title,abstract) VALUES (new.id,new.title,new.abstract); END;
CREATE TRIGGER trg_papers_lib_au AFTER UPDATE OF is_in_library, title, abstract ON papers BEGIN
  INSERT INTO library_fts(library_fts,rowid,title,abstract) SELECT 'delete',old.id,old.title,old.abstract WHERE old.is_in_library = 1;
  INSERT INTO library_fts(rowid,title,abstract) SELECT new.id,new.title,new.abstract WHERE new.is_in_library = 1; END;
CREATE TRIGGER trg_papers_lib_ad AFTER DELETE ON papers WHEN old.is_in_library = 1 BEGIN
  INSERT INTO library_fts(library_fts,rowid,title,abstract) VALUES ('delete',old.id,old.title,old.abstract);
  DELETE FROM vec_library_papers WHERE rowid = old.id; END;
-- Library-wide semantic search: ONE vector per library paper (0.8 ms for 2,500), then per-paper chunk KNN.
-- Never KNN over all chunks (117 ms at 100k chunks, linear growth). One vec table per embedding model+dim.
-- concept embeddings (canonicalisation + concept search), same model as chunks by default
CREATE VIRTUAL TABLE vec_concepts USING vec0(embedding float[384]);
CREATE TRIGGER trg_concepts_ad AFTER DELETE ON concepts BEGIN DELETE FROM vec_concepts WHERE rowid = old.id; END;
