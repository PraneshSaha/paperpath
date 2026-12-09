"""Sample deps per agent (specs/fixtures/<agent_id>.yaml) for `agents render` and snapshot tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from paperpath.agents.deps import BaseDeps, FixturePaper
from paperpath.agents.factory.registry import TypeRegistry


def fixtures_dir(specs_dir: Path) -> Path:
    return specs_dir / "fixtures"


def fixture_names(specs_dir: Path, agent_id: str) -> list[str]:
    f = fixtures_dir(specs_dir) / f"{agent_id}.yaml"
    return sorted((yaml.safe_load(f.read_text()) or {}).keys()) if f.exists() else []


def load_fixture_paper(specs_dir: Path, name: str) -> FixturePaper:
    papers = yaml.safe_load((fixtures_dir(specs_dir) / "_papers.yaml").read_text()) or {}
    return FixturePaper.model_validate(papers[name])


def load_fixture(
    specs_dir: Path, agent_id: str, name: str, deps_type_name: str, types: TypeRegistry
) -> BaseDeps:
    f = fixtures_dir(specs_dir) / f"{agent_id}.yaml"
    if not f.exists():
        raise FileNotFoundError(f"no fixtures for {agent_id}: create {f}")
    data: dict[str, Any] = (yaml.safe_load(f.read_text()) or {}).get(name)  # type: ignore[assignment]
    if data is None:
        raise KeyError(f"fixture {name!r} not in {f.name}; have {fixture_names(specs_dir, agent_id)}")
    data = dict(data)
    paper_name = data.pop("fixture", None)
    deps = types.deps_type(deps_type_name).model_validate(data)
    if paper_name is not None:
        deps.fixture = load_fixture_paper(specs_dir, paper_name)  # type: ignore[attr-defined]
    return deps
