from __future__ import annotations

import re

import pytest
from pydantic_ai.models.test import TestModel

from paperpath.agents.factory import hashes
from paperpath.agents.factory.factory import AgentFactory, StaticRouter
from paperpath.agents.factory.fixtures import fixture_names, load_fixture
from paperpath.agents.factory.loader import load_all


def test_recorded_hashes_are_current():
    defs = load_all()
    from paperpath.agents.factory.loader import SPECS_DIR

    assert hashes.check(SPECS_DIR, defs) == []


def test_prompt_change_without_version_bump_is_caught(specs):
    hashes.update(specs.path, load_all(specs.path))
    p = specs.path / "probes" / "probe_ping.yaml"
    p.write_text(p.read_text().replace("<task>", "<task>\n    Be brief.", 1))
    problems = hashes.check(specs.path, load_all(specs.path))
    assert any("bump the version" in x for x in problems)
    with pytest.raises(ValueError):
        hashes.update(specs.path, load_all(specs.path))
    p.write_text(
        re.sub(r"    version: (\d+)", lambda m: f"    version: {int(m.group(1)) + 1}", p.read_text(), count=1)
    )
    hashes.update(specs.path, load_all(specs.path))
    assert hashes.check(specs.path, load_all(specs.path)) == []


def _cases():
    from paperpath.agents.factory.loader import SPECS_DIR

    for agent_id in sorted(load_all()):
        for fx in fixture_names(SPECS_DIR, agent_id):
            yield agent_id, fx


_TAG_PAIR = re.compile(r"<([a-z_]+)(?: [^>]*)?>(.*?)</\1>", re.S)


@pytest.mark.parametrize(("agent_id", "fixture"), list(_cases()))
def test_rendered_prompt_is_complete(agent_id, fixture):
    """Every fixture renders into a whole prompt: the agent's instructions, then each declared fragment in
    order, with no template syntax left and no data tag left empty. (A changed prompt needs a version bump:
    that is `test_recorded_hashes_are_current`, so no whole-prompt snapshot is kept.)"""
    from paperpath.agents.factory.loader import SPECS_DIR, load_fragments

    f = AgentFactory(StaticRouter(TestModel()))
    f.load_all()
    d = f.definition(agent_id)
    deps = load_fixture(f.specs_dir, agent_id, fixture, d.meta.deps, f.types)
    p = f.render_preview(agent_id, deps)
    assert p.version == d.meta.version
    for text in (p.instructions, p.user_message):
        assert "{{" not in text and "}}" not in text, text
    # the declared fragments close the instructions, verbatim (they hold no templates), in declared order
    frags = load_fragments(SPECS_DIR)
    tail = "\n\n".join(frags[n] for n in d.meta.fragments)
    assert p.instructions.endswith(tail)
    own = p.instructions[: len(p.instructions) - len(tail)].strip()
    assert own, f"{agent_id}: the agent's own instructions rendered empty"
    if d.meta.user_template:
        assert p.user_message, f"{agent_id}/{fixture}: user message rendered empty"
        empty = [tag for tag, body in _TAG_PAIR.findall(p.user_message) if not body.strip()]
        assert empty == [], f"{agent_id}/{fixture}: data tags left empty: {empty}"


def test_every_agent_has_a_fixture():
    from paperpath.agents.factory.loader import SPECS_DIR

    missing = [a for a in load_all() if not fixture_names(SPECS_DIR, a)]
    assert missing == []


def test_rendering_is_not_html_escaped():
    from paperpath.agents.deps import Input, ProbeDeps

    f = AgentFactory(StaticRouter(TestModel()))
    f.load_all()
    p = f.render_preview("probe_ping", ProbeDeps(input=Input(question='a < b & "c"')))
    assert '<question>a < b & "c"</question>' in p.user_message
