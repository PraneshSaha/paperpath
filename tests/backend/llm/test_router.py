"""DbModelRouter: which provider a role runs on, as providers are added, edited, routed and deleted."""

from __future__ import annotations

import pytest

from paperpath.db import Database
from paperpath.llm import registry as reg
from paperpath.services import secrets


@pytest.fixture()
def db(tmp_path):
    d = Database.open(tmp_path / "r.db", strict=True)
    yield d
    d.close()


async def _add(db, **kw) -> reg.ProviderConfig:
    cfg = reg.ProviderConfig(**kw)
    if cfg.kind == "api":
        cfg.secret_ref = f"provider:{cfg.id}"
        secrets.set_secret(cfg.secret_ref, f"sk-fake-{cfg.name}")
    async with db.write() as c:
        return reg.upsert_provider(c, cfg)


async def test_routing_follows_the_role_then_falls_back_to_the_default(db, memory_keyring):
    r = reg.DbModelRouter(db)
    first = await _add(db, kind="ollama", name="local", model="qwen3:1.7b")
    other = await _add(db, kind="ollama", name="big", model="qwen3:32b")
    async with db.write() as c:
        reg.set_routing(c, {"quiz": other.id})
    assert r.resolve("quiz").id == other.id
    assert r.resolve("grader").id == first.id  # unrouted role: the default (the first one added)
    pid, model = r.for_role("quiz")
    assert pid == other.id and model.model_name == "qwen3:32b"
    async with db.write() as c:
        reg.delete_provider(c, other.id)
    assert r.resolve("quiz").id == first.id  # routed provider deleted: back to the default
    with pytest.raises(reg.ProviderError):
        r.model_for(other.id)


async def test_deleting_the_default_promotes_the_next_and_skips_subscriptions(db, memory_keyring):
    r = reg.DbModelRouter(db)
    cc = await _add(db, kind="claude_code", name="Claude Code", model="haiku")
    first = await _add(db, kind="ollama", name="local", model="qwen3:1.7b")
    second = await _add(db, kind="api", provider="anthropic", name="claude", model="claude-sonnet-5-5")
    assert r.resolve("default").id == first.id  # the subscription provider never became the default
    async with db.write() as c:
        reg.delete_provider(c, first.id)
    assert r.resolve("default").id == second.id
    assert cc.id not in {r.resolve(role).id for role in reg.ROLES}


async def test_a_subscription_row_flagged_default_is_never_used_as_the_default(db, memory_keyring):
    r = reg.DbModelRouter(db)
    cc = await _add(db, kind="claude_code", name="Claude Code", model="haiku")
    async with db.write() as c:  # a row saved before the subscription rule
        c.execute("UPDATE providers SET is_default = 1 WHERE id = ?", (cc.id,))
    with pytest.raises(reg.ProviderError):
        r.resolve("quiz")
    async with db.write() as c:  # routing a role to it explicitly is allowed
        reg.set_routing(c, {"quiz": cc.id})
    assert r.resolve("quiz").id == cc.id


async def test_no_providers_is_a_provider_error(db):
    r = reg.DbModelRouter(db)
    with pytest.raises(reg.ProviderError):
        r.for_role("default")
    assert not r.web_search("path_builder").available  # the web check degrades instead of raising


async def test_an_edited_provider_gives_a_new_model(db, memory_keyring):
    r = reg.DbModelRouter(db)
    cfg = await _add(db, kind="api", provider="anthropic", name="claude", model="claude-sonnet-5-5")
    _, m1 = r.for_role("default")
    assert r.for_role("default")[1] is m1  # built once, then reused
    async with db.write() as c:
        reg.upsert_provider(c, cfg.model_copy(update={"model": "claude-haiku-5-5"}))
    _, m2 = r.for_role("default")
    assert m2.model_name == "claude-haiku-5-5"  # the edit took effect without a restart
    # a new key changes no column, so the API calls invalidate(); after it the new key is used
    secrets.set_secret(cfg.secret_ref, "sk-fake-rotated")
    r.invalidate()
    _, m3 = r.for_role("default")
    assert m3 is not m2 and m3.client.api_key == "sk-fake-rotated"


async def test_a_path_step_role_falls_back_to_the_path_builder_then_the_default(db, memory_keyring):
    r = reg.DbModelRouter(db)
    default = await _add(db, kind="ollama", name="local", model="qwen3:1.7b")
    builder = await _add(db, kind="ollama", name="big", model="qwen3:32b")
    fast = await _add(db, kind="ollama", name="fast", model="qwen3:4b")
    assert {r.resolve(x).id for x in reg.PARENT_ROLE} == {default.id}  # nothing routed: the default
    async with db.write() as c:
        reg.set_routing(c, {"path_builder": builder.id})
    assert {r.resolve(x).id for x in reg.PARENT_ROLE} == {builder.id}  # unset steps follow the builder
    async with db.write() as c:
        reg.set_routing(c, {"path_concepts": fast.id})
    assert r.resolve("path_concepts").id == fast.id
    assert r.resolve("path_topic").id == r.resolve("path_pedagogy").id == builder.id
    async with db.write() as c:
        reg.delete_provider(c, fast.id)  # its routing row goes with it: back to the builder's provider
    assert r.resolve("path_concepts").id == builder.id
    async with db.write() as c:
        reg.set_routing(c, {"path_builder": None})
    assert r.resolve("path_concepts").id == default.id
