"""SqliteConversationStore against pydantic-ai's ConversationStore contract, using real agent runs."""

from __future__ import annotations

import pytest
from pydantic_ai import Agent
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from paperpath.db.conversations import SqliteConversationStore


def _echo(messages, info):
    return ModelResponse(parts=[TextPart(f"reply #{len(messages)}")])


@pytest.fixture()
def agent():
    return Agent(FunctionModel(_echo))


@pytest.fixture()
def store(db):
    return SqliteConversationStore(db)


def _prompts(messages):
    return [
        p.content
        for m in messages
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, UserPromptPart)
    ]


def _replies(messages):
    return [
        p.content
        for m in messages
        if isinstance(m, ModelResponse)
        for p in m.parts
        if isinstance(p, TextPart)
    ]


async def _turn(agent, store, cid, prompt, scope=None):
    conv = await store.load(cid, scope=scope) or Conversation(conversation_id=cid)
    result = await agent.run(prompt, conversation=conv)
    await store.save(result, scope=scope) if scope else await store.save(result)
    return result


async def test_save_load_roundtrip_and_followup(agent, store):
    await _turn(agent, store, "c1", "hello")
    r2 = await _turn(agent, store, "c1", "again")
    assert r2.output == "reply #3"  # history was loaded: request, response, request
    conv = await store.load("c1")
    assert conv is not None and len(conv.messages) == 4
    with store.db.read() as c:
        assert c.execute("SELECT count(*) FROM conversation_entries").fetchone()[0] == 4


async def test_load_with_limit_uses_tail(agent, store):
    for p in ("a", "b", "c"):
        await _turn(agent, store, "c1", p)
    conv = await store.load("c1", limit=2)
    assert conv is not None and len(conv.messages) == 2
    # the newest two, oldest first: the last question and its answer
    assert _prompts(conv.messages) == ["c"] and _replies(conv.messages) == ["reply #5"]
    assert isinstance(conv.messages[0], ModelRequest) and isinstance(conv.messages[1], ModelResponse)
    full = await store.load("c1")
    assert full is not None and _prompts(full.messages) == [
        "a",
        "b",
        "c",
    ]  # limit doesn't drop anything stored


async def test_fork_shares_entries_and_survives_parent_delete(agent, store):
    await _turn(agent, store, "root", "q1")
    await _turn(agent, store, "root", "q2")
    fork = await store.fork("root", at=2, new_conversation_id="f1")
    assert len(fork.messages) == 2
    res = await agent.run("q-fork", conversation=fork)
    await store.save(res)
    with store.db.read() as c:
        lineages = {r[0] for r in c.execute("SELECT lineage_id FROM conversations")}
        n_before = c.execute("SELECT count(*) FROM conversation_entries").fetchone()[0]
    assert lineages == {"root"}  # fork inherits the lineage
    assert n_before == 6  # 4 root + 2 fork-only, shared prefix stored once

    rec = await store.read_record("root")
    await store.delete_record("root", expected_revision=rec.revision)
    conv = await store.load("f1")
    assert conv is not None and len(conv.messages) == 4  # shared prefix kept alive by the fork
    with store.db.read() as c:
        assert c.execute("SELECT count(*) FROM conversation_entries").fetchone()[0] == 4

    rec = await store.read_record("f1")
    await store.delete_record("f1", expected_revision=rec.revision)
    with store.db.read() as c:
        assert c.execute("SELECT count(*) FROM conversation_entries").fetchone()[0] == 0


async def test_branch_keeps_old_history_reachable(agent, store):
    await _turn(agent, store, "c1", "q1")
    await _turn(agent, store, "c1", "q2")
    rec = await store.read_record("c1")
    conv = await store.branch("c1", at=2, expected_revision=rec.revision)
    res = await agent.run("q2-edited", conversation=conv)
    await store.save(res)
    rec = await store.read_record("c1")
    assert len(rec.branches) == 1
    old = await store.read_history(rec.branches[0])
    assert len(old) == 4 and _prompts([e.message for e in old]) == ["q1", "q2"]
    live = await store.load("c1")
    assert live is not None and _prompts(live.messages) == ["q1", "q2-edited"]
    assert _replies(live.messages) == ["reply #1", "reply #3"]


async def test_conflicts(agent, store):
    await _turn(agent, store, "c1", "q1")
    rec = await store.read_record("c1")
    with pytest.raises(ConversationConflict):
        await store.delete_record("c1", expected_revision="stale")
    with pytest.raises(ConversationConflict):
        await store.write_record(rec, expected_revision=None)  # already exists


async def test_two_saves_from_the_same_revision_conflict(agent, store):
    await _turn(agent, store, "c1", "q1")
    # two tabs load the same conversation and both answer a follow-up
    tab_a = await store.load("c1")
    tab_b = await store.load("c1")
    base = await store.read_record("c1")
    res_a = await agent.run("from tab A", conversation=tab_a)
    res_b = await agent.run("from tab B", conversation=tab_b)
    await store.save(res_a)
    with pytest.raises(ConversationConflict):
        await store.save(res_b)  # its base revision is stale now
    # the store itself re-checks inside the write transaction (a race past the pre-check still conflicts)
    with pytest.raises(ConversationConflict):
        await store.write_record(base, expected_revision=base.revision)
    live = await store.load("c1")
    assert live is not None and _prompts(live.messages) == [
        "q1",
        "from tab A",
    ]  # A's turn was not overwritten


async def test_update_title_metadata_not_undone_by_save(agent, store):
    await _turn(agent, store, "c1", "q1")
    await store.update("c1", title="RoI pooling", metadata={"paper_id": 7})
    await _turn(agent, store, "c1", "q2")
    rec = await store.read_record("c1")
    assert rec.title == "RoI pooling" and rec.metadata == {"paper_id": 7}


async def test_scope_isolation_and_listing(agent, store):
    await _turn(agent, store, "a", "x", scope="thread")
    await _turn(agent, store, "b", "y", scope="socratic")
    assert [r.conversation_id for r in await store.list_conversations(scope="thread")] == ["a"]
    assert await store.load("a", scope="socratic") is None
