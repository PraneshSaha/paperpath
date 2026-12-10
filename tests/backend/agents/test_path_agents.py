"""The M3 path-builder agents run through the factory on the dev model and give valid outputs."""

from __future__ import annotations

import pytest

from paperpath.agents.factory.factory import AgentFactory, DbRunRecorder, StaticRouter
from paperpath.agents.factory.fixtures import load_fixture
from paperpath.agents.outputs import ConceptBatch, ConceptMerge, PathPlan, TopicSpecOut
from paperpath.llm.registry import _dev_fake_model


@pytest.fixture()
def factory(db):
    f = AgentFactory(StaticRouter(_dev_fake_model("test"), provider_id="dev"), recorder=DbRunRecorder(db))
    f.load_all()
    return f


@pytest.mark.parametrize(
    ("agent", "fixture", "out"),
    [
        ("path_intent", "default", TopicSpecOut),
        ("path_intent", "papers", TopicSpecOut),
        ("path_concepts", "default", ConceptBatch),
        ("path_concept_merge", "default", ConceptMerge),
        ("path_pedagogy", "default", PathPlan),
    ],
)
async def test_path_agent_runs_on_dev_model(factory, agent, fixture, out):
    deps = load_fixture(factory.specs_dir, agent, fixture, "PathBuildDeps", factory.types)
    run = await factory.run(agent, deps)
    assert isinstance(run.output, out)


async def test_dev_outputs_follow_the_input(factory):
    deps = load_fixture(factory.specs_dir, "path_intent", "papers", "PathBuildDeps", factory.types)
    spec = (await factory.run("path_intent", deps)).output
    assert spec.landmark_titles == ["Fast R-CNN", "Mask R-CNN"]
    deps = load_fixture(factory.specs_dir, "path_concepts", "default", "PathBuildDeps", factory.types)
    batch = (await factory.run("path_concepts", deps)).output
    assert [p.paper for p in batch.papers] == [1, 2] and batch.papers[1].uses == [
        batch.papers[0].introduces[0]
    ]
    deps = load_fixture(factory.specs_dir, "path_pedagogy", "default", "PathBuildDeps", factory.types)
    plan = (await factory.run("path_pedagogy", deps)).output
    assert [n.paper for n in plan.nodes] == [1, 2] and plan.bridges[0].from_paper == 1
