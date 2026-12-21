"""What every runner shares (docs/phases/M9a.md §9.1): who a run belongs to, what it runs, and when billing
stopped. The driver (services/remote_runs.Remote) runs any detached backend through the same steps;
the local runner keeps its pipe (it isn't detached: closing PaperPath stops it).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

LIVE = ("queued", "provisioning", "running")


# the runner kinds an experiment can run on (one list: settings, start and the UI read it, §9.10.7 item 9)
EXPERIMENT_KINDS = ("local", "ssh", "modal", "runpod")


@dataclass(frozen=True)
class Owner:
    """Who a run belongs to: an exercise level (its workspace) or, from M9a-2, an experiment."""

    kind: str  # "level" | "experiment"
    id: str
    workspace_id: str | None = None

    @staticmethod
    def level(level_id: str, workspace_id: str) -> Owner:
        return Owner("level", level_id, workspace_id)

    @staticmethod
    def experiment(experiment_id: str) -> Owner:
        return Owner("experiment", experiment_id)

    @staticmethod
    def of_run(run: dict[str, Any]) -> Owner:
        if run.get("level_id"):
            return Owner.level(run["level_id"], run["workspace_id"])
        if run.get("experiment_id"):
            return Owner.experiment(run["experiment_id"])
        raise ValueError(f"run {run.get('id')} has no owner")

    @property
    def busy_key(self) -> str:
        """One run at a time per workspace / experiment (the task key; `ws:` is what the tests know)."""
        return f"ws:{self.workspace_id}" if self.kind == "level" else f"exp:{self.id}"

    @property
    def fields(self) -> dict[str, str]:
        """What change events carry so the right page refreshes."""
        return {"level_id": self.id} if self.kind == "level" else {"experiment_id": self.id}


@dataclass
class RunSpec:
    """What to run, independent of where. `cmd` and `env` may use {python} and {run} placeholders: each
    backend supplies its python, and {run} is the run directory wherever it lives."""

    run_id: str
    owner: Owner
    kind: str  # tests | train | command
    materialise: Callable[[Path], None]  # writes the run directory's files
    cmd: list[str]
    env: dict[str, str]
    env_hash: str
    requirements: list[str]
    timeout_s: float
    dataset: dict[str, Any] | None = None
    entry: str | None = None  # a file that must exist in the run dir before starting (train.py)
    extra: dict[str, Any] = field(default_factory=dict)

    def resolve(self, python: str) -> tuple[list[str], dict[str, str]]:
        return [python if a == "{python}" else a for a in self.cmd], dict(self.env)


def billed_until(
    now: datetime,
    *,
    deadline: datetime | None = None,
    command_started: datetime | None = None,
    ran_s: float | None = None,
    grace_s: float = 0.0,
    released: datetime | None = None,
) -> datetime:
    """When a paid machine stopped billing, as best we know: never after now or its deadline, and, once
    the wrapper reported how long the command ran, no later than that plus the grace the machine waits
    before stopping itself. A run collected days after its pod died isn't charged for the days. Once PaperPath
    released the machine itself (`released`), that time is the end, however long the collecting took."""
    end = now
    if deadline is not None:
        end = min(end, deadline)
    if released is not None:  # PaperPath released it (after collecting): that's when billing stopped
        return min(end, released)
    if command_started is not None and ran_s is not None and ran_s > 0:
        end = min(end, command_started + timedelta(seconds=ran_s + grace_s))
    return end


def install_id(home: Path) -> str:
    """This PaperPath's id (made once, kept in the data folder): every Modal sandbox and RunPod pod it starts
    carries it, so the orphan sweep only ever touches its own (docs/phases/M9a.md §9.3, Fable 22)."""
    import re
    import secrets

    p = home / "install_id"
    if p.is_file():
        v = p.read_text().strip()
        if re.fullmatch(r"[0-9a-f]{12}", v):
            return v
    v = secrets.token_hex(6)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(v + "\n")
    return v
