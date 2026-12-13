"""W8 gates: resume after a crash, cancel, event ordering, SSE stream."""

from __future__ import annotations

import asyncio
import json

import pytest

from paperpath.db.session import Database
from paperpath.jobs import queue
from paperpath.jobs.events import EventBus
from paperpath.jobs.registry import job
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


@job("test_boom")
async def boom(ctx):
    await ctx.progress(0.3, "about to fail")
    raise ValueError("bad input: " + "x" * 5000)


@job("test_record")
async def record(ctx):
    CALLS.append(ctx.payload["name"])
    return {"name": ctx.payload["name"]}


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


async def test_shutdown_leaves_job_running_and_the_next_boot_finishes_it(env):
    db, bus = env
    async with db.write() as c:
        jid = queue.enqueue(c, "test_slow", {})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    await _wait(db, jid, ("running",))
    await asyncio.wait_for(w.stop(), 10)  # a worker that swallowed the shutdown would never stop
    with db.read() as c:
        j = queue.get(c, jid)
    assert j["status"] == "running" and j.get("ended_at") is None  # not cancelled, not failed: resumable
    w2 = Worker(db, bus, poll_s=0.05)  # next boot
    await w2.start()
    j = await _wait(db, jid, ("succeeded", "failed", "cancelled"), timeout=15)
    await w2.stop()
    assert j["status"] == "succeeded" and j["progress"] == 1.0


async def test_a_handler_exception_fails_the_job_with_a_capped_error(env):
    db, bus = env
    async with bus.subscribe() as q:
        async with db.write() as c:
            jid = queue.enqueue(c, "test_boom", {})
        w = Worker(db, bus, poll_s=0.05)
        await w.start()
        j = await _wait(db, jid, ("failed", "succeeded"))
        await w.stop()
        evs = [q.get_nowait() for _ in range(q.qsize())]
    assert j["status"] == "failed" and j["ended_at"] and j.get("result") is None
    assert len(j["error"]) == 2000 and j["error"].startswith("ValueError: bad input: xxx")
    assert j["progress"] == 0.3  # progress stays where it got to
    final = [e for e in evs if e["type"] == "job.status" and e["job_id"] == jid][-1]
    assert final["status"] == "failed" and final["error"] == j["error"]
    # the worker survives a failing job and runs the next one
    CALLS.clear()
    async with db.write() as c:
        nxt = queue.enqueue(c, "test_record", {"name": "after"})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    assert (await _wait(db, nxt, ("succeeded", "failed")))["status"] == "succeeded"
    await w.stop()


async def test_jobs_run_first_in_first_out_and_a_cancelled_queued_job_never_runs(env):
    db, bus = env
    CALLS.clear()
    ids = {}
    for n in ("a", "b", "c", "d"):  # separate requests, a few ms apart
        async with db.write() as c:
            ids[n] = queue.enqueue(c, "test_record", {"name": n})
        await asyncio.sleep(0.003)
    with db.read() as c:
        assert queue.next_queued(c)["id"] == ids["a"]
    w = Worker(db, bus, poll_s=0.05)
    assert await w.cancel(ids["b"])  # cancelled while still queued, before the worker starts
    with db.read() as c:
        assert queue.next_queued(c)["id"] == ids["a"]  # still the oldest
    await w.start()
    for n in ("a", "c", "d"):
        await _wait(db, ids[n], ("succeeded",))
    await w.stop()
    assert CALLS == ["a", "c", "d"]
    with db.read() as c:
        assert queue.get(c, ids["b"])["status"] == "cancelled" and queue.next_queued(c) is None
    assert not await w.cancel(ids["b"])  # nothing left to cancel


async def test_unknown_kind_fails_cleanly(env):
    db, bus = env
    async with db.write() as c:
        jid = queue.enqueue(c, "nope", {})
    w = Worker(db, bus, poll_s=0.05)
    await w.start()
    j = await _wait(db, jid, ("failed",))
    await w.stop()
    assert "no handler" in j["error"]


async def test_bus_overflow_drops_the_oldest_and_marks_the_gap(monkeypatch):
    import paperpath.jobs.events as ev

    monkeypatch.setattr(ev, "QUEUE_MAX", 4)
    bus = ev.EventBus()
    async with bus.subscribe() as slow, bus.subscribe() as fast:
        for i in range(10):
            bus.publish("x", i=i)
            while not fast.empty():  # a client that keeps up never sees a gap
                assert fast.get_nowait()["i"] == i
            assert slow.qsize() <= 4  # bounded however far behind the client is
        got = [slow.get_nowait() for _ in range(slow.qsize())]
    kept = [g["i"] for g in got if g["type"] == "x"]
    assert kept == list(range(10 - len(kept), 10)) and kept[-1] == 9  # the newest survive, in order
    # the client learns it lost events: the stream it reads starts with a gap marker, and every marker is
    # followed by a real event
    assert got[0]["type"] == "overflow"
    marks = [k for k, g in enumerate(got) if g["type"] == "overflow"]
    assert all(got[k + 1]["type"] == "x" for k in marks)
    assert [g["seq"] for g in got] == sorted(g["seq"] for g in got)
    assert bus.subscriber_count == 0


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


def _settle(app_client, jid):
    import time

    for _ in range(200):
        j = app_client.get(f"/api/jobs/{jid}").json()
        if j["status"] in queue.TERMINAL:
            return j
        time.sleep(0.05)
    raise AssertionError(f"job {jid} stuck in {j['status']}")


def test_jobs_api_only_starts_api_kinds(app_client):
    for kind in ("test_slow", "paper_parse", "no_such_kind"):  # registered, internal, unknown
        assert app_client.post("/api/jobs", json={"kind": kind}).status_code == 422
    assert app_client.post("/api/jobs", json={"payload": {}}).status_code == 422
    assert app_client.get("/api/jobs").json() == []  # nothing was queued


def test_jobs_api_start_list_get_and_cancel(app_client):
    r = app_client.post("/api/jobs", json={"kind": "path_build_spike", "payload": {"topic": "../etc"}})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    jid = r.json()["id"]
    j = _settle(app_client, jid)
    # a bad topic fails the job (the handler got the payload), it doesn't break the API or the worker
    assert j["status"] == "failed" and j["error"] and j["payload"] == {"topic": "../etc"}
    assert j["kind"] == "path_build_spike" and isinstance(j["events"], list)
    listed = app_client.get("/api/jobs").json()
    assert [x["id"] for x in listed] == [jid] and listed[0]["status"] == "failed"
    assert app_client.get("/api/jobs/job-000000000000").status_code == 404
    # cancelling a finished or unknown job is a conflict and changes nothing
    assert app_client.post(f"/api/jobs/{jid}/cancel").status_code == 409
    assert app_client.post("/api/jobs/job-000000000000/cancel").status_code == 409
    assert app_client.get(f"/api/jobs/{jid}").json()["status"] == "failed"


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
