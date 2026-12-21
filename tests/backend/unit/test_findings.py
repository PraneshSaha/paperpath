"""M11-1 (docs/phases/M11.md §11.8, unit): where a question stands is derived with a fixed precedence;
findings are all-or-none, need a verdict, go with their question, and survive a removed experiment; metrics
are a flat object of finite numbers; an unedited draft doesn't count as learned until it's yours."""

from __future__ import annotations

import math
import sqlite3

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


def q(c, text="Does the grid size matter?"):
    return ri.create(c, kind="question", text=text)


def stage(c, iid):
    return ri.items(c, item_ids=[iid])[0]["stage"]


def learned(c):
    return c.execute(
        "SELECT COUNT(*) FROM activity_events WHERE kind = 'research' AND meta_json LIKE '%\"learned\"%'"
    ).fetchone()[0]


@pytest.mark.parametrize(
    ("status", "answered", "testing", "exploring", "want"),
    [
        ("dropped", True, True, True, "dropped"),
        ("open", True, True, True, "answered"),
        ("answered", False, True, False, "answered"),
        ("open", False, True, True, "testing"),
        ("open", False, False, True, "exploring"),
        ("open", False, False, False, "open"),
    ],
)
def test_stage_precedence(status, answered, testing, exploring, want):
    assert ri.stage_of(status, answered=answered, testing=testing, exploring=exploring) == want


def test_the_loop_moves_a_question_through_its_stages(c, tmp_path):
    a = q(c)
    assert stage(c, a) == "open"
    eid = ex.create(c, tmp_path, title="Grid", item_ids=[a])
    assert stage(c, a) == "testing"
    f1 = fs.create(c, item_ids=[a], verdict="mixed", body="Helps on small objects only.", experiment_id=eid)
    assert stage(c, a) == "testing"  # a finding that doesn't answer it
    f2 = fs.create(c, item_ids=[a], verdict="supported", body="7 beats 3 at every size.", answers=True)[0]
    assert stage(c, a) == "answered"
    fs.delete(c, f2)
    assert stage(c, a) == "testing"  # deleting the answering finding reverts, by derivation
    ex.update(c, eid, {"status": "done"})
    assert stage(c, a) == "open"  # the experiment ended without an answer
    assert [f["id"] for f in ri.items(c, item_ids=[a])[0]["findings"]] == f1


def test_findings_are_all_or_none_and_need_a_verdict_and_words(c):
    a = q(c)
    with pytest.raises(fs.FindingError):
        fs.create(c, item_ids=[a, "ri-nope"], verdict="supported", body="x")
    assert c.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0  # nothing written for a
    for bad in ({"verdict": "probably", "body": "x"}, {"verdict": "supported", "body": "  "}):
        with pytest.raises(fs.FindingError):
            fs.create(c, item_ids=[a], **bad)
    with pytest.raises(sqlite3.IntegrityError):  # the schema's own check
        c.execute(
            "INSERT INTO findings(id, item_id, verdict, body_md, created_at, updated_at) "
            "VALUES ('fd-000000000001', ?, 'maybe', 'x', 'x', 'x')",
            (a,),
        )


def test_several_findings_can_cite_one_run_and_its_journal_entry_stays(c, tmp_path):
    a, b, d = q(c, "A?"), q(c, "B?"), q(c, "C?")
    eid = ex.create(c, tmp_path, title="Three", item_ids=[a, b, d])
    c.execute("INSERT INTO impl_runs(id, kind, status, runner_id, experiment_id, created_at) VALUES ('run-0123456789ab','command','succeeded','local',?,'x')", (eid,))  # fmt: skip
    ex.add_run_entry(c, eid, "run-0123456789ab")
    fs.create(
        c,
        item_ids=[a, b, d],
        verdict="refuted",
        body="No effect.",
        experiment_id=eid,
        run_id="run-0123456789ab",
    )
    assert c.execute("SELECT COUNT(*) FROM findings WHERE run_id = 'run-0123456789ab'").fetchone()[0] == 3
    kinds = [e["kind"] for e in ex.entries(c, tmp_path, experiment_id=eid)]
    assert kinds.count("finding") == 3 and kinds.count("run") == 1
    other = ex.create(c, tmp_path, title="Other")
    with pytest.raises(fs.FindingError, match="another experiment"):
        fs.create(c, item_ids=[a], verdict="mixed", body="x", experiment_id=other, run_id="run-0123456789ab")


