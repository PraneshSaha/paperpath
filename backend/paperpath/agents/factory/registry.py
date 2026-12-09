"""Name → Python type registries for deps, outputs and capabilities."""

from __future__ import annotations

import types
import typing
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from paperpath.agents import deps as deps_mod
from paperpath.agents import outputs as outputs_mod
from paperpath.agents.capabilities import CUSTOM_CAPABILITIES


class RegistryError(ValueError):
    pass


def _models_in(module: types.ModuleType) -> dict[str, type[BaseModel]]:
    return {
        name: obj
        for name, obj in vars(module).items()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj.__module__ == module.__name__
    }


def find_dict_fields(model: type[BaseModel], _seen: set[type] | None = None, _prefix: str = "") -> list[str]:
    """Paths of fields whose type contains a dict (strict JSON-schema outputs reject them)."""
    seen = _seen if _seen is not None else set()
    if model in seen:
        return []
    seen.add(model)
    bad: list[str] = []
    for name, f in model.model_fields.items():
        bad += _scan(f.annotation, f"{_prefix}{name}", seen)
    return bad


def _scan(tp: Any, path: str, seen: set[type]) -> list[str]:
    origin = typing.get_origin(tp)
    if tp is dict or origin is dict or (isinstance(origin, type) and issubclass(origin, typing.Mapping)):
        return [path]
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return find_dict_fields(tp, seen, f"{path}.")
    out: list[str] = []
    for arg in typing.get_args(tp):
        out += _scan(arg, path, seen)
    return out


class TypeRegistry:
    def __init__(
        self,
        deps: dict[str, type[BaseModel]] | None = None,
        outputs: dict[str, type[BaseModel]] | None = None,
        capabilities: Iterable[type] = CUSTOM_CAPABILITIES,
    ) -> None:
        self.deps = (
            deps
            if deps is not None
            else {k: v for k, v in _models_in(deps_mod).items() if issubclass(v, deps_mod.BaseDeps)}
        )
        self.outputs = outputs if outputs is not None else _models_in(outputs_mod)
        self.capabilities = tuple(capabilities)

    def deps_type(self, name: str) -> type[deps_mod.BaseDeps]:
        try:
            t = self.deps[name]
        except KeyError:
            raise RegistryError(f"unknown deps type {name!r}; known: {sorted(self.deps)}") from None
        return t  # type: ignore[return-value]

    def output_type(self, name: str) -> type[Any]:
        if name == "text":
            return str
        try:
            t = self.outputs[name]
        except KeyError:
            raise RegistryError(
                f"unknown output type {name!r}; known: text, {sorted(self.outputs)}"
            ) from None
        bad = find_dict_fields(t)
        if bad:
            raise RegistryError(
                f"output {name} has dict fields {bad}; use list[KeyValue] (strict schema rule)"
            )
        return t

    def capability_names(self) -> set[str]:
        return {c.__name__ for c in self.capabilities}
