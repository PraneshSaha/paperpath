"""Learning speed: how long each pass of a primary paper takes, and each experiment's segments
(docs/phases/M15.md §15.1.5, §15.6.2). The trend rules live here only.

- Per pass, across papers in the order they finished it: a value counts when the pass is done, not partial,
  and has at least one slot. Under 3 values: no average; 3: the median; 4 or more: the first 3's median and
  the latest 3's. No mean anywhere.
- End to end: papers with all five passes done and no partial or unrecorded pass.
- Cost: a fixed number of grouped queries, whatever the number of papers.
"""

from __future__ import annotations

import re
import sqlite3
import statistics
from datetime import datetime
from typing import Any

from paperpath.services import focus, milestones

PASSES = focus.PASSES
SLOT = focus.SLOT
MEDIAN_AT = 3


# ---- the one trend summariser (papers per pass, end to end, experiment segments) -------------------------
def _med(vals: list[dict[str, Any]]) -> dict[str, float]:
    return {
        "active_s": float(statistics.median(v["active_s"] for v in vals)),
        "elapsed_s": float(statistics.median(v["elapsed_s"] for v in vals)),
    }


def trend(values: list[dict[str, Any]]) -> dict[str, Any]:
    """`values` in finish order, each with active_s and elapsed_s."""
    n = len(values)
    return {
        "values": values,
        "n": n,
        "median": _med(values) if n == MEDIAN_AT else None,
        "first3": _med(values[:MEDIAN_AT]) if n > MEDIAN_AT else None,
        "latest3": _med(values[-MEDIAN_AT:]) if n > MEDIAN_AT else None,
    }


# ---- short names ------------------------------------------------------------------------------------------
_PAREN = re.compile(r"\(([A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)\)")


def _initials(words: list[str]) -> str:
    return "".join(w[0].upper() for w in words if w)


def short_name(title: str, abstract: str | None) -> str:
    """A paper's short name: an acronym it gives itself ("I-JEPA" from "… Architecture (I-JEPA)"), the
    head of a "Name: subtitle" title, else the title (the screen cuts it to fit)."""
    for text in (title, abstract or ""):
        for m in _PAREN.finditer(text):
            acr = m.group(1)
            last = acr.split("-")[-1]
            letters = "".join(ch for ch in last if ch.isupper())
            if len(letters) < 2 or len(acr) > 12:
                continue
            words = re.split(r"[\s\-]+", text[: m.start()].strip())
            if _initials(words[-len(letters) :]) == letters:
                return acr
    head = title.split(":")[0].strip()
    if 2 <= len(head) <= 32 and head != title.strip():
        return head
    return title.strip()


# ---- papers -----------------------------------------------------------------------------------------------
def _primary_state(c: sqlite3.Connection, ids: list[int] | None) -> dict[int, tuple[int, bool]]:
    """paper → (earliest decided_at as unix seconds, live primary now) in one query."""
    q = (
        "SELECT pp.paper_id, MIN(CAST(strftime('%s', pp.decided_at) AS INTEGER)), "
        "MAX(pa.status = 'active' AND pa.archived_at IS NULL AND EXISTS "
        "(SELECT 1 FROM path_nodes n WHERE n.path_id = pa.id AND n.paper_id = pp.paper_id)) "
        "FROM path_primary pp JOIN paths pa ON pa.id = pp.path_id WHERE pp.is_primary = 1"
    )
    args: list[Any] = []
    if ids is not None:
        q += f" AND pp.paper_id IN ({','.join('?' * len(ids))})"
        args = list(ids)
    return {r[0]: (int(r[1] or 0), bool(r[2])) for r in c.execute(q + " GROUP BY pp.paper_id", args)}