def test_a_removed_experiment_keeps_its_findings_and_stops_testing(c, tmp_path):
    a = q(c)
    eid = ex.create(c, tmp_path, title="Gone soon", item_ids=[a])
    fs.create(c, item_ids=[a], verdict="inconclusive", body="Too noisy.", experiment_id=eid)
    ex.remove(c, tmp_path, eid)
    it = ri.items(c, item_ids=[a])[0]
    assert it["stage"] == "open" and it["experiments"] == []
    assert it["findings"][0]["experiment"]["removed"] is True
    found = [e for e in ex.entries(c, tmp_path) if e["kind"] == "finding"]
    assert len(found) == 1  # the timeline still shows it


def test_deleting_a_question_deletes_its_findings(c):
    a = q(c)
    fs.create(c, item_ids=[a], verdict="supported", body="Yes.")
    ri.delete(c, a)
    assert c.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0


def test_testing_more_questions_is_idempotent_and_a_question_can_have_several_tests(c, tmp_path):
    a, b = q(c, "A?"), q(c, "B?")
    e1 = ex.create(c, tmp_path, title="One", item_ids=[a])
    ex.link_items(c, e1, [b, a])
    ex.link_items(c, e1, [b])
    assert [i["id"] for i in ri.items(c, experiment_id=e1)] == [a, b]  # in the order put under test
    e2 = ex.create(c, tmp_path, title="Two", item_ids=[a])
    assert [e["id"] for e in ri.items(c, item_ids=[a])[0]["experiments"]] == [e1, e2]
    pre = ex.prefill(c, [b, a])
    assert [i["id"] for i in pre["items"]] == [b, a] and {e["id"] for e in pre["existing"]} == {e1, e2}
    with pytest.raises(ex.ExperimentError):
        ex.link_items(c, e1, ["ri-nope"])
    ex.unlink_item(c, e1, a)
    assert [i["id"] for i in ri.items(c, experiment_id=e1)] == [b]


def test_metrics_are_a_flat_object_of_finite_numbers():
    assert fs.clean_metrics({"acc": 0.9, "n": 3}) == {"acc": 0.9, "n": 3}
    for bad in (
        [1, 2],
        {"x": True},
        {"x": "0.9"},
        {"x": {"y": 1}},
        {"x": math.nan},
        {"x": math.inf},
        {"x": 10**16},
        {"k" * 65: 1},
        {"": 1},
        {f"m{i}": i for i in range(51)},
    ):
        with pytest.raises(fs.FindingError):
            fs.clean_metrics(bad)


def test_a_drafted_finding_counts_as_learned_only_once_its_yours(c):
    a = q(c)
    before = learned(c)
    fid = fs.create(c, item_ids=[a], verdict="supported", body="Drafted words.", drafted=True)[0]
    assert learned(c) == before
    fs.update(c, fid, verdict="mixed")  # changing the verdict isn't writing it
    assert learned(c) == before
    fs.update(c, fid, body="My own words now.")
    assert learned(c) == before + 1
    assert ri.items(c, item_ids=[a])[0]["findings"][0]["drafted"] is False


def test_the_migration_keeps_answered_and_derives_exploring(tmp_path):
    import shutil

    from paperpath.db.migrate import sql_root

    old = tmp_path / "old"
    (old / "migrations" / "sqlite").mkdir(parents=True)
    for f in (sql_root() / "migrations").glob("*.sql"):
        if f.name < "0020":
            shutil.copy(f, old / "migrations" / f.name)
    for f in (sql_root() / "migrations" / "sqlite").glob("*.sql"):
        if f.name < "0020":
            shutil.copy(f, old / "migrations" / "sqlite" / f.name)
    conn = open_connection(tmp_path / "m.db")
    migrate(conn, None, old)
    for iid, status in (("ri-a", "answered"), ("ri-e", "exploring"), ("ri-o", "open")):
        conn.execute(
            "INSERT INTO research_items(id, kind, text, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (iid, "question", iid, status, "x", "x"),
        )
    conn.commit()
    migrate(conn)
    got = {i["id"]: (i["status"], i["stage"]) for i in ri.items(conn)}
    # exploring with no path and no experiment is open again; answered by hand stays answered (no finding)
    assert got == {"ri-a": ("answered", "answered"), "ri-e": ("open", "open"), "ri-o": ("open", "open")}
    conn.close()
