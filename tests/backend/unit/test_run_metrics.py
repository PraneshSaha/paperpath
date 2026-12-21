"""M11-3 (docs/phases/M11.md §11.2, §11.8, unit): a run's outputs/metrics.json is read only when it is a safe,
small, flat object of finite numbers; anything else is kept as metrics_error and never blocks the run. A
finding's metrics are a snapshot. A question raised by a finding remembers it."""

from __future__ import annotations

import json
import sys

import pytest

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate
from paperpath.services import experiments as ex
from paperpath.services import findings as fs
from paperpath.services import research_items as ri


@pytest.fixture()
def c(tmp_path):
    c = open_connection(tmp_path / "t.db")
    migrate(c, tmp_path / "t.db")
    yield c
    c.close()


def write(d, text):
    d.mkdir(parents=True, exist_ok=True)
    (d / "metrics.json").write_text(text)
    return d


def test_reads_a_flat_object_of_numbers(tmp_path):
    d = write(tmp_path / "o", json.dumps({"map": 0.58, "seeds": 3, "neg": -1e-3}))
    assert fs.read_metrics(d) == {"map": 0.58, "seeds": 3, "neg": -1e-3}
    assert fs.read_metrics(tmp_path / "none") is None  # no file is not an error


@pytest.mark.parametrize(
    "text",
    [
        '{"x": NaN}',
        '{"x": Infinity}',
        '{"x": -Infinity}',
        '{"x": true}',
        '{"x": {"y": 1}}',
        '{"x": [1, 2]}',
        '{"x": "0.5"}',
        "[1, 2]",
        '{"x": 10000000000000000}',
        json.dumps({"k" * 65: 1}),
        json.dumps({f"m{i}": i for i in range(51)}),
        "not json",
        "[" * (sys.getrecursionlimit() + 10),
    ],
)
def test_refuses_anything_else(tmp_path, text):
    with pytest.raises(fs.FindingError):
        fs.read_metrics(write(tmp_path / "o", text))


def test_refuses_symlinks_and_big_files(tmp_path):
    real = write(tmp_path / "real", '{"x": 1}') / "metrics.json"
    d = tmp_path / "o"
    d.mkdir()
    (d / "metrics.json").symlink_to(real)
    with pytest.raises(fs.FindingError, match="plain file"):
        fs.read_metrics(d)
    big = write(tmp_path / "big", json.dumps({"x": 1}) + " " * (fs.MAX_METRICS_BYTES + 1))
    with pytest.raises(fs.FindingError, match="64 KB"):
        fs.read_metrics(big)


def _run(c, eid, rid="run-00000000000a"):
    with c:
        c.execute(
            "INSERT INTO impl_runs(id, kind, status, runner_id, experiment_id, created_at, result_json) "
            "VALUES (?,'command','succeeded','local',?,'x',?)",
            (rid, eid, json.dumps({"seconds": 4.2, "returncode": 0})),
        )
    return rid


def test_a_run_keeps_its_metrics_or_why_not(c, tmp_path):
    eid = ex.create(c, tmp_path, title="Grid")
    rid = _run(c, eid)
    fs.record_run_metrics(c, write(tmp_path / "ok", '{"map": 0.58}'), rid)
    got = ex.runs(c, eid)[0]
    assert got["metrics"] == {"map": 0.58} and got["metrics_error"] is None and got["seconds"] == 4.2

    rid2 = _run(c, eid, "run-00000000000b")
    fs.record_run_metrics(c, write(tmp_path / "bad", '{"map": NaN}'), rid2)  # never raises
    bad = next(r for r in ex.runs(c, eid) if r["id"] == rid2)
    assert bad["metrics"] is None and "valid JSON" in bad["metrics_error"]
    assert c.execute("SELECT status FROM impl_runs WHERE id = ?", (rid2,)).fetchone()[0] == "succeeded"


def test_a_findings_metrics_are_a_snapshot(c, tmp_path):
    a = ri.create(c, kind="question", text="Does the grid matter?")
    eid = ex.create(c, tmp_path, title="Grid", item_ids=[a])
    rid = _run(c, eid)
    fs.record_run_metrics(c, write(tmp_path / "o", '{"map": 0.58}'), rid)
    fs.create(
        c, item_ids=[a], verdict="mixed", body="Close.", experiment_id=eid, run_id=rid, metrics={"map": 0.58}
    )
    fs.record_run_metrics(c, write(tmp_path / "o2", '{"map": 0.11}'), rid)  # the run's numbers change later
    assert ri.items(c, item_ids=[a])[0]["findings"][0]["metrics"] == {"map": 0.58}


def test_a_question_raised_by_a_finding(c):
    a = ri.create(c, kind="question", text="Does the grid matter?", paper_ids=[])
    fid = fs.create(c, item_ids=[a], verdict="mixed", body="Only for small objects.")[0]
    b = ri.create(c, kind="question", text="Why only small objects?", parent_finding_id=fid)
    it = ri.items(c, item_ids=[b])[0]
    assert it["raised_by"] == {
        "finding_id": fid,
        "verdict": "mixed",
        "item": {"id": a, "text": "Does the grid matter?"},
    }
    assert it["source"]["label"] == "From a finding"
    with pytest.raises(ri.ItemError):
        ri.create(c, kind="question", text="x", parent_finding_id="fd-000000000000")
    fs.delete(c, fid)
    assert ri.items(c, item_ids=[b])[0]["raised_by"] is None  # the question stays; the link goes
