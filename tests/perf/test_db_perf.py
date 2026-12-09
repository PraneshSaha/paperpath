"""DB performance gate (PLAN §13, DB rule 9).

Generates a scaled DB from the real migrations, then for every registered query checks the plan
(no table SCAN / TEMP B-TREE unless whitelisted) and latency against its budget. Timing regressions
of more than 3× against tests/perf/baseline.json fail too. Run with `make perf`.

    PAPERPATH_PERF_SCALE=1.0 make perf     # full stress-test scale (~2 GB, ~2 min build)
"""

from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path

import pytest

from paperpath.db.connect import open_connection
from tests.perf.generate import build
from tests.perf.registry import CASCADES, QUERIES, WHITELIST

pytestmark = pytest.mark.perf
SCALE = float(os.environ.get("PAPERPATH_PERF_SCALE", "0.1"))
BASELINE = Path(__file__).with_name("baseline.json")
RESULTS: dict[str, float] = {}


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("perf") / f"perf_{SCALE}.db"
    build(path, SCALE)
    c = open_connection(path)
    yield c
    c.close()
    if os.environ.get("PAPERPATH_PERF_WRITE_BASELINE") == "1":
        BASELINE.write_text(json.dumps({"scale": SCALE, "median_ms": RESULTS}, indent=1, sort_keys=True))


def _flags(conn, sql, params):
    out = []
    for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params):
        d = row[3]
        if (
            d.startswith("SCAN")
            and not any(s in d for s in ("VIRTUAL TABLE", "CONSTANT ROW", "CO-ROUTINE"))
            and not d.startswith("SCAN h")
        ):
            out.append(d)
        if "TEMP B-TREE" in d:
            out.append(d)
    return out


def _median_ms(fn, n=11):
    fn()
    xs = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        xs.append((time.perf_counter() - t) * 1000)
    return statistics.median(xs)


@pytest.mark.parametrize("q", QUERIES, ids=lambda q: q.id)
def test_hot_query(conn, q):
    flags = _flags(conn, q.sql, q.params)
    if q.id not in WHITELIST:
        assert not flags, f"{q.id}: plan has {flags}. Add an index, or whitelist with a reason."
    med = _median_ms(lambda: conn.execute(q.sql, q.params).fetchall())
    RESULTS[q.id] = round(med, 3)
    assert med <= q.budget_ms, f"{q.id}: {med:.2f} ms > budget {q.budget_ms} ms"
    if BASELINE.exists():
        base = json.loads(BASELINE.read_text())
        if base.get("scale") == SCALE and q.id in base["median_ms"]:
            ref = max(base["median_ms"][q.id], 0.05)  # sub-50µs timings are noise
            assert med <= 3 * ref, f"{q.id}: {med:.2f} ms is >3× the baseline {ref:.2f} ms"


@pytest.mark.parametrize("case", CASCADES, ids=lambda c: c[0])
def test_cascade(conn, case):
    cid, budget, stmts = case
    conn.execute("SAVEPOINT s")
    t = time.perf_counter()
    try:
        for sql, params in stmts:
            conn.execute(sql, params)
        dt = (time.perf_counter() - t) * 1000
    finally:
        conn.execute("ROLLBACK TO s")
        conn.execute("RELEASE s")
    RESULTS[cid] = round(dt, 3)
    assert dt <= budget, f"{cid}: {dt:.1f} ms > {budget} ms"


def test_fk_integrity_of_generated_data(conn):
    assert conn.execute("PRAGMA foreign_key_check").fetchall()[:5] == []
