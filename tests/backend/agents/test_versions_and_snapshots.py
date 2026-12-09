from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic_ai.models.test import TestModel

from paperpath.agents.factory import hashes
from paperpath.agents.factory.factory import AgentFactory, StaticRouter
from paperpath.agents.factory.fixtures import fixture_names, load_fixture
from paperpath.agents.factory.loader import load_all

SNAP_DIR = Path(__file__).with_name("snapshots")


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
    import re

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


@pytest.mark.parametrize(("agent_id", "fixture"), list(_cases()))
def test_rendered_prompt_snapshot(agent_id, fixture):
    """Prompt changes show up as reviewable diffs. UPDATE_SNAPSHOTS=1 rewrites them."""
    f = AgentFactory(StaticRouter(TestModel()))
    f.load_all()
    deps = load_fixture(f.specs_dir, agent_id, fixture, f.definition(agent_id).meta.deps, f.types)
    p = f.render_preview(agent_id, deps)
    text = f"## instructions\n{p.instructions}\n\n## user message\n{p.user_message}\n"
    snap = SNAP_DIR / f"{agent_id}__{fixture}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not snap.exists():
        snap.write_text(text)
    assert snap.read_text() == text, f"prompt for {agent_id} changed; review and run with UPDATE_SNAPSHOTS=1"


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
