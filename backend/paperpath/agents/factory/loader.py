"""Load + validate every agent definition in agents/specs/ (fail fast, with file names)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from pydantic_ai.agent.spec import AgentSpec, get_capability_registry

from paperpath.agents.factory.definition import AgentDefinition, PaperPathMeta
from paperpath.agents.factory.registry import RegistryError, TypeRegistry
from paperpath.agents.factory.render import TemplateLintError, compile_typed, lint

SPECS_DIR = Path(__file__).resolve().parent.parent / "specs"
FRAGMENTS_FILE = "_fragments.yaml"
# Built-ins that would give an agent file, shell, web or arbitrary-tool access. Agents only get the
# PaperPath tool catalogue (PLAN §3.3); paper text can carry prompt injection.
DENIED_CAPABILITIES = frozenset(
    {
        "LocalWorkspace",
        "WindowsWorkspace",
        "WebFetch",
        "WebSearch",
        "XSearch",
        "MCP",
        "NativeTool",
        "ImageGeneration",
    }
)


class AgentDefinitionError(ValueError):
    pass


def load_fragments(specs_dir: Path) -> dict[str, str]:
    f = specs_dir / FRAGMENTS_FILE
    if not f.exists():
        return {}
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise AgentDefinitionError(f"{f}: must map fragment_name → text")
    return {str(k): str(v).strip() for k, v in data.items()}


def spec_files(specs_dir: Path) -> list[Path]:
    return sorted(
        p for p in specs_dir.rglob("*.yaml") if not p.name.startswith("_") and "fixtures" not in p.parts
    )


def load_definition(path: Path, fragments: dict[str, str], types: TypeRegistry) -> AgentDefinition:
    where = path.name
    try:
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise AgentDefinitionError(f"{where}: invalid YAML: {e}") from e
    meta_raw = (raw.get("metadata") or {}).get("paperpath")
    if meta_raw is None:
        raise AgentDefinitionError(f"{where}: missing metadata.paperpath block")
    try:
        meta = PaperPathMeta.model_validate(meta_raw)
    except ValidationError as e:
        raise AgentDefinitionError(f"{where}: metadata.paperpath: {e}") from e
    raw_ins = raw.get("instructions")
    raw_list = raw_ins if isinstance(raw_ins, list) else ([raw_ins] if raw_ins else [])
    pre = []
    for i, text in enumerate(raw_list):
        pre += lint(str(text), f"{where} instructions[{i}]", is_instructions=True)
    pre += lint(meta.user_template, f"{where} user_template", is_instructions=False)
    if pre:
        raise AgentDefinitionError("template lint failed:\n  " + "\n  ".join(map(str, pre)))
    try:
        spec = AgentSpec.model_validate(raw)
    except Exception as e:  # ValidationError, or a Handlebars parse error from TemplateStr
        raise AgentDefinitionError(f"{where}: {e}") from e
    if spec.name != path.stem:
        raise AgentDefinitionError(f"{where}: name {spec.name!r} must equal the file name {path.stem!r}")
    if spec.model is not None:
        raise AgentDefinitionError(
            f"{where}: do not set `model`; the provider comes from role routing ({meta.role!r})"
        )
    missing = [f for f in meta.fragments if f not in fragments]
    if missing:
        raise AgentDefinitionError(f"{where}: unknown fragments {missing}")
    known_caps = set(get_capability_registry(types.capabilities))
    for c in raw.get("capabilities") or []:
        name = c if isinstance(c, str) else next(iter(c)) if isinstance(c, dict) and c else None
        if not isinstance(name, str):
            raise AgentDefinitionError(f"{where}: capability entries must be a name or {{Name: {{args}}}}")
        if name in DENIED_CAPABILITIES:
            raise AgentDefinitionError(
                f"{where}: capability {name!r} gives file/shell/web access and is not allowed (PLAN §3.3)"
            )
        if name not in known_caps:
            raise AgentDefinitionError(f"{where}: unknown capability {name!r}")
        if name == "UntrustedContent" and "untrusted_content" not in meta.fragments:
            raise AgentDefinitionError(f"{where}: UntrustedContent requires the 'untrusted_content' fragment")
    d = AgentDefinition(
        id=path.stem,
        source=path,
        spec=spec,
        raw=raw,
        meta=meta,
        fragments_text=[fragments[f] for f in meta.fragments],
    )
    # lint + typed compile of every template
    try:
        deps_type = types.deps_type(meta.deps)
        types.output_type(meta.output)
    except RegistryError as e:
        raise AgentDefinitionError(f"{where}: {e}") from e
    issues = []
    for i, text in enumerate(d.instructions):
        issues += lint(text, f"{where} instructions[{i}]", is_instructions=True)
    issues += lint(meta.user_template, f"{where} user_template", is_instructions=False)
    if issues:
        raise AgentDefinitionError("template lint failed:\n  " + "\n  ".join(map(str, issues)))
    try:
        for i, text in enumerate(d.instructions):
            compile_typed(text, deps_type, f"{where} instructions[{i}]")
        if meta.user_template:
            compile_typed(meta.user_template, deps_type, f"{where} user_template")
    except TemplateLintError as e:
        raise AgentDefinitionError(str(e)) from e
    return d


def load_all(specs_dir: Path = SPECS_DIR, types: TypeRegistry | None = None) -> dict[str, AgentDefinition]:
    types = types or TypeRegistry()
    fragments = load_fragments(specs_dir)
    defs: dict[str, AgentDefinition] = {}
    errors: list[str] = []
    used_fragments: set[str] = set()
    for p in spec_files(specs_dir):
        try:
            d = load_definition(p, fragments, types)
        except AgentDefinitionError as e:
            errors.append(str(e))
            continue
        if d.id in defs:
            errors.append(f"duplicate agent id {d.id!r}")
        defs[d.id] = d
        used_fragments.update(d.meta.fragments)
    unused = sorted(set(fragments) - used_fragments)
    if unused and not errors:
        errors.append(f"_fragments.yaml has unused fragments: {unused}")
    if errors:
        raise AgentDefinitionError("agent definitions invalid:\n- " + "\n- ".join(errors))
    return defs
