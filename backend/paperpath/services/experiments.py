"""Experiments and the research journal (docs/phases/M9a.md §9.2).

An experiment is a folder you edit (`~/.paperpath/experiments/<id>/`, derived from the id) plus a command
you run on a runner. Each run gets a snapshot of the folder; its code and its `outputs/` are kept under
`runs/<run id>/` in the folder. The journal holds notes (on an experiment, a paper, or nothing) and one
entry per finished run, whose facts (status, runner, time, cost, log) are read live from the run.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from paperpath.runners import base, envs

STATUSES = ("planned", "running", "done", "dropped")
KINDS = ("note", "run", "session", "finding")  # findings live in their own table, merged into the timeline
EDITABLE = (".py", ".txt", ".md", ".json", ".yaml", ".yml", ".toml", ".cfg", ".sh", ".csv")
MAX_FILE = 1_000_000
MAX_SNAPSHOT = 50 * 1024 * 1024
MAX_OUTPUTS = 200 * 1024 * 1024
SKIP_DIRS = ("runs", "outputs", "sessions", "volumes", "__pycache__")
FIXED = ("requirements.txt", "main.py")  # read by name (the env, the default command): never renamed
MAX_SNAPSHOT_NOTEBOOK = (
    5 * 1024 * 1024
)  # bigger notebooks stay out of run snapshots (runs never execute them)
TIMEOUTS = (600, 1800, 3600, 7200, 21600)
_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_ID = re.compile(r"^exp-[0-9a-f]{12}$")

MAIN_PY = '''"""{title}

Hypothesis: {hypothesis}

