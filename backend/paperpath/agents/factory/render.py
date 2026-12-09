"""Handlebars rendering + the template linter (PLAN §3.5 "Templating nomenclature").

Same engine as pydantic-ai's TemplateStr (pydantic-handlebars), HTML-escaping off (prompts aren't HTML),
type-checked against the deps model at build time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pydantic_handlebars as hbs

from paperpath.agents.deps import NAMESPACES, UNTRUSTED_PATHS

_EXPR = re.compile(r"\{\{(\{?)(.*?)\}?\}\}", re.S)
_SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
BLOCKS = {"if", "unless", "each"}
SPECIAL = {"this", "else", "@index", "@last", "@first"}


class TemplateLintError(ValueError):
    pass


@dataclass(frozen=True)
class LintIssue:
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


def lint(source: str, where: str, *, is_instructions: bool) -> list[LintIssue]:
    issues: list[LintIssue] = []
    stack: list[str] = []

    def check_path(path: str) -> None:
        if path in SPECIAL or path.startswith(("@", "this.")):
            return
        segs = path.split(".")
        for s in segs:
            if not _SNAKE.match(s):
                issues.append(LintIssue(where, f"'{path}': names must be snake_case"))
                return
        if "each" not in stack and segs[0] not in NAMESPACES:
            issues.append(
                LintIssue(where, f"'{path}': top-level name must be one of {', '.join(NAMESPACES)}")
            )
        if is_instructions and any(path == u.rstrip(".") or path.startswith(u) for u in UNTRUSTED_PATHS):
            issues.append(
                LintIssue(where, f"'{path}' holds untrusted text: only allowed in user_template data tags")
            )

    for m in _EXPR.finditer(source):
        triple, body = m.group(1), m.group(2).strip()
        if triple:
            issues.append(
                LintIssue(where, "triple-stash {{{…}}} is not allowed (rendering is unescaped already)")
            )
            continue
        if body.startswith("!"):
            continue  # comment
        if body.startswith(">"):
            issues.append(LintIssue(where, "partials are not allowed; use _fragments.yaml"))
            continue
        if body.startswith("#"):
            parts = body[1:].split()
            name = parts[0] if parts else ""
            if name not in BLOCKS:
                issues.append(
                    LintIssue(where, f"block helper '#{name}' not allowed (only #if, #unless, #each)")
                )
                continue
            if len(parts) != 2:
                issues.append(LintIssue(where, f"'#{name}' takes exactly one argument"))
                continue
            check_path(parts[1])
            stack.append(name)
            continue
        if body.startswith("/"):
            name = body[1:].strip()
            if not stack or stack[-1] != name:
                issues.append(LintIssue(where, f"unbalanced '{{{{/{name}}}}}'"))
            else:
                stack.pop()
            continue
        tokens = body.split()
        if len(tokens) != 1:
            issues.append(
                LintIssue(where, f"'{{{{{body}}}}}' looks like a helper call; custom helpers are not allowed")
            )
            continue
        check_path(tokens[0])
    if stack:
        issues.append(LintIssue(where, f"unclosed block(s): {stack}"))
    return issues


def compile_typed(source: str, deps_type: type[Any], where: str) -> Any:
    try:
        return hbs.compile(source, deps_type)
    except Exception as e:  # pydantic_handlebars.TemplateSchemaError and parse errors
        raise TemplateLintError(f"{where}: {e}") from e


def render(compiled: Any, deps: Any) -> str:
    return str(compiled.render(deps))
