"""A tiny pytest reporter written into each run directory (no pytest-json-report dependency).

Loaded with `-p _pp_report`; writes one JSON file named by PP_REPORT: per test its id, name, the
docstring's first line (shown as the description), outcome, duration and a short failure text.
"""

from __future__ import annotations

PLUGIN_NAME = "_pp_report"

SOURCE = r"""
import json, os, time

_results = {}
_order = []
_t0 = time.time()


def pytest_collection_modifyitems(session, config, items):
    for it in items:
        doc = (getattr(it, "function", None) and it.function.__doc__) or ""
        _results[it.nodeid] = {"id": it.nodeid, "name": it.name, "file": str(it.fspath.basename) if hasattr(it, "fspath") else "",
                               "doc": doc.strip().splitlines()[0] if doc.strip() else "", "outcome": "not run", "duration": 0.0, "message": ""}
        _order.append(it.nodeid)


def pytest_runtest_logreport(report):
    r = _results.setdefault(report.nodeid, {"id": report.nodeid, "name": report.nodeid.split("::")[-1], "file": "", "doc": "",
                                            "outcome": "not run", "duration": 0.0, "message": ""})
    if report.nodeid not in _order:
        _order.append(report.nodeid)
    r["duration"] = round(r["duration"] + report.duration, 4)
    if report.failed:
        r["outcome"] = "error" if report.when != "call" else "failed"
        text = ""
        try:
            crash = report.longrepr.reprcrash
            text = crash.message
        except Exception:
            text = str(report.longrepr)
        detail = str(report.longrepr)
        r["message"] = text[:2000]
        r["detail"] = detail[-4000:]
    elif report.when == "call":
        r["outcome"] = "skipped" if report.skipped else "passed"
    elif report.skipped and r["outcome"] == "not run":
        r["outcome"] = "skipped"


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get("PP_REPORT")
    if not path:
        return
    tests = [_results[i] for i in _order]
    with open(path, "w") as f:
        json.dump({"exitstatus": int(exitstatus), "seconds": round(time.time() - _t0, 3), "tests": tests}, f)
"""
