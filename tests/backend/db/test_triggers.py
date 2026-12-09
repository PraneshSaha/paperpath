from __future__ import annotations

import struct

NOW = "2026-11-24T00:00:00Z"


async def test_fts_vec_and_library_sync(db):
    async with db.write() as c:
        c.execute(
            "INSERT INTO papers(id,title,abstract,created_at,updated_at,title_norm,is_in_library) "
            "VALUES (1,'Fast R-CNN','roi pooling',?,?,'fast r-cnn',1)",
            (NOW, NOW),
        )
        c.execute(
            "INSERT INTO paper_files(id,paper_id,path,source,sha256,parse_status,created_at,chunk_lo,chunk_hi) "
            "VALUES (1,1,'/a.pdf','managed','x','parsed',?,1,1)",
            (NOW,),
        )
        c.execute(
            "INSERT INTO chunks(id,paper_file_id,page,text) VALUES (1,1,1,'region of interest pooling layer')"
        )
        c.execute(
            "INSERT INTO vec_chunks(rowid,embedding,paper_file_n) VALUES (1,?,1)",
            (struct.pack("384f", *[0.1] * 384),),
        )
    with db.read() as c:
        assert (
            c.execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'pooling'").fetchone()[0] == 1
        )
        assert c.execute("SELECT count(*) FROM library_fts WHERE library_fts MATCH 'roi'").fetchone()[0] == 1
    async with db.write() as c:
        c.execute("DELETE FROM paper_files WHERE id=1")
    with db.read() as c:
        assert c.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0
        assert (
            c.execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'pooling'").fetchone()[0] == 0
        )
        assert c.execute("SELECT count(*) FROM vec_chunks").fetchone()[0] == 0
    async with db.write() as c:
        c.execute("UPDATE papers SET is_in_library=0 WHERE id=1")
    with db.read() as c:
        assert c.execute("SELECT count(*) FROM library_fts WHERE library_fts MATCH 'roi'").fetchone()[0] == 0
    async with db.write() as c:
        c.execute("UPDATE papers SET is_in_library=1, title='Faster R-CNN' WHERE id=1")
    with db.read() as c:
        assert (
            c.execute("SELECT count(*) FROM library_fts WHERE library_fts MATCH 'faster'").fetchone()[0] == 1
        )


async def test_write_rolls_back_on_error(db):
    import pytest

    with pytest.raises(RuntimeError):
        async with db.write() as c:
            c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('k','1',?)", (NOW,))
            raise RuntimeError("boom")
    with db.read() as c:
        assert c.execute("SELECT count(*) FROM settings").fetchone()[0] == 0


async def test_readers_are_query_only(db):
    import sqlite3

    import pytest

    with db.read() as c, pytest.raises(sqlite3.OperationalError):
        c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('k','1',?)", (NOW,))
