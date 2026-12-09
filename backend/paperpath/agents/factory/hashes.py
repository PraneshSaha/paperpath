"""Prompt-hash / version rule: a changed prompt must come with a `version` bump.

specs/.prompt_hashes.json records {agent_id: {"version": n, "hash": h}}. `agents validate` fails when a
hash changed but the version did not; `agents validate --update-hashes` records the new state (run it
after bumping the version).
"""

from __future__ import annotations

import json
from pathlib import Path

from paperpath.agents.factory.definition import AgentDefinition

HASH_FILE = ".prompt_hashes.json"


def read(specs_dir: Path) -> dict[str, dict[str, object]]:
    f = specs_dir / HASH_FILE
    return json.loads(f.read_text()) if f.exists() else {}


def check(specs_dir: Path, defs: dict[str, AgentDefinition]) -> list[str]:
    recorded = read(specs_dir)
    problems = []
    for agent_id, d in sorted(defs.items()):
        rec = recorded.get(agent_id)
        h = d.prompt_hash()
        if rec is None:
            problems.append(
                f"{agent_id}: not in {HASH_FILE} (run `paperpath agents validate --update-hashes`)"
            )
        elif rec["hash"] != h and rec["version"] == d.meta.version:
            problems.append(
                f"{agent_id}: prompt changed but version is still {d.meta.version}; bump the version"
            )
        elif rec["hash"] != h or rec["version"] != d.meta.version:
            problems.append(
                f"{agent_id}: version bumped to {d.meta.version}; run `--update-hashes` to record it"
            )
    for stale in sorted(set(recorded) - set(defs)):
        problems.append(f"{stale}: recorded in {HASH_FILE} but no longer defined (run --update-hashes)")
    return problems


def update(specs_dir: Path, defs: dict[str, AgentDefinition]) -> None:
    recorded = read(specs_dir)
    for agent_id, d in defs.items():
        rec = recorded.get(agent_id)
        if rec is not None and rec["hash"] != d.prompt_hash() and rec["version"] == d.meta.version:
            raise ValueError(f"{agent_id}: prompt changed without a version bump; bump `version` first")
    data = {k: {"version": d.meta.version, "hash": d.prompt_hash()} for k, d in sorted(defs.items())}
    (specs_dir / HASH_FILE).write_text(json.dumps(data, indent=2) + "\n")
