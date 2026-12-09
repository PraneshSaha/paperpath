from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import pytest

from paperpath.agents.factory.loader import SPECS_DIR
from paperpath.db import Database


@pytest.fixture()
def specs(tmp_path: Path):
    """A writable copy of the real specs dir. `specs.write(name, yaml)` adds/overwrites a definition."""
    d = tmp_path / "specs"
    shutil.copytree(SPECS_DIR, d)

    class Specs:
        path = d

        def write(self, name: str, body: str) -> Path:
            p = d / f"{name}.yaml"
            p.write_text(textwrap.dedent(body))
            return p

    return Specs()


GOOD = """
name: {name}
instructions:
  - |
    <task>Help {{{{learner.name}}}}.</task>
metadata:
  paperpath:
    version: 1
    role: default
    deps: ProbeDeps
    output: {output}
    fragments: {fragments}
    user_template: |
      <question>{{{{input.question}}}}</question>
"""


def good(name="t_agent", output="text", fragments="[]", **extra):
    return GOOD.format(name=name, output=output, fragments=fragments)


@pytest.fixture()
def db(tmp_path):
    d = Database.open(tmp_path / "t.db", strict=True)
    yield d
    d.close()
