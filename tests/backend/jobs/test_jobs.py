"""W8 gates: resume after a crash, cancel, event ordering, SSE stream."""

from __future__ import annotations

import asyncio
import json

import pytest

from paperpath.db.session import Database
from paperpath.jobs import queue
from paperpath.jobs.events import EventBus
from paperpath.jobs.registry import HANDLERS, job
from paperpath.jobs.worker import Worker

CALLS: list[str] = []


class Crash(BaseException):
    """The process dying mid-job: not an Exception, so the worker can't record a failure."""


@job("test_two_steps")
async def two_steps(ctx):
    async def first():
        CALLS.append("first")
        return {"n": 1}

    async def second():
        CALLS.append("second")
        if ctx.payload.get("crash") and CALLS.count("second") == 1:
            raise Crash
        return {"n": 2}

    a = await ctx.step("first", first)
    await ctx.progress(0.5, "halfway")
    b = await ctx.step("second", second)
    return {"sum": a["n"] + b["n"]}


@job("test_side_effect_then_crash")
async def side_effect_then_crash(ctx):
    async def download():  # a side effect that returns nothing, like writing a file
        CALLS.append("download")

    async def finish():
        CALLS.append("finish")
        if CALLS.count("finish") == 1:
            raise Crash
        return "ok"

    await ctx.step("download", download)
    return await ctx.step("finish", finish)


@job("test_slow")
async def slow(ctx):
    for i in range(100):
        await ctx.progress(i / 100)
        await asyncio.sleep(0.02)
    return {}


@pytest.fixture
async def env(tmp_path):
    db = Database.open(tmp_path / "pp.db")
    bus = EventBus()
    yield db, bus
    db.close()


async def _wait(db, jid, statuses, timeout=5.0):
    for _ in range(int(timeout / 0.02)):
        with db.read() as c:
            j = queue.get(c, jid)
        if j["status"] in statuses:
            return j
        await asyncio.sleep(0.02)
    raise AssertionError(f"job {jid} stuck in {j['status']}")


async def test_runs_and_events_are_ordered(env):
    db, bus = env
    CALLS.clear()
    async with bus.subscribe() as q:
        async with db.write() as c:
            jid = queue.enqueue(c, "test_two_steps", {})
        w = Worker(db, bus, poll_s=0.05)
        await w.start()
        j = await _wait(db, jid, ("succeeded", "failed"))
        await w.stop()
        evs = []
        while not q.empty():
            evs.append(q.get_nowait())
    assert j["status"] == "succeeded" and j["result"] == {"sum": 3} and j["progress"] == 1.0
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    kinds = [(e["type"], e.get("status")) for e in evs]
    assert kinds[0] == ("job.status", "running") and kinds[-1] == ("job.status", "succeeded")
    assert ("job.progress", None) in kinds


async def test_resume_after_crash_skips_finished_steps(env):
    db, bus = env
    CALLS.clear()
    async with db.write() as c:
        jid = queue.enqueue(c, "test_two_steps", {"crash": True})
    w = Worker(db, bus)
    with db.read() as c:
        j = queue.next_queued(c)
    with pytest.raises(Crash):
        await w.run_one(j)  # "process dies": job left running, step 1 checkpointed
    with db.read() as c:
        assert queue.get(c, jid)["status"] == "running"
    w2 = Worker(db, bus, poll_s=0.05)  # next boot
    await w2.start()
    j = await _wait(db, jid, ("succeeded", "failed"))
    await w2.stop()
    assert j["status"] == "succeeded" and j["result"] == {"sum": 3}
    assert CALLS == ["first", "second", "second"]  # step "first" was not re-run
    with db.read() as c:
        assert any("resumed from checkpoint" in e["message"] for e in queue.events(c, jid))