Run it with the Run button. Anything written to outputs/ comes back under runs/<run>/outputs/.
"""
from pathlib import Path

out = Path("outputs")
out.mkdir(exist_ok=True)

print("hello from the experiment")
(out / "result.txt").write_text("replace me with your measurement\\n")
'''
REQUIREMENTS = "numpy\n"


def scaffold_main(title: str, hypothesis: str, done_when: str = "") -> str:
    """The seeded main.py. A pass 4 experiment's docstring also says when it's done (M16)."""
    text = MAIN_PY.format(title=title, hypothesis=hypothesis or "(write it here)")
    dw = " ".join((done_when or "").split())[:600]
    if dw:
        text = text.replace("\n\nRun it with", f"\n\nDone when: {dw}\n\nRun it with", 1)
    return text


class ExperimentError(Exception):
    def __init__(self, msg: str, status: int = 422) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def folder(home: Path, exp_id: str) -> Path:
    if not _ID.fullmatch(exp_id):
        raise ExperimentError("That experiment doesn't exist.", 404)
    return home / "experiments" / exp_id


# ---- experiments ---------------------------------------------------------------------------------------
def _title(t: str) -> str:
    t = " ".join((t or "").split())
    if not t:
        raise ExperimentError("Give the experiment a title.")
    return t[:200]


def short_title(text: str, n: int = 80) -> str:
    """A title from an idea's text: its first sentence, cut at a word."""
    t = " ".join(text.split())
    m = re.match(r"(.+?[.?!])(\s|$)", t)
    t = m.group(1) if m and len(m.group(1)) <= n else t
    if len(t) <= n:
        return t.rstrip(".")
    return t[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def create(
    c: sqlite3.Connection,
    home: Path,
    *,
    title: str,
    hypothesis: str = "",
    paper_ids: list[int] | None = None,
    item_ids: list[str] | None = None,
    purpose: tuple[str, int] | None = None,
    done_when: str = "",
    staged: Any = None,
) -> str:
    """A new experiment and its folder, testing the given questions (M11). `purpose` (purpose, paper id)
    links that paper as the experiment's pass 4 or reproduce paper (M16); `done_when` goes into main.py's
    docstring. `staged` (a fork's staging tree, `forks.Staged`, M17) becomes the folder instead of the
    scaffold: `forks.record` inserts its rows and moves it into place as the last step."""
    eid = _id("exp")
    title = _title(title)
    hyp = (hypothesis or "").strip()[:4000]
    ids = _check_items(c, item_ids or [])
    paper_ids = list(paper_ids or [])
    if purpose is not None and purpose[1] not in paper_ids:
        paper_ids.append(purpose[1])
    now = _now()
    c.execute(
        "INSERT INTO experiments(id, title, hypothesis, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        (eid, title, hyp or None, "planned", now, now),
    )
    for pid in dict.fromkeys(paper_ids or []):
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (pid,)).fetchone() is None:
            raise ExperimentError("One of those papers doesn't exist.", 404)
        c.execute(
            "INSERT INTO experiment_papers(experiment_id, paper_id, purpose) VALUES (?,?,?)",
            (eid, pid, purpose[0] if purpose is not None and purpose[1] == pid else None),
        )
    if ids:
        _link(c, eid, ids, now)
        from paperpath.services import research

        research.tick(c, "next", source="experiment", label=f"Experiment testing your questions: {research.short(title)}",
                      link={"to": "experiment", "id": eid})  # fmt: skip
    if purpose is not None and purpose[0] == "reproduce":
        from paperpath.services import reproduce

        reproduce.activate(c, purpose[1])
    if staged is not None:
        from paperpath.services import forks

        forks.record(c, home, eid, staged)
        return eid
    d = folder(home, eid)
    d.mkdir(parents=True, exist_ok=False)
    (d / "main.py").write_text(scaffold_main(title, hyp, done_when), encoding="utf-8")
    (d / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    return eid


MAX_ITEMS = 20


def _check_items(c: sqlite3.Connection, item_ids: list[str]) -> list[str]:
    """Every id exists (checked before anything is written), at most MAX_ITEMS, deduplicated."""
    ids = list(dict.fromkeys(item_ids))
    if len(ids) > MAX_ITEMS:
        raise ExperimentError(f"Test at most {MAX_ITEMS} questions at once.")
    for iid in ids:
        if c.execute("SELECT 1 FROM research_items WHERE id = ?", (iid,)).fetchone() is None:
            raise ExperimentError("One of those questions doesn't exist.", 404)
    return ids


def _link(c: sqlite3.Connection, eid: str, ids: list[str], now: str) -> None:
    for iid in ids:
        c.execute(
            "INSERT OR IGNORE INTO experiment_items(experiment_id, item_id, added_at) VALUES (?,?,?)",
            (eid, iid, now),
        )
        c.execute("UPDATE research_items SET updated_at = ? WHERE id = ?", (now, iid))


def link_items(c: sqlite3.Connection, eid: str, item_ids: list[str]) -> None:
    """Put more questions under test (idempotent: ones already linked keep their place)."""
    _row(c, eid)
    ids = _check_items(c, item_ids)
    if not ids:
        raise ExperimentError("Pick a question.")
    _link(c, eid, ids, _now())


def unlink_item(c: sqlite3.Connection, eid: str, item_id: str) -> None:
    """Stop testing a question here; its findings stay with the question."""
    _row(c, eid)
    c.execute("DELETE FROM experiment_items WHERE experiment_id = ? AND item_id = ?", (eid, item_id))
    c.execute("UPDATE research_items SET updated_at = ? WHERE id = ?", (_now(), item_id))


def prefill(c: sqlite3.Connection, item_ids: list[str]) -> dict[str, Any]:
    """What "Test in an experiment" fills in: a title, the questions, their papers, and the experiments
    already testing any of them (shown, never blocking)."""
    ids = _check_items(c, item_ids)
    if not ids:
        raise ExperimentError("Pick a question.")
    from paperpath.services import research_items

    its = research_items.items(c, item_ids=ids)
    its.sort(key=lambda i: ids.index(i["id"]))
    marks = ",".join("?" * len(ids))
    papers = [
        {"id": p[0], "title": p[1], "year": p[2]}
        for p in c.execute(
            f"SELECT p.id, p.title, p.year FROM research_item_papers x JOIN papers p ON p.id = x.paper_id WHERE x.item_id IN ({marks}) "
            f"UNION SELECT p.id, p.title, p.year FROM research_items i JOIN papers p ON p.id = i.source_paper_id WHERE i.id IN ({marks}) "
            "ORDER BY 3, 2",
            (*ids, *ids),
        )
    ]
    existing = [
        {"id": r[0], "title": r[1], "status": r[2]}
        for r in c.execute(
            f"SELECT DISTINCT e.id, e.title, e.status FROM experiment_items x JOIN experiments e ON e.id = x.experiment_id "
            f"WHERE x.item_id IN ({marks}) AND e.deleted_at IS NULL ORDER BY e.created_at DESC",
            ids,
        )
    ]
    return {"items": its, "title": short_title(its[0]["text"]), "papers": papers, "existing": existing}


def _row(c: sqlite3.Connection, eid: str) -> Any:
    r = c.execute(
        "SELECT id, title, hypothesis, status, command, timeout_s, runner_id, env_hash, created_at, updated_at, deleted_at, machine_json "
        "FROM experiments WHERE id = ?",
        (eid,),
    ).fetchone()
    if r is None or r[10]:
        raise ExperimentError("That experiment doesn't exist.", 404)
    return r


def get(c: sqlite3.Connection, home: Path, eid: str) -> dict[str, Any]:
    r = _row(c, eid)
    papers = [
        {"id": p[0], "title": p[1], "year": p[2], "purpose": p[3]}  # purpose: pass4 | reproduce | None (M16)
        for p in c.execute(
            "SELECT p.id, p.title, p.year, x.purpose FROM experiment_papers x JOIN papers p ON p.id = x.paper_id "
            "WHERE x.experiment_id = ? ORDER BY p.year, p.title",
            (eid,),
        )
    ]
    from paperpath.services import forks, milestones, research_items

    items = research_items.items(c, experiment_id=eid)  # the questions under test, in the order added
    live = c.execute(
        "SELECT id FROM impl_runs WHERE experiment_id = ? AND status IN ('queued','provisioning','running') LIMIT 1",
        (eid,),
    ).fetchone()
    return {
        "id": r[0], "title": r[1], "hypothesis": r[2], "status": r[3], "command": r[4], "timeout_s": r[5],
        "runner_id": r[6], "env_hash": r[7], "created_at": r[8], "updated_at": r[9], "papers": papers,
        "items": items, "live_run": live[0] if live else None, "folder": str(folder(home, eid)),
        "machines": json.loads(r[11]) if r[11] else {},  # {provider: machine}; missing: Compute's defaults
        "milestones": milestones.of(c, eid),  # started coding → first run → done (M15 §15.6)
        # M17: what it was forked from, its live forks, and whether it's in the experiment graph
        "parents": forks.parents_of(c, eid), "children": forks.children_of(c, eid),
        "in_graph": eid in forks.in_lineage(c),
    }  # fmt: skip


def listing(c: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = c.execute(
        "SELECT e.id, e.title, e.status, e.updated_at, "
        "(SELECT max(created_at) FROM journal_entries j WHERE j.experiment_id = e.id), "
        "(SELECT group_concat(p.title, '\x1f') FROM experiment_papers x JOIN papers p ON p.id = x.paper_id WHERE x.experiment_id = e.id) "
        "FROM experiments e WHERE e.deleted_at IS NULL ORDER BY coalesce("
        "(SELECT max(created_at) FROM journal_entries j WHERE j.experiment_id = e.id), e.updated_at) DESC"
    ).fetchall()
    from paperpath.services import forks

    parents = forks.first_parents(c)
    return [
        {
            "id": r[0],
            "title": r[1],
            "status": r[2],
            "updated_at": r[3],
            "last_entry_at": r[4],
            "papers": r[5].split("\x1f") if r[5] else [],
            "parents": parents.get(r[0], []),  # M17: forked from, in order
        }
        for r in rows
    ]


def count_state(row: Any) -> str:
    """One state per experiment, from its stored status (the chip, the experiment page and every count)."""
    st = row["status"] if isinstance(row, dict) else row
    return st if st in STATUSES else "planned"


def per_path(
    c: sqlite3.Connection, now: datetime | None = None, path_id: str | None = None
) -> dict[str, Any]:
    """Experiments counted per path (docs/phases/M15.md §15.7): an experiment belongs to every path holding
    one of its papers, once per path. No `path_id`: every active path's row (archived ones left out of the
    rows but not "No path"), the "No path" row and the totals. With `path_id`: that path's card, with its
    papers and their experiments. A fixed number of queries; writes nothing."""
    from datetime import timedelta

    from paperpath.services import streak

    today = streak.day_of(streak.local_now(now), streak.rollover_hour(c))
    this_week = streak.week_of(today)
    weeks = [this_week - timedelta(weeks=11 - i) for i in range(12)]
    widx = {w.isoformat(): i for i, w in enumerate(weeks)}
    paths = {
        r[0]: {"title": r[1], "archived": r[2] is not None}
        for r in c.execute(
            "SELECT id, title, archived_at FROM paths WHERE status = 'active' OR id = ? ORDER BY updated_at DESC",
            (path_id,),
        )
    }
    exps: dict[str, dict[str, Any]] = {}
    for eid, title, status, done_day, done_at, pid, node_path in c.execute(
        "SELECT e.id, e.title, e.status, e.done_day, e.done_at, x.paper_id, n.path_id FROM experiments e "
        "LEFT JOIN experiment_papers x ON x.experiment_id = e.id LEFT JOIN path_nodes n ON n.paper_id = x.paper_id "
        "WHERE e.deleted_at IS NULL ORDER BY e.created_at"
    ):
        x = exps.setdefault(
            eid,
            {
                "id": eid,
                "title": title,
                "state": count_state(status),
                "done_day": done_day,
                "done_at": done_at,
                "papers": set(),
                "paths": set(),
            },
        )
        if pid is not None:
            x["papers"].add(pid)
        if node_path in paths:
            x["paths"].add(node_path)
            x.setdefault("on", set()).add((node_path, pid))

    def week_counts(xs: list[dict[str, Any]]) -> list[int]:
        out = [0] * len(weeks)
        for x in xs:
            if x["state"] == "done" and x["done_day"]:
                i = widx.get(streak.week_of(date.fromisoformat(x["done_day"])).isoformat())
                if i is not None:
                    out[i] += 1
        return out

    def counts(xs: list[dict[str, Any]]) -> dict[str, int]:
        return {s: sum(x["state"] == s for x in xs) for s in ("done", "running", "planned", "dropped")}

    totals = dict(
        c.execute(
            "SELECT path_id, COUNT(DISTINCT paper_id) FROM path_nodes WHERE paper_id IS NOT NULL GROUP BY path_id"
        ).fetchall()
    )

    def on_path(p: str) -> list[dict[str, Any]]:
        return [x for x in exps.values() if p in x["paths"]]

    def papers_with(p: str) -> int:
        return len({pid for x in on_path(p) for (q, pid) in x.get("on", ()) if q == p})

    if path_id is not None:
        xs = on_path(path_id)
        wk = week_counts(xs)
        by_paper: dict[int, list[dict[str, Any]]] = {}
        for x in xs:
            for q, pid in x.get("on", ()):
                if q == path_id:
                    by_paper.setdefault(pid, []).append(
                        {"id": x["id"], "title": x["title"], "state": x["state"], "done_at": x["done_at"]}
                    )
        plist: list[dict[str, Any]] = []
        seen: set[int] = set()
        for nid, pid, fin in c.execute(
            "SELECT n.id, n.paper_id, rp.finished_at FROM path_nodes n LEFT JOIN reading_progress rp ON rp.paper_id = n.paper_id "
            "WHERE n.path_id = ? AND n.paper_id IS NOT NULL ORDER BY n.stage_idx, n.order_idx",
            (path_id,),
        ):
            if pid in seen:
                continue
            seen.add(pid)
            plist.append({"paper_id": pid, "node_id": nid, "finished": fin is not None,
                          "experiments": by_paper.get(pid, [])})  # fmt: skip
        return {
            "path_id": path_id,
            "total_papers": totals.get(path_id, 0),
            "papers_with": papers_with(path_id),
            "counts": counts(xs),
            "done_untimed": sum(x["state"] == "done" and not x["done_day"] for x in xs),
            "weeks": [{"start": w.isoformat(), "done": n} for w, n in zip(weeks, wk, strict=True)],
            "compare": {"this_week": wk[-1], "last4": sum(wk[-4:]), "prev4": sum(wk[-8:-4])},
            "papers": plist,
        }
    rows = [
        {
            "path_id": p,
            "title": meta["title"],
            **{k: v for k, v in counts(on_path(p)).items() if k in ("done", "running")},
            "papers_with": papers_with(p),
            "total_papers": totals.get(p, 0),
            "weeks": week_counts(on_path(p)),
        }
        for p, meta in paths.items()
        if not meta["archived"]
    ]
    none = [x for x in exps.values() if not x["paths"]]
    if none:
        k = counts(none)
        rows.append({"path_id": None, "title": "No path", "done": k["done"], "running": k["running"],
                     "papers_with": None, "total_papers": None, "weeks": week_counts(none)})  # fmt: skip
    every = counts(list(exps.values()))
    return {"total_done": every["done"], "total_running": every["running"], "rows": rows}


def update(c: sqlite3.Connection, eid: str, body: dict[str, Any]) -> None:
    """Done is a milestone: marking done stamps its time and habit day; moving off done clears them."""
    old = _row(c, eid)[3]
    sets: dict[str, Any] = {}
    if body.get("title") is not None:
        sets["title"] = _title(body["title"])
    if body.get("hypothesis") is not None:
        sets["hypothesis"] = str(body["hypothesis"]).strip()[:4000] or None
    if body.get("status") is not None:
        if body["status"] not in STATUSES:
            raise ExperimentError("Status is planned, running, done or dropped.")
        sets["status"] = body["status"]
    if body.get("command") is not None:
        parse_command(body["command"])  # refuses what can't be run
        sets["command"] = " ".join(str(body["command"]).split())
    if body.get("timeout_s") is not None:
        if int(body["timeout_s"]) not in TIMEOUTS:
            raise ExperimentError("Pick one of the offered time limits.")
        sets["timeout_s"] = int(body["timeout_s"])
    if "runner_id" in body:
        rid = body["runner_id"]
        if rid is not None:
            k = c.execute("SELECT kind, is_archived FROM runners WHERE id = ?", (rid,)).fetchone()
            if k is None or k[1]:
                raise ExperimentError("That runner doesn't exist.", 404)
            if k[0] not in base.EXPERIMENT_KINDS:
                raise ExperimentError("Experiments run on this Mac, an SSH host, Modal or RunPod.", 409)
        sets["runner_id"] = rid
    if sets:
        sets["updated_at"] = _now()
        c.execute(
            f"UPDATE experiments SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
            (*sets.values(), eid),
        )
    new = sets.get("status", old)
    if new != old:
        from paperpath.services import milestones

        if new == "done":
            milestones.mark(c, eid, "done")
        elif old == "done":
            milestones.clear_done(c, eid)


def link_paper(c: sqlite3.Connection, eid: str, paper_id: int, on: bool) -> None:
    """Link or unlink a paper. Unlinking drops the link's purpose with it (pass 4 then needs code again)."""
    _row(c, eid)
    if on:
        if c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None:
            raise ExperimentError("That paper doesn't exist.", 404)
        c.execute(
            "INSERT OR IGNORE INTO experiment_papers(experiment_id, paper_id) VALUES (?,?)", (eid, paper_id)
        )
    else:
        c.execute("DELETE FROM experiment_papers WHERE experiment_id = ? AND paper_id = ?", (eid, paper_id))


PURPOSES = ("pass4", "reproduce")


def set_purpose(c: sqlite3.Connection, eid: str, paper_id: int, purpose: str | None) -> None:
    """Why this experiment is linked to this paper (M16 §16.1.5): its pass 4 code, toward Reproduce, or
    nothing. Only the learner's press sets it. An experiment is pass 4's for at most one paper."""
    _row(c, eid)
    if purpose is not None and purpose not in PURPOSES:
        raise ExperimentError("The purpose is pass4, reproduce or none.")
    if (
        c.execute(
            "SELECT 1 FROM experiment_papers WHERE experiment_id = ? AND paper_id = ?", (eid, paper_id)
        ).fetchone()
        is None
    ):
        raise ExperimentError("That paper isn't linked to this experiment.", 404)
    if purpose == "pass4":
        other = c.execute(
            "SELECT p.title FROM experiment_papers x JOIN papers p ON p.id = x.paper_id "
            "WHERE x.experiment_id = ? AND x.purpose = 'pass4' AND x.paper_id != ?",
            (eid, paper_id),
        ).fetchone()
        if other is not None:
            raise ExperimentError(f"This experiment is already pass 4's for “{other[0]}”.", 409)
    try:
        c.execute(
            "UPDATE experiment_papers SET purpose = ? WHERE experiment_id = ? AND paper_id = ?",
            (purpose, eid, paper_id),
        )
    except sqlite3.IntegrityError:  # uq_experiment_papers_pass4, raced
        raise ExperimentError("This experiment is already pass 4's for another paper.", 409) from None
    if purpose == "reproduce":
        from paperpath.services import reproduce

        reproduce.activate(c, paper_id)  # counting toward Reproduce sets the goal (the learner's press)


def purposes(c: sqlite3.Connection, eid: str) -> dict[int, str | None]:
    """paper id → the link's purpose, for this experiment's papers."""
    return {
        int(r[0]): r[1]
        for r in c.execute("SELECT paper_id, purpose FROM experiment_papers WHERE experiment_id = ?", (eid,))
    }


def linked(c: sqlite3.Connection, home: Path, paper_id: int, purpose: str | None) -> list[dict[str, Any]]:
    """This paper's live experiments linked with `purpose` (None: no purpose), newest first, each with its
    code evidence (`code_runs.evidence`)."""
    from paperpath.services import code_runs

    rows = c.execute(
        "SELECT e.id, e.title, e.status FROM experiment_papers x JOIN experiments e ON e.id = x.experiment_id "
        "WHERE x.paper_id = ? AND x.purpose IS ? AND e.deleted_at IS NULL ORDER BY e.created_at DESC",
        (paper_id, purpose),
    ).fetchall()
    ev = code_runs.evidence(c, home, [r[0] for r in rows])
    return [
        {
            "id": r[0],
            "title": r[1],
            "status": r[2],
            "purpose": purpose,
            "code": {k: ev[r[0]][k] for k in ("ok", "at", "how")},
        }
        for r in rows
    ]


def remove(c: sqlite3.Connection, home: Path, eid: str) -> str | None:
    """Soft-delete; the folder is moved aside (never deleted). Returns where it went."""
    _row(c, eid)
    if c.execute(
        "SELECT 1 FROM impl_runs WHERE experiment_id = ? AND status IN ('queued','provisioning','running')",
        (eid,),
    ).fetchone():
        raise ExperimentError("A run is going: stop it first.", 409)
    if c.execute(
        "SELECT 1 FROM notebook_sessions WHERE experiment_id = ? AND status != 'ended'", (eid,)
    ).fetchone():
        raise ExperimentError("A notebook kernel is running: stop it first.", 409)
    c.execute("UPDATE experiments SET deleted_at = ?, updated_at = ? WHERE id = ?", (_now(), _now(), eid))
    d = folder(home, eid)
    if d.exists():
        dst = d.with_name(f"{d.name}.trash-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}")
        d.rename(dst)
        return str(dst)
    return None


def open_folder(home: Path, eid: str) -> None:
    from paperpath.services import desktop

    try:
        desktop.open_in_finder(folder(home, eid))
    except desktop.DesktopError as e:
        raise ExperimentError(str(e), e.status) from None


# ---- files ---------------------------------------------------------------------------------------------
def safe_rel(path: str, suffixes: tuple[str, ...] = EDITABLE) -> str:
    p = PurePosixPath(path.replace("\\", "/"))
    if not p.parts or p.is_absolute() or len(p.parts) > 3:
        raise ExperimentError("File paths must be relative and at most three folders deep.")
    for part in p.parts:
        if part in (".", "..") or not _PART.match(part):
            raise ExperimentError(f"“{path}” isn't an allowed file name (letters, digits, _ . - only).")
    if p.parts[0] in SKIP_DIRS:
        raise ExperimentError("runs/ and outputs/ are written by runs, not edited here.")
    if not p.name.endswith(suffixes):
        raise ExperimentError(f"Only {', '.join(suffixes)} files can be edited here.")
    return str(p)


def walk(root: Path, under: tuple[str, ...] = ()) -> list[Path]:
    """The experiment's own files, sorted: regular files only (no links, no specials), no dot-names, no
    `__pycache__`, nothing under the top-level `SKIP_DIRS`. The one walker (docs/phases/M17.md §17.1.4): it
    prunes before descending, so the kernel overlay and `.paperpath/` are never entered. `under` walks one
    folder of it (its parts, already checked by the caller)."""
    if under and (under[0] in SKIP_DIRS or any(x.startswith(".") or x == "__pycache__" for x in under)):
        return []
    top = root.joinpath(*under)
    if not top.is_dir() or top.is_symlink():
        return []
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
        d = Path(dirpath)
        at_top = d == root
        dirnames[:] = [
            n for n in dirnames
            if not n.startswith(".") and n != "__pycache__" and not (at_top and n in SKIP_DIRS)
            and not (d / n).is_symlink()
        ]  # fmt: skip
        for name in filenames:
            if name.startswith("."):
                continue
            p = d / name
            try:
                if stat.S_ISREG(os.lstat(p).st_mode):
                    out.append(p)
            except OSError:
                continue
    out.sort()
    return out


def files(home: Path, eid: str) -> list[dict[str, Any]]:
    root = folder(home, eid)
    out: list[Any] = []
    for p in walk(root):
        rel = p.relative_to(root).as_posix()
        size = p.stat().st_size
        editable = p.name.endswith(EDITABLE) and size <= MAX_FILE and len(p.relative_to(root).parts) <= 3
        nb = p.suffix == ".ipynb" and len(p.relative_to(root).parts) <= 3  # opens on its own page (M9b)
        out.append(
            {"path": rel, "size": size, "editable": editable, "notebook": nb, "renamable": _renamable(rel)}
        )
    return out


def check_inside(root: Path, p: Path, err: Callable[..., Exception] | None = None) -> None:
    """`p` is inside the experiment folder and isn't a link, nor under one (checked on every use)."""
    e = err or ExperimentError
    cur = p
    while cur != root:
        if cur.is_symlink():
            raise e("That file is a link to somewhere else, so it isn't opened here.")
        cur = cur.parent
    if not p.resolve().is_relative_to(root.resolve()):
        raise e("That path leaves the experiment folder.")


def _keeps(rel: str) -> tuple[str, ...]:
    """The suffixes a file may be renamed to: a notebook stays one; an editable file may become another
    editable one; anything else keeps its own suffix."""
    name = PurePosixPath(rel).name
    if name.endswith(".ipynb"):
        return (".ipynb",)
    if name.endswith(EDITABLE):
        return EDITABLE
    return (PurePosixPath(rel).suffix or name,)  # no suffix: the name must stay as it is


def _renamable(rel: str) -> bool:
    if rel in FIXED:
        return False
    try:
        safe_rel(rel, _keeps(rel))
    except ExperimentError:
        return False
    return True


def rename_target(rel: str, name: str) -> str:
    """The path `rel` gets when renamed to `name` in its own folder, by the file rename rules (a notebook
    stays one, a file without a suffix keeps its name as its ending, never onto a FIXED name). One rule for
    the workspace's rename and a fork's "keep both" (M17 §17.1.3)."""
    name = name.strip()
    if not name or "/" in name or "\\" in name:
        raise ExperimentError("Give a new name (renaming doesn't move a file to another folder).")
    keeps = _keeps(rel)
    if keeps == (".ipynb",) and not name.endswith(".ipynb"):
        name += ".ipynb"
    parent = PurePosixPath(rel).parent
    new = safe_rel(str(parent / name) if str(parent) != "." else name, keeps)
    if len(keeps) == 1 and keeps[0] != ".ipynb" and PurePosixPath(new).suffix != PurePosixPath(rel).suffix:
        raise ExperimentError(f"“{PurePosixPath(rel).name}” keeps its {keeps[0]} ending.")
    if new in FIXED:
        raise ExperimentError(f"PaperPath uses {new} by name: pick another.", 409)
    return new


def plan_rename(home: Path, eid: str, rel: str, name: str) -> tuple[Path, Path, str]:
    """Where `rel` goes when it's renamed to `name` in the same folder: (from, to, the new path). Nothing
    moves here; the caller renames last, after any other change it makes in the same transaction. The new
    path equals `rel` when nothing changes (a case-only rename doesn't count as nothing)."""
    root = folder(home, eid)
    listed = {p.relative_to(root).as_posix(): p for p in walk(root)}
    if rel not in listed:
        raise ExperimentError("That file doesn't exist.", 404)
    if rel in FIXED:
        raise ExperimentError(f"PaperPath uses {rel} by name, so it keeps it.", 409)
    if not _renamable(rel):
        raise ExperimentError("That file can't be renamed here.", 409)
    new = rename_target(rel, name)
    src, dst = listed[rel], root / new
    check_inside(root, src)
    check_inside(root, dst)
    if new == rel:
        return src, dst, rel
    if dst.exists() and not dst.samefile(src):  # samefile: a case-only rename on macOS
        raise ExperimentError(f"“{new}” already exists.", 409)
    return src, dst, new


def apply_rename(src: Path, dst: Path) -> None:
    """The rename itself (one `os.rename`, never copy then delete)."""
    os.rename(src, dst)


def write_file(home: Path, eid: str, rel: str, text: str) -> None:
    root = folder(home, eid)
    rel = safe_rel(rel)
    if len(text.encode()) > MAX_FILE:
        raise ExperimentError("Files are limited to 1 MB.", 413)
    t = root / rel
    t.parent.mkdir(parents=True, exist_ok=True)
    if not t.resolve().is_relative_to(root.resolve()):
        raise ExperimentError("That path leaves the experiment folder.")
    t.write_text(text, encoding="utf-8")


def delete_file(home: Path, eid: str, rel: str) -> None:
    p = folder(home, eid) / safe_rel(rel)
    if p.is_file():
        p.unlink()


# ---- running -------------------------------------------------------------------------------------------
def parse_command(cmd: str) -> list[str]:
    try:
        argv = shlex.split(cmd or "")
    except ValueError:
        raise ExperimentError("That command has an unclosed quote.") from None
    if not argv:
        raise ExperimentError("Give a command to run, like python main.py.")
    if len(" ".join(argv)) > 500:
        raise ExperimentError("Keep the command under 500 characters.")
    return argv


def requirements(home: Path, eid: str) -> tuple[list[str], list[str]]:
    """The packages to install, and the lines left out (options, URLs, paths are never installed)."""
    p = folder(home, eid) / "requirements.txt"
    lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
    kept = envs.normalise(lines)
    stripped = [ln.strip() for ln in lines]
    dropped = [s for s in stripped if dropped_line(s)]
    return kept, dropped


def req_line(row: str) -> str:
    """A requirements row without its comment, stripped."""
    return row.split("#", 1)[0].strip()


def req_index(rows: list[str]) -> dict[str, int]:
    """Canonical package name → the index of the first row naming it, for rows `is_req` accepts. The one
    primitive behind a live install's merge (`add_requirements`) and a fork's (`forks.merge_requirements`)."""
    from paperpath.runners import _pp_pkgs as pkgs

    where: dict[str, int] = {}
    for i, row in enumerate(rows):
        s = req_line(row)
        if s and pkgs.is_req(s):
            where.setdefault(pkgs.canon(pkgs.name_of(s)), i)
    return where


def dropped_line(s: str) -> bool:
    """A requirements line that's never installed (options, URLs, paths): shown, kept, not installed."""
    return bool(s) and not s.startswith("#") and (s.startswith(("-", ".", "/")) or "://" in s)


def add_requirements(home: Path, eid: str, lines: list[str]) -> list[str]:
    """Lines a live install put in (docs/phases/M9b.md §9b.13): a name requirements.txt doesn't have is
    appended; a name it has with other text has that line replaced (`numpy` → `numpy==1.26.4`). Comments,
    blank lines and order are kept; only `REQ` lines are taken; the 1 MB limit holds. Returns the lines that
    changed the file (none: the file isn't written)."""
    from paperpath.runners import _pp_pkgs as pkgs

    p = folder(home, eid) / "requirements.txt"
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    rows = text.splitlines()
    where = req_index(rows)
    changed: list[str] = []
    for raw in lines:
        line = " ".join(raw.split())
        if not pkgs.is_req(line):
            continue
        n = pkgs.canon(pkgs.name_of(line))
        if n in where:
            if not pkgs.same(rows[where[n]].split("#", 1)[0], line):
                rows[where[n]] = line
                changed.append(line)
        else:
            where[n] = len(rows)
            rows.append(line)
            changed.append(line)
    if not changed:
        return []
    out = "\n".join(rows) + "\n"
    if len(out.encode()) > MAX_FILE:
        raise ExperimentError("requirements.txt would be over 1 MB.", 413)
    write_file(home, eid, "requirements.txt", out)
    return changed


def snapshot(src: Path, dst: Path) -> None:
    """The experiment's files for one run (not runs/, outputs/, dot-folders or caches), at most 50 MB."""
    picked = [p for p in walk(src) if not (p.suffix == ".ipynb" and p.stat().st_size > MAX_SNAPSHOT_NOTEBOOK)]
    total = sum(p.stat().st_size for p in picked)
    if total > MAX_SNAPSHOT:
        raise ExperimentError(
            f"The folder is {total / 1024**2:.0f} MB; runs take at most {MAX_SNAPSHOT // 1024**2} MB. "
            "Move data into the run's own download, or out of the folder."
        )
    for p in picked:
        t = dst / p.relative_to(src)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)


def run_dir_for(home: Path, rid: str) -> Path:
    d = home / "runs" / rid
    if not re.fullmatch(r"run-[0-9a-f]{12}", rid):
        raise ValueError("bad run id")
    return d


def spec(c: sqlite3.Connection, home: Path, eid: str, rid: str) -> base.RunSpec:
    e = _row(c, eid)
    reqs, _dropped = requirements(home, eid)
    h = envs.env_hash(reqs)
    argv = parse_command(e[4])
    if argv[0] in ("python", "python3"):
        argv[0] = "{python}"
    src = folder(home, eid)
    keep = src / "runs" / rid / "code"

    def materialise(d: Path) -> None:
        if d.exists():
            raise ValueError("run directory exists")
        d.mkdir(parents=True)
        snapshot(src, d)
        (d / "outputs").mkdir(exist_ok=True)
        # what produced the result, kept with the experiment
        snapshot(src, keep)
        (keep / "COMMAND").write_text(" ".join(shlex.quote(a) for a in parse_command(e[4])) + "\n")

    return base.RunSpec(
        run_id=rid, owner=base.Owner.experiment(eid), kind="command", materialise=materialise, cmd=argv,
        env={"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg",
             "PP_OUTPUTS": "{run}/outputs"},
        env_hash=h, requirements=reqs, timeout_s=float(e[5]), extra={"pull": ["outputs/"]},
    )  # fmt: skip


def collect_outputs(home: Path, eid: str, rid: str) -> dict[str, Any]:
    """Copy the run's outputs/ into the experiment's runs/<run>/outputs/, at most 200 MB; the rest is listed."""
    src = run_dir_for(home, rid) / "outputs"
    dst = folder(home, eid) / "runs" / rid / "outputs"
    kept: list[str] = []
    left: list[str] = []
    total = 0
    if src.is_dir():
        for p in sorted(src.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            size = p.stat().st_size
            rel = p.relative_to(src).as_posix()
            if total + size > MAX_OUTPUTS:
                left.append(rel)
                continue
            t = dst / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, t)
            kept.append(rel)
            total += size
    return {"files": kept, "left": left, "bytes": total}


# ---- journal -------------------------------------------------------------------------------------------
def add_note(
    c: sqlite3.Connection,
    body: str,
    *,
    experiment_id: str | None = None,
    paper_id: int | None = None,
    discussion_id: str | None = None,
    source: dict[str, Any] | None = None,
) -> str:
    """A journal note. One saved from a discussion keeps where it came from (`source`: agent, model,
    discussion title), so it reads "from Skeptic in '…'" (M10)."""
    text = (body or "").strip()
    if not text:
        raise ExperimentError("Write something first.")
    if experiment_id:
        _row(c, experiment_id)
    if (
        paper_id is not None
        and c.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone() is None
    ):
        raise ExperimentError("That paper doesn't exist.", 404)
    jid = _id("je")
    now = _now()
    c.execute(
        "INSERT INTO journal_entries(id, experiment_id, paper_id, kind, body_md, discussion_id, source_json, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            jid,
            experiment_id,
            paper_id,
            "note",
            text[:50_000],
            discussion_id,
            json.dumps(source) if source else None,
            now,
            now,
        ),
    )
    if source is None and discussion_id is None:
        from paperpath.services import research

        research.tick(c, "learned", source="journal", label=f"Journal: {research.short(text)}",
                      link={"to": "entry", "id": jid})  # fmt: skip
    return jid


