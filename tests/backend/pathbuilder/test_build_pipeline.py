"""The full M3 build (steps 1–8, 10) on the synthetic world, with the dev agents through the factory."""

from __future__ import annotations

import json

import pytest
from tests.backend.pathbuilder.test_openalex_source import FakeArxiv, FakeOAHttp
from tests.backend.pathbuilder.test_pipeline import TODAY

from paperpath.agents.factory.factory import AgentFactory, DbRunRecorder, StaticRouter
from paperpath.db import Database
from paperpath.ingest.embed import FakeEmbedder
from paperpath.ingest.openalex import OpenAlex
from paperpath.llm.registry import _dev_fake_model
from paperpath.pathbuilder.pipeline import STEPS, BuildOptions, PathBuild, StepError
from paperpath.pathbuilder.source import OpenAlexScholar
from paperpath.services.paths import build_steps, create_path


class Bus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def publish(self, type_: str, **data) -> None:
        self.events.append((type_, data))


@pytest.fixture()
def db(tmp_path):
    d = Database.open(tmp_path / "t.db", strict=True)
    yield d
    d.close()


@pytest.fixture()
def factory(db):
    f = AgentFactory(StaticRouter(_dev_fake_model("test"), provider_id="dev"), recorder=DbRunRecorder(db))
    f.load_all()
    return f


class Agents:
    """Runs agents through the factory, counting calls; `fail_on` makes one agent raise once."""

    def __init__(self, factory, fail_on: str | None = None) -> None:
        self.factory, self.fail_on, self.calls = factory, fail_on, []

    async def __call__(self, agent_id, deps):
        self.calls.append(agent_id)
        if agent_id == self.fail_on:
            self.fail_on = None
            raise RuntimeError("model went away")
        return (await self.factory.run(agent_id, deps)).output


async def _make(db, opts: BuildOptions) -> str:
    async with db.write() as c:
        return create_path(c, opts)


def _build(db, bus, agents, pid):
    scholar = OpenAlexScholar(OpenAlex(FakeOAHttp()), FakeEmbedder())  # type: ignore[arg-type]
    return PathBuild(
        db=db,
        bus=bus,
        run_agent=agents,
        scholar=scholar,
        embedder=FakeEmbedder(),
        path_id=pid,
        arxiv=FakeArxiv(),
        today=TODAY,
    )


async def test_topic_build_makes_a_draft_with_concepts_and_notes(db, factory):
    pid = await _make(db, BuildOptions(topic="R-CNN and how object detection got fast", depth="overview"))
    bus, agents = Bus(), Agents(factory)
    res = await _build(db, bus, agents, pid).run()
    assert (
        agents.calls[0] == "path_intent"
        and "path_concepts" in agents.calls
        and agents.calls[-1] == "path_pedagogy"
    )
    with db.read() as c:
        steps = build_steps(c, pid)
        status, title, stages, src = c.execute(
            "SELECT status, title, stages_json, source FROM paths WHERE id = ?", (pid,)
        ).fetchone()
        nodes = c.execute(
            "SELECT p.title, n.stage_title, n.rationale, n.implementability, n.is_on_spine, n.focus_json "
            "FROM path_nodes n JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? ORDER BY n.order_idx",
            (pid,),
        ).fetchall()
        n_pc = c.execute("SELECT count(*) FROM paper_concepts").fetchone()[0]
        n_ce = c.execute("SELECT count(*) FROM concept_edges").fetchone()[0]
        why_not = c.execute(
            "SELECT reason FROM candidate_pool WHERE path_id = ? AND is_selected = 0 AND reason IS NOT NULL",
            (pid,),
        ).fetchall()
    assert [s["step"] for s in steps] == [s for s, _ in STEPS] and all(s["status"] == "ok" for s in steps)
    assert status == "draft" and src == "openalex" and title.startswith("R-CNN")
    assert len(json.loads(stages)) == len(res.ordered.stages)
    titles = [n[0] for n in nodes]
    assert "Fast R-CNN" in titles and "Mask R-CNN" in titles
    assert titles.index("Fast R-CNN") < titles.index("Mask R-CNN")
    assert all(n[2] and n[2].startswith("Dev note") for n in nodes)  # every node has a why note
    assert all(n[3] in ("full", "partial", "theory") for n in nodes)
    assert all(n[1] and not n[1].startswith("Stage") for n in nodes)  # named by the pedagogy pass
    assert n_pc >= len(nodes) and n_ce > 0 and why_not
    kinds = {t for t, _ in bus.events}
    assert {"path.step", "path.status"} <= kinds
    assert ("path.status", {"path_id": pid, "status": "draft"}) in bus.events


async def test_a_failed_step_is_reported_and_a_retry_reuses_saved_model_results(db, factory):
    pid = await _make(db, BuildOptions(topic="R-CNN", depth="overview"))
    agents = Agents(factory, fail_on="path_pedagogy")
    with pytest.raises(RuntimeError):
        await _build(db, Bus(), agents, pid).run()
    with db.read() as c:
        steps = {s["step"]: s for s in build_steps(c, pid)}
        status, error = c.execute("SELECT status, error FROM paths WHERE id = ?", (pid,)).fetchone()
    assert status == "failed" and "model went away" in error
    assert steps["pedagogy"]["status"] == "error" and steps["concepts"]["status"] == "ok"
    retry = Agents(factory)
    await _build(db, Bus(), retry, pid).run()
    assert retry.calls == ["path_pedagogy"]  # intent and concepts came from the saved results
    with db.read() as c:
        assert c.execute("SELECT status FROM paths WHERE id = ?", (pid,)).fetchone()[0] == "draft"
        steps = build_steps(c, pid)
    assert all(s["status"] == "ok" for s in steps)
    assert next(s for s in steps if s["step"] == "intent")["detail"].startswith("(saved)")


async def test_papers_input_makes_the_chosen_papers_anchors(db, factory):
    from paperpath.ingest import resolver
    from paperpath.ingest.records import PaperRecord

    async with db.write() as c:
        ids = [
            resolver.upsert(c, PaperRecord(title=t, year=y))
            for t, y in (("Fast R-CNN", 2015), ("Mask R-CNN", 2017))
        ]
    pid = await _make(db, BuildOptions(kind="papers", paper_ids=ids, depth="overview"))
    await _build(db, Bus(), Agents(factory), pid).run()
    with db.read() as c:
        anchors = {
            r[0]
            for r in c.execute(
                "SELECT p.title FROM path_nodes n JOIN papers p ON p.id = n.paper_id WHERE n.path_id = ? AND n.is_anchor = 1",
                (pid,),
            )
        }
        node_papers = {r[0] for r in c.execute("SELECT paper_id FROM path_nodes WHERE path_id = ?", (pid,))}
    assert anchors == {"Fast R-CNN", "Mask R-CNN"}
    assert set(ids) <= node_papers  # matched to the same library rows, not duplicated


async def test_papers_input_with_nothing_readable_fails_with_a_sentence(db, factory):
    pid = await _make(db, BuildOptions(kind="papers", paper_ids=[999], depth="overview"))
    with pytest.raises(StepError, match="None of the chosen papers"):
        await _build(db, Bus(), Agents(factory), pid).run()
