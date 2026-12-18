"""M9a-1 (docs/phases/M9a.md §9.1): owners, the run spec's placeholders, billing that stops when the
machine stopped, and which backends need a cost confirmation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from paperpath.runners import base, runpod
from paperpath.services import remote_runs

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def test_owner_keys_and_events():
    lv = base.Owner.level("L1", "W1")
    ex = base.Owner.experiment("X1")
    assert lv.busy_key == "ws:W1" and ex.busy_key == "exp:X1"
    assert lv.fields == {"level_id": "L1"} and ex.fields == {"experiment_id": "X1"}
    assert base.Owner.of_run({"id": "r", "level_id": "L1", "workspace_id": "W1"}) == lv
    assert base.Owner.of_run({"id": "r", "level_id": None, "workspace_id": None, "experiment_id": "X1"}) == ex
    with pytest.raises(ValueError):
        base.Owner.of_run({"id": "r"})


def test_spec_resolves_python_only_where_asked():
    s = base.RunSpec("run-1", base.Owner.experiment("X"), "command", lambda d: None, ["{python}", "main.py", "{python}x"],
                     {"A": "{run}/a"}, "h", [], 60)  # fmt: skip
    cmd, env = s.resolve("/env/bin/python")
    assert cmd == ["/env/bin/python", "main.py", "{python}x"] and env == {"A": "{run}/a"}


def test_billing_never_runs_past_the_deadline_or_the_end():
    deadline = T0 + timedelta(hours=1)
    days_later = T0 + timedelta(days=3)
    # closed for days, pod died at its deadline: at most the deadline
    assert base.billed_until(days_later, deadline=deadline) == deadline
    # the wrapper said the command ran 20 minutes: the machine stopped within the grace after that
    end = base.billed_until(
        days_later, deadline=deadline, command_started=T0 + timedelta(minutes=5), ran_s=1200, grace_s=600
    )
    assert end == T0 + timedelta(minutes=35)
    # still running: to now
    now = T0 + timedelta(minutes=10)
    assert base.billed_until(now, deadline=deadline, command_started=T0, ran_s=None) == now


def test_run_cost_after_closing_past_the_deadline_is_capped():
    ref = {"deadline": (T0 + timedelta(hours=1)).isoformat()}
    capped = remote_runs.run_cost(2.0, _iso(T0), ref, now=T0 + timedelta(days=3))
    assert capped == runpod.cost_of(2.0, T0, T0 + timedelta(hours=1))
    assert capped < runpod.cost_of(2.0, T0, T0 + timedelta(days=3))
    # a sandbox ends with its command: billed at most the ref's grace past it, not a pod's 10 minutes
    ran = {"command_started": _iso(T0), "ran_s": 60, "grace_s": 60}
    assert remote_runs.run_cost(3.6, _iso(T0), ran, now=T0 + timedelta(hours=1)) == runpod.cost_of(
        3.6, T0, T0 + timedelta(seconds=120)
    )
    # a clock that says "before it started" never yields a negative cost
    assert remote_runs.run_cost(2.0, _iso(T0), {}, now=T0 - timedelta(minutes=1)) >= 0


def test_paid_backends_and_detached_ones():
    drv = remote_runs.Remote(SimpleNamespace(rt=None, home=None))  # type: ignore[arg-type]
    paid = [k for k, b in drv.backends.items() if b.paid]
    assert paid == ["runpod", "modal"] and set(paid) == set(remote_runs.PROVIDERS)  # each has a spend row
    assert {k for k, b in drv.backends.items() if b.detached} == {"ssh", "runpod", "modal"}
    with pytest.raises(remote_runs.RunnerError):
        drv.backend("nowhere")
