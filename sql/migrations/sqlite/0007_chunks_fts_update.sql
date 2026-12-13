-- chunks had AFTER INSERT and AFTER DELETE triggers but none for UPDATE, so changing a chunk's text left
-- the external-content index on the old words (and FTS5's integrity check failing).
CREATE TRIGGER trg_chunks_au AFTER UPDATE OF text ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES ('delete',old.id,old.text);
  INSERT INTO chunks_fts(rowid,text) VALUES (new.id,new.text);
END;
