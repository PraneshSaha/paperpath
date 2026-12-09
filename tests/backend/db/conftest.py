from __future__ import annotations

import pytest

from paperpath.db import Database


@pytest.fixture()
def db(tmp_path):
    d = Database.open(tmp_path / "t.db", strict=True)
    yield d
    d.close()