def papers(c: sqlite3.Connection, now: int, paper_id: int | None = None) -> list[dict[str, Any]]:
    """Every paper in the metric (at least one slot stored with a pass), or just `paper_id`'s, newest first."""
    where, args = ("WHERE paper_id = ? AND pass_no IS NOT NULL", [paper_id]) if paper_id is not None else (
        "WHERE paper_id IS NOT NULL AND pass_no IS NOT NULL", [])  # fmt: skip
    groups: dict[int, dict[int, tuple[int, int, int]]] = {}
    for pid, n, cnt, lo, hi in c.execute(
        f"SELECT paper_id, pass_no, COUNT(*), MIN(slot), MAX(slot) FROM focus_slots {where} GROUP BY paper_id, pass_no",
        args,
    ):
        groups.setdefault(pid, {})[n] = (cnt, lo, hi)
    if not groups:
        return []
    ids = list(groups)
    marks = ",".join("?" * len(ids))
    done: dict[int, dict[int, int]] = {}
    for pid, n, d in c.execute(
        f"SELECT paper_id, pass_no, done_at FROM pass_progress WHERE paper_id IN ({marks})", ids
    ):
        done.setdefault(pid, {})[n] = focus.unix(d)
    partial = {
        (pid, n)
        for pid, n in c.execute(
            f"SELECT paper_id, pass_no FROM pass_time WHERE partial = 1 AND paper_id IN ({marks})", ids
        )
    }
    prim = _primary_state(c, ids)
    # pass 1's elapsed starts at its first slot once the paper was picked as primary
    p1_start = dict(
        c.execute(
            "SELECT f.paper_id, MIN(f.slot) FROM focus_slots f JOIN ("
            "SELECT paper_id, MIN(CAST(strftime('%s', decided_at) AS INTEGER)) AS t FROM path_primary "
            f"WHERE is_primary = 1 AND paper_id IN ({marks}) GROUP BY paper_id) d ON d.paper_id = f.paper_id "
            "WHERE f.pass_no = 1 AND f.slot * 15 >= d.t GROUP BY f.paper_id",
            ids,
        ).fetchall()
    )
    meta = {
        r[0]: (r[1], r[2])
        for r in c.execute(f"SELECT id, title, abstract FROM papers WHERE id IN ({marks})", ids)
    }
    out = []
    for pid, g in groups.items():
        d = done.get(pid, {})
        cur = focus.pass_of(d, now)
        ps: list[dict[str, Any]] = []
        for n in PASSES:
            cnt, lo, hi = g.get(n, (0, None, None))
            start = None if lo is None else (p1_start.get(pid, lo) if n == 1 else lo) * SLOT
            state = "done" if n in d else "current" if n == cur else "open"
            end = d.get(n) if state == "done" else now if state == "current" else None
            ps.append(
                {
                    "n": n,
                    "state": state,
                    "active_s": cnt * SLOT,
                    "started_at": focus.iso(start) if start is not None else None,
                    "done_at": focus.iso(d[n]) if n in d else None,
                    "elapsed_s": max(0, end - start) if start is not None and end is not None else None,
                    "partial": (pid, n) in partial,
                    "recorded": cnt > 0,
                    "last_slot": hi,
                }
            )
        starts = [focus.unix(p["started_at"]) for p in ps if p["started_at"]]
        first = focus.unix(ps[0]["started_at"]) if ps[0]["started_at"] else min(starts) if starts else None
        all_done = len(d) == len(PASSES) and all(n in d for n in PASSES)
        last_done = max(d.values()) if all_done else None
        title, abstract = meta.get(pid, ("(deleted paper)", None))
        out.append(
            {
                "paper_id": pid,
                "title": title,
                "short": short_name(title, abstract),
                "state": "done" if all_done else "in_progress",
                "live": prim.get(pid, (0, False))[1],
                "current_pass": None if all_done else cur,
                "first_at": focus.iso(first) if first is not None else None,
                "done_at": focus.iso(last_done) if last_done is not None else None,
                "active_s": sum(p["active_s"] for p in ps),
                "elapsed_s": max(0, (last_done or now) - first) if first is not None else None,
                "last_slot": max(hi for _c, _lo, hi in g.values()),
                "passes": ps,
            }
        )
    out.sort(key=lambda p: -p["last_slot"])
    return out


def _counts(p: dict[str, Any]) -> bool:
    return p["state"] == "done" and not p["partial"] and p["recorded"]


def pass_trends(ps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for n in PASSES:
        vals = sorted(
            (
                (
                    focus.unix(q["done_at"]),
                    {"paper_id": p["paper_id"], "active_s": q["active_s"], "elapsed_s": q["elapsed_s"]},
                )
                for p in ps
                if _counts(q := p["passes"][n - 1])
            ),
            key=lambda x: x[0],
        )
        rows.append({"pass": n, **trend([v for _t, v in vals])})
    e2e = sorted(
        (
            (
                focus.unix(p["done_at"]),
                {"paper_id": p["paper_id"], "active_s": p["active_s"], "elapsed_s": p["elapsed_s"]},
            )
            for p in ps
            if p["state"] == "done" and all(_counts(q) for q in p["passes"])
        ),
        key=lambda x: x[0],
    )
    rows.append({"pass": "e2e", **trend([v for _t, v in e2e])})
    return rows


def current(ps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Papers in progress (live primary with a current pass), most recent slot first."""
    out = []
    for p in ps:
        if not p["live"] or p["current_pass"] is None:
            continue
        q = p["passes"][p["current_pass"] - 1]
        out.append(
            {
                "paper_id": p["paper_id"],
                "pass": q["n"],
                "active_s": q["active_s"],
                "started_at": q["started_at"],
            }
        )
    return out


def _public(p: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: v for k, v in p.items() if k not in ("last_slot", "live", "passes")},
        "passes": [{k: v for k, v in q.items() if k != "last_slot"} for q in p["passes"]],
    }


def paper_time(c: sqlite3.Connection, paper_id: int, now: datetime | None = None) -> dict[str, Any] | None:
    """One paper's time for its passes page (the same function, one paper's rows)."""
    ps = papers(c, focus._now_s(now), paper_id)
    if not ps:
        return None
    p = _public(ps[0])
    return {k: p[k] for k in ("active_s", "elapsed_s", "first_at", "done_at", "state", "passes")}


# ---- experiments ------------------------------------------------------------------------------------------
def experiments(c: sqlite3.Connection, now: int) -> dict[str, Any]:
    rec_from = focus.recording_from(c)
    items = []
    for r in milestones.rows(c):
        m = milestones.view(c, r, now, rec_from)
        items.append({"id": r["id"], "title": r["title"], **m})
    trends = []
    for i, name in enumerate(milestones.SEGMENTS):
        vals = sorted(
            (
                (
                    _seg_end(x, name),
                    {"experiment_id": x["id"], "active_s": s["active_s"], "elapsed_s": s["elapsed_s"]},
                )
                for x in items
                if (s := x["segments"][i])["counts"]
            ),
            key=lambda v: v[0],
        )
        trends.append({"segment": name, **trend([v for _t, v in vals])})
    return {"items": items, "trend": trends}


def _seg_end(x: dict[str, Any], name: str) -> int:
    return focus.unix(x["first_run_at"] if name == "coding_run" else x["done_at"])


# ---- the whole card ---------------------------------------------------------------------------------------
def learning_speed(c: sqlite3.Connection, now: datetime | None = None) -> dict[str, Any]:
    from paperpath.services import experiments as exps

    t = focus._now_s(now)
    ps = papers(c, t)
    ex = experiments(c, t)
    ex["paths"] = exps.per_path(c, now)
    return {
        "papers": [_public(p) for p in ps],
        "trend": pass_trends(ps),
        "current": current(ps),
        "experiments": ex,
    }
