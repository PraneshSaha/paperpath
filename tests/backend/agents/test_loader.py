from __future__ import annotations

import pytest
from tests.backend.agents.conftest import good

from paperpath.agents.factory.loader import AgentDefinitionError, load_all


def test_real_specs_load():
    defs = load_all()
    assert {"probe_ping", "probe_tools", "probe_structured", "probe_stream"} <= set(defs)


def test_good_extra_agent_loads(specs):
    specs.write("t_agent", good())
    assert "t_agent" in load_all(specs.path)


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        (good().replace("learner.name", "learner.nmae"), "nmae"),  # typo caught at load, with location
        (good().replace("learner.name", "paper_title"), "top-level name"),
        (good().replace("learner.name", "input.question"), "untrusted"),
        (good().replace("{{learner.name}}", "{{upper learner.name}}"), "helper"),
        (good().replace("{{learner.name}}", "{{#with learner}}x{{/with}}"), "#with"),
        (good().replace("{{learner.name}}", "{{{learner.name}}}"), "triple-stash"),
        (good().replace("{{learner.name}}", "{{> frag}}"), "partials"),
        (good().replace("{{learner.name}}", "{{#if learner}}open"), "unclosed"),
        (good(output="Nope"), "unknown output"),
        (good(fragments="[nope]"), "unknown fragments"),
        (good().replace("name: t_agent", "name: other"), "must equal the file name"),
        (good().replace("instructions:", "model: openai:gpt-5\ninstructions:"), "role routing"),
        (good().replace("    version: 1\n", "    version: 1\n    surprise: 1\n"), "surprise"),
        (good().replace("    version: 1\n", "    version: 1\n    limits: {words: 3}\n"), "words"),
        (good() + "capabilities: [Bogus]\n", "unknown capability"),
        (good() + "capabilities: [WebFetch]\n", "not allowed"),
        (good() + "capabilities: [LocalWorkspace]\n", "not allowed"),
        (good() + "capabilities: [UntrustedContent]\n", "requires the 'untrusted_content' fragment"),
    ],
)
def test_bad_definitions_fail_fast(specs, body, needle):
    specs.write("t_agent", body)
    with pytest.raises(AgentDefinitionError) as e:
        load_all(specs.path)
    assert needle in str(e.value)
    assert "t_agent" in str(e.value)


def test_dict_output_rejected(specs, monkeypatch):
    from pydantic import BaseModel

    from paperpath.agents.factory.registry import TypeRegistry

    class Bad(BaseModel):
        scores: dict[str, float]

    types = TypeRegistry()
    types.outputs["Bad"] = Bad
    specs.write("t_agent", good(output="Bad"))
    with pytest.raises(AgentDefinitionError, match="dict fields"):
        load_all(specs.path, types)


def test_unused_fragment_rejected(specs):
    frag = specs.path / "_fragments.yaml"
    frag.write_text(frag.read_text() + "\nlonely: |\n  never used\n")
    with pytest.raises(AgentDefinitionError, match="unused fragments"):
        load_all(specs.path)


def test_fragments_appended_in_order(specs):
    """Declared fragments follow the agent's own instructions, in the order the spec lists them (not the
    order of _fragments.yaml), and reach the spec handed to pydantic-ai."""
    from paperpath.agents.factory.loader import load_fragments

    frags = load_fragments(specs.path)
    names = list(frags)[:3][::-1]  # three real fragments, reversed against the file's order
    specs.write("t_agent", good(fragments="[" + ", ".join(names) + "]"))
    d = load_all(specs.path)["t_agent"]
    assert d.instructions[-3:] == [frags[n] for n in names]
    assert len(d.instructions) == 4 and "<task>" in d.instructions[0]
    assert d.spec_for_build()["instructions"] == d.instructions


def test_a_capped_agent_leaves_room_for_a_reasoning_model_to_think():
    """Seen live: Explain on deepseek-v4-pro failed with "model token limit (1600) exceeded before any
    response": its thinking used up the cap. A cap guards against runaway output; the word budget sets
    length. So any cap leaves room for thinking as well as the answer."""
    for name, d in load_all().items():
        cap = (d.spec.model_settings or {}).get("max_tokens")
        assert cap is None or cap >= 4096, (
            f"{name}: max_tokens {cap} leaves a reasoning model no room to think"
        )