async def test_cancel_running_and_queued(env):
    db, bus = env
    async with db.write() as c:
        running = queue.enqueue(c, "test_slow", {})
        waiting = queue.enqueue(c, "test_slow", {})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    await _wait(db, running, ("running",))
    assert await w.cancel(waiting)
    assert await w.cancel(running)
    assert (await _wait(db, running, ("cancelled", "failed", "succeeded")))["status"] == "cancelled"
    assert (await _wait(db, waiting, ("cancelled",)))["status"] == "cancelled"
    assert not await w.cancel(running)  # already finished
    await w.stop()


async def test_shutdown_leaves_job_running_for_resume(env):
    db, bus = env
    async with db.write() as c:
        jid = queue.enqueue(c, "test_slow", {})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    await _wait(db, jid, ("running",))
    await w.stop()
    with db.read() as c:
        assert queue.get(c, jid)["status"] in ("running", "cancelled")


async def test_unknown_kind_fails_cleanly(env):
    db, bus = env
    async with db.write() as c:
        jid = queue.enqueue(c, "nope", {})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    j = await _wait(db, jid, ("failed",))
    await w.stop()
    assert "no handler" in j["error"]


async def test_bus_overflow_marks_gap():
    bus = EventBus()
    import paperpath.jobs.events as ev

    old, ev.QUEUE_MAX = ev.QUEUE_MAX, 3
    try:
        async with bus.subscribe() as q:
            for i in range(5):
                bus.publish("x", i=i)
            got = [q.get_nowait() for _ in range(q.qsize())]
    finally:
        ev.QUEUE_MAX = old
    assert any(g["type"] == "overflow" for g in got) and got[-1]["i"] == 4


async def test_sse_endpoint_streams_bus_events_in_order():
    from paperpath.api.jobs import events

    bus = EventBus()

    class Req:
        n = 0

        async def is_disconnected(self):
            Req.n += 1
            return Req.n > 4

    class RT:
        pass

    rt = RT()
    rt.bus = bus
    resp = await events(Req(), rt)
    gen = resp.body_iterator
    hello = await gen.__anext__()
    assert hello["event"] == "hello"
    bus.publish("job.progress", job_id="j", progress=0.1)
    bus.publish("job.progress", job_id="j", progress=0.2)
    a, b = await gen.__anext__(), await gen.__anext__()
    assert [json.loads(x["data"])["progress"] for x in (a, b)] == [0.1, 0.2]
    assert int(a["id"]) < int(b["id"])
    await gen.aclose()


def test_jobs_api(app_client):
    assert app_client.post("/api/jobs", json={"kind": "test_slow"}).status_code == 422  # not API-startable
    r = app_client.post("/api/jobs", json={"kind": "path_build_spike", "payload": {"topic": "../etc"}})
    assert r.status_code == 202
    jid = r.json()["id"]
    import time

    for _ in range(100):
        j = app_client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("failed", "succeeded"):
            break
        time.sleep(0.05)
    assert j["status"] == "failed" and "unknown spike topic" in j["error"]
    assert any(x["id"] == jid for x in app_client.get("/api/jobs").json())
    assert app_client.get("/api/agent-runs").json() == []
    assert app_client.post(f"/api/jobs/{jid}/cancel").status_code == 409
    assert "test_two_steps" in HANDLERS


async def test_a_step_that_returned_nothing_is_not_repeated_on_resume(env):
    db, bus = env
    CALLS.clear()
    async with db.write() as c:
        jid = queue.enqueue(c, "test_side_effect_then_crash", {})
    w = Worker(db, bus)
    with db.read() as c:
        j = queue.next_queued(c)
    with pytest.raises(Crash):
        await w.run_one(j)
    w2 = Worker(db, bus, poll_s=0.05)
    await w2.start()
    j = await _wait(db, jid, ("succeeded", "failed"))
    await w2.stop()
    assert j["status"] == "succeeded" and j["result"] == "ok"
    assert CALLS.count("download") == 1  # the side effect ran once, though it returned None