def add_run_entry(c: sqlite3.Connection, experiment_id: str, run_id: str) -> None:
    """One entry per finished run (any way it ended); a second call for the same run is a no-op."""
    now = _now()
    c.execute(
        "INSERT OR IGNORE INTO journal_entries(id, experiment_id, kind, body_md, run_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (_id("je"), experiment_id, "run", "", run_id, now, now),
    )


def edit_entry(c: sqlite3.Connection, jid: str, body: str) -> None:
    r = c.execute("SELECT kind FROM journal_entries WHERE id = ?", (jid,)).fetchone()
    if r is None:
        raise ExperimentError("That entry doesn't exist.", 404)
    if r[0] == "note" and not body.strip():
        raise ExperimentError("A note can't be empty: delete it instead.")
    c.execute(
        "UPDATE journal_entries SET body_md = ?, updated_at = ? WHERE id = ?",
        (body.strip()[:50_000], _now(), jid),
    )
    if body.strip():
        from paperpath.services import research

        e = c.execute(
            "SELECT j.kind, j.source_json, x.title, j.experiment_id FROM journal_entries j "
            "LEFT JOIN experiments x ON x.id = j.experiment_id WHERE j.id = ?",
            (jid,),
        ).fetchone()
        if e[0] in ("run", "session"):  # your note on a run or notebook session: analysing an experiment
            research.tick(c, "experiment", source="journal", label=f"{e[2] or 'Experiment'}: your notes on a run",
                          link={"to": "experiment", "id": e[3]} if e[3] else None)  # fmt: skip
        elif e[0] == "note" and e[1]:  # a saved agent answer you've now edited
            research.tick(c, "learned", source="journal", label=f"Journal: {research.short(body)}",
                          link={"to": "entry", "id": jid})  # fmt: skip


