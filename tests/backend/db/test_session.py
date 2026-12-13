"""Database: one serialised writer across concurrent tasks, and sync writes that roll back cleanly."""

from __future__ import annotations

import asyncio

import pytest

NOW = "2026-11-24T00:00:00Z"


async def test_concurrent_writers_are_serialised(db):
    async with db.write() as c:
        c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('n','0',?)", (NOW,))
    trace: list[tuple[int, str]] = []

    async def bump(i: int) -> None:
        async with db.write() as c:
            trace.append((i, "in"))
            (n,) = c.execute("SELECT CAST(value_json AS INTEGER) FROM settings WHERE key='n'").fetchone()
            await asyncio.sleep(0)  # yield mid-transaction: another writer must not get in here
            c.execute("UPDATE settings SET value_json=? WHERE key='n'", (str(n + 1),))
            trace.append((i, "out"))

    await asyncio.gather(*(bump(i) for i in range(20)))
    with db.read() as c:
        (n,) = c.execute("SELECT value_json FROM settings WHERE key='n'").fetchone()
    assert n == "20"  # no lost update
    # every transaction ran start to finish before the next began
    assert [s for _, s in trace] == ["in", "out"] * 20
    assert all(trace[k][0] == trace[k + 1][0] for k in range(0, 40, 2))


async def test_a_failed_writer_does_not_block_or_poison_the_next(db):
    async def bad() -> None:
        async with db.write() as c:
            c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('bad','1',?)", (NOW,))
            await asyncio.sleep(0)
            raise ValueError("boom")

    async def good() -> None:
        async with db.write() as c:
            c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('good','1',?)", (NOW,))

    results = await asyncio.gather(bad(), good(), return_exceptions=True)
    assert isinstance(results[0], ValueError) and results[1] is None
    with db.read() as c:
        assert [r[0] for r in c.execute("SELECT key FROM settings")] == ["good"]


def test_write_sync_commits_and_rolls_back(db):
    with db.write_sync() as c:
        c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('a','1',?)", (NOW,))
    with pytest.raises(KeyError), db.write_sync() as c:
        c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('b','1',?)", (NOW,))
        c.execute("UPDATE settings SET value_json='2' WHERE key='a'")
        raise KeyError("x")
    # the failed block left no trace and no open transaction: the next write works
    with db.write_sync() as c:
        c.execute("INSERT INTO settings(key,value_json,updated_at) VALUES ('c','1',?)", (NOW,))
    with db.read() as c:
        assert [tuple(r) for r in c.execute("SELECT key, value_json FROM settings ORDER BY key")] == [
            ("a", "1"),
            ("c", "1"),
        ]