def delete_entry(c: sqlite3.Connection, jid: str) -> None:
    r = c.execute("SELECT kind FROM journal_entries WHERE id = ?", (jid,)).fetchone()
    if r is None:
        raise ExperimentError("That entry doesn't exist.", 404)
    if r[0] in ("run", "session"):
        raise ExperimentError("A run's entry stays; clear its note instead.", 409)
    c.execute("DELETE FROM journal_entries WHERE id = ?", (jid,))


def _log_tail(home: Path, log_path: str | None, n: int = 8) -> list[str]:
    p = Path(log_path or "")
    if not p.is_file() or not p.resolve().is_relative_to((home / "runs").resolve()):
        return []
    return p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]


def entries(
    c: sqlite3.Connection,
    home: Path,
    *,
    experiment_id: str | None = None,
    kind: str | None = None,
    paper_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    item_id: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Newest first; run facts read live. Entries of removed experiments are hidden; findings are merged in
    (kind 'finding', with `finding`) and stay even when their experiment is removed (M11). `since` / `until`
    are ISO dates, both inclusive (a journal range, M10). By question (`item_id`): its findings only."""
    if kind is not None and kind not in KINDS:
        raise ExperimentError("Show notes, runs, notebook sessions or findings.")
    from paperpath.services import findings as fsvc

    found: list[dict[str, Any]] = []
    if kind in (None, "finding"):
        found = [
            {"id": f["id"], "kind": "finding", "body": f["body"], "created_at": f["created_at"],
             "updated_at": f["updated_at"], "experiment": f["experiment"], "paper": f["paper"], "run": None,
             "discussion_id": None, "source": None, "session": None, "finding": f}
            for f in fsvc.listing(c, experiment_id=experiment_id, item_id=item_id, paper_id=paper_id,
                                  since=since, until=until, limit=limit)
        ]  # fmt: skip
    if kind == "finding" or item_id is not None:
        return found
    where = ["(e.id IS NULL OR e.deleted_at IS NULL)"]
    args: list[Any] = []
    if since:
        where.append("j.created_at >= ?")
        args.append(since[:10])
    if until:
        where.append("j.created_at < date(?, '+1 day')")
        args.append(until[:10])
    if experiment_id:
        where.append("j.experiment_id = ?")
        args.append(experiment_id)
    if kind:
        where.append("j.kind = ?")
        args.append(kind)
    if paper_id is not None:
        where.append(
            "(j.paper_id = ? OR j.experiment_id IN (SELECT experiment_id FROM experiment_papers WHERE paper_id = ?))"
        )
        args += [paper_id, paper_id]
    rows = c.execute(
        "SELECT j.id, j.kind, j.body_md, j.created_at, j.updated_at, j.experiment_id, e.title, j.paper_id, p.title, "
        "r.id, r.status, r.started_at, r.ended_at, r.cost_actual, r.result_json, r.log_path, rn.name, rn.kind, "
        "j.discussion_id, j.source_json, j.session_id, ns.notebook, ns.started_at, ns.ended_at, ns.end_reason, ns.kind, "
        "ns.cost_actual, "
        "(SELECT COUNT(*) FROM notebook_requests q WHERE q.session_id = j.session_id AND q.state IN ('ok','error') AND q.cell_id != 'pp:install'), "
        "(SELECT COUNT(*) FROM notebook_requests q WHERE q.session_id = j.session_id AND q.state = 'error' AND q.cell_id != 'pp:install'), "
        "(SELECT name FROM runners WHERE id = ns.runner_id), ns.ref_json "
        "FROM journal_entries j LEFT JOIN notebook_sessions ns ON ns.id = j.session_id LEFT JOIN experiments e ON e.id = j.experiment_id LEFT JOIN papers p ON p.id = j.paper_id "
        "LEFT JOIN impl_runs r ON r.id = j.run_id LEFT JOIN runners rn ON rn.id = r.runner_id "
        f"WHERE {' AND '.join(where)} ORDER BY j.created_at DESC, j.rowid DESC LIMIT ?",
        (*args, max(1, min(1000, limit))),
    ).fetchall()
    out: list[Any] = []
    for r in rows:
        run = None
        if r[9]:
            res = json.loads(r[14]) if r[14] else {}
            run = {"id": r[9], "status": r[10], "started_at": r[11], "ended_at": r[12], "cost": r[13],
                   "seconds": res.get("seconds"), "error": res.get("error"), "runner": r[16], "runner_kind": r[17],
                   "log_tail": _log_tail(home, r[15]), **fsvc.run_result(r[14])}  # fmt: skip
        out.append({"id": r[0], "kind": r[1], "body": r[2], "created_at": r[3], "updated_at": r[4],
                    "experiment": {"id": r[5], "title": r[6]} if r[5] else None,
                    "paper": {"id": r[7], "title": r[8]} if r[7] else None, "run": run,
                    "discussion_id": r[18], "source": json.loads(r[19]) if r[19] else None,
                    "session": {"id": r[20], "notebook": r[21], "started_at": r[22], "ended_at": r[23],
                                "end_reason": r[24], "runner_kind": r[25], "cost": r[26], "cells": r[27],
                                "errors": r[28], "runner": r[29],
                                # a host's session: what outputs/ held once back at its end (None: it couldn't);
                                # a pod's: its machine ("RTX A4000")
                                **{("machine" if k == "gpu" else k): v
                                   for k, v in (json.loads(r[30]) if r[30] else {}).items() if k in ("pulled", "gpu")}}
                    if r[20] else None, "finding": None})  # fmt: skip
    if not found:
        return out
    merged = sorted(out + found, key=lambda x: x["created_at"], reverse=True)
    return merged[: max(1, min(1000, limit))]


def runs(c: sqlite3.Connection, eid: str) -> list[dict[str, Any]]:
    from paperpath.services import findings as fsvc

    return [
        {
            "id": r[0],
            "status": r[1],
            "created_at": r[2],
            "ended_at": r[3],
            "cost": r[4],
            "runner": r[5],
            "runner_kind": r[6],
            "seconds": (json.loads(r[7]) if r[7] else {}).get("seconds"),
            **fsvc.run_result(r[7]),  # M11-3: what the run's outputs/metrics.json reported
        }
        for r in c.execute(
            "SELECT r.id, r.status, r.created_at, r.ended_at, r.cost_actual, rn.name, rn.kind, r.result_json "
            "FROM impl_runs r LEFT JOIN runners rn ON rn.id = r.runner_id WHERE r.experiment_id = ? "
            "ORDER BY r.created_at DESC, r.rowid DESC LIMIT 50",
            (eid,),
        )
    ]


def export_md(c: sqlite3.Connection, home: Path, eid: str) -> str:
    e = get(c, home, eid)
    lines = [f"# {e['title']}", ""]
    if e["hypothesis"]:
        lines += [f"**Hypothesis.** {e['hypothesis']}", ""]
    lines += [f"Status: {e['status']} · Command: `{e['command']}`", ""]
    if e["papers"]:
        lines += [
            "**Papers:** "
            + "; ".join(f"{p['title']} ({p['year']})" if p["year"] else p["title"] for p in e["papers"]),
            "",
        ]
    if e["items"]:
        lines += ["## Questions under test", ""]
        for it in e["items"]:
            lines += [f"- {it['text']} ({it['stage']})"]
        lines += [""]
    lines += ["## Journal", ""]
    for x in reversed(entries(c, home, experiment_id=eid, limit=1000)):
        when = x["created_at"][:16].replace("T", " ")
        if x["kind"] == "run" and x["run"]:
            r = x["run"]
            facts = [r["status"], r["runner"] or "?"]
            if r["seconds"] is not None:
                facts.append(f"{r['seconds']:.0f} s")
            if r["cost"]:
                facts.append(f"${r['cost']:.2f}")
            lines += [f"### {when} · run {r['id']} ({', '.join(facts)})", ""]
            if r["log_tail"]:
                lines += ["```", *r["log_tail"], "```", ""]
        elif x["kind"] == "finding":
            f = x["finding"]
            answers = ", answers it" if f["answers"] else ""
            lines += [f"### {when} · finding: {f['verdict']}{answers}", "", f"> {f['item']['text']}", ""]
            if f["metrics"]:
                lines += ["Cites: " + ", ".join(f"{k} = {v}" for k, v in f["metrics"].items()), ""]
        elif x["source"]:
            src = x["source"]
            who = f"from {src.get('agent')}" if src.get("agent") else "summary"
            lines += [f"### {when} · note ({who} in “{src.get('discussion', 'a discussion')}”)", ""]
        else:
            lines += [f"### {when} · note", ""]
        if x["body"]:
            lines += [x["body"], ""]
    return "\n".join(lines).rstrip() + "\n"


def env_hashes_in_use(c: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in c.execute(
            "SELECT env_hash FROM experiments WHERE env_hash IS NOT NULL AND deleted_at IS NULL "
            "UNION SELECT s.env_hash FROM notebook_sessions s JOIN experiments e ON e.id = s.experiment_id "
            "WHERE e.deleted_at IS NULL"  # notebook envs (M9b): kept while the experiment is
        )
    }
