"""Implementation exercises (PLAN §8, docs/phases/M5.md).

One exercise per path node, one workspace (files on disk) per exercise, up to three levels authored on
demand. A level's life: authoring → (needs_env → needs_data →) validating → ready | failed. Validation runs
the hidden tests against the model's solution (must pass) and the untouched skeleton (must fail); a failure
goes back to the author as feedback, up to MAX_ATTEMPTS drafts.

Env installs and your runs are long, so they run as tasks owned by `Manager` (not the single-lane job
queue); authoring is a job. Implementation never gates the path.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from paperpath.agents.deps import ExerciseCtx, ImplDeps, Input, PaperCtx, PathCtx
from paperpath.jobs import queue
from paperpath.runners import datasets as ds
from paperpath.runners import envs, proc, workspace
from paperpath.runners.base import EXPERIMENT_KINDS, Owner, RunSpec
from paperpath.services import milestones, streak, volumes

log = logging.getLogger(__name__)

LEVEL_NAMES = {1: "components", 2: "assemble", 3: "train on a subset"}
LEVEL_TITLES = {1: "Components", 2: "Assemble", 3: "Train on a subset"}
TIMEOUTS = {1: 60, 2: 300, 3: 600}
MAX_TIMEOUT = 7200
MAX_ATTEMPTS = 3
MAX_HINTS = 3
VALIDATE_TIMEOUT = {1: 120, 2: 300, 3: 900}
RunAgent = Callable[[str, Any], Awaitable[Any]]


class ImplError(Exception):
    def __init__(self, msg: str, status: int = 409) -> None:
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return queue.now()


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _j(v: str | None, default: Any = None) -> Any:
    return json.loads(v) if v else default


# ---- exercises, workspaces, levels -----------------------------------------------------------------
def node_info(c: sqlite3.Connection, node_id: str) -> dict[str, Any]:
    r = c.execute(
        "SELECT n.id, n.path_id, n.paper_id, n.implementability, n.status, p.title, pa.title "
        "FROM path_nodes n JOIN papers p ON p.id = n.paper_id JOIN paths pa ON pa.id = n.path_id WHERE n.id = ?",
        (node_id,),
    ).fetchone()
    if r is None:
        raise ImplError("That paper isn't on a path.", 404)
    return dict(
        zip(
            ("id", "path_id", "paper_id", "implementability", "status", "title", "path_title"), r, strict=True
        )
    )


def levels_for(impl: str | None) -> list[int]:
    return {"full": [1, 2, 3], "partial": [1, 2]}.get(impl or "", [])


def ensure_exercise(c: sqlite3.Connection, home: Path, node_id: str) -> tuple[str, str]:
    """(exercise id, workspace id) for a node, created on first use."""
    n = node_info(c, node_id)
    if not levels_for(n["implementability"]):
        raise ImplError("This paper has nothing to implement on its own.", 409)
    r = c.execute("SELECT id FROM impl_exercises WHERE path_node_id = ?", (node_id,)).fetchone()
    if r:
        ex_id = r[0]
    else:
        ex_id = _id("ex")
        c.execute(
            "INSERT INTO impl_exercises(id, path_node_id, paper_id, levels_json, created_at) VALUES (?,?,?,?,?)",
            (ex_id, node_id, n["paper_id"], json.dumps(levels_for(n["implementability"])), _now()),
        )
    w = c.execute("SELECT id FROM impl_workspaces WHERE exercise_id = ?", (ex_id,)).fetchone()
    if w:
        return ex_id, w[0]
    ws_id = _id("ws")
    d = workspace.workspace_dir(home, ws_id)
    d.mkdir(parents=True, exist_ok=True)
    c.execute(
        "INSERT INTO impl_workspaces(id, exercise_id, dir_path, level_status_json, updated_at) VALUES (?,?,?,?,?)",
        (ws_id, ex_id, str(d), "{}", _now()),
    )
    return ex_id, ws_id


LEVEL_COLS = (
    "id", "exercise_id", "level", "status", "title", "spec_md", "checklist_json", "from_paper", "files_json",
    "tests_json", "solution_json", "requirements_json", "env_hash", "threshold_json", "dataset_json", "attempts",
    "error", "job_id", "passed_at", "assisted", "solution_seen", "points_awarded", "timeout_s", "subset_id",
    "created_at",
)  # fmt: skip


def level_row(c: sqlite3.Connection, level_id: str) -> dict[str, Any]:
    r = c.execute(f"SELECT {', '.join(LEVEL_COLS)} FROM impl_levels WHERE id = ?", (level_id,)).fetchone()
    if r is None:
        raise ImplError("That exercise level doesn't exist.", 404)
    return dict(zip(LEVEL_COLS, r, strict=True))


def _ctx(c: sqlite3.Connection, level_id: str) -> dict[str, Any]:
    """The level plus its exercise, workspace and node."""
    lv = level_row(c, level_id)
    ex = c.execute(
        "SELECT path_node_id, paper_id FROM impl_exercises WHERE id = ?", (lv["exercise_id"],)
    ).fetchone()
    ws = c.execute(
        "SELECT id, dir_path FROM impl_workspaces WHERE exercise_id = ?", (lv["exercise_id"],)
    ).fetchone()
    lv.update(node_id=ex[0], paper_id=ex[1], workspace_id=ws[0], ws_dir=Path(ws[1]))
    return lv


def open_level(c: sqlite3.Connection, home: Path, node_id: str, level: int) -> tuple[str, str | None]:
    """The level's id, and a job id when authoring had to start. Opening an earlier-authored level is free."""
    ex_id, _ws = ensure_exercise(c, home, node_id)
    n = node_info(c, node_id)
    from paperpath.services import reproduce

    reproduce.activate(c, int(n["paper_id"]))  # opening a guided level sets the Reproduce goal (M16)
    if level not in levels_for(n["implementability"]):
        raise ImplError(f"Level {level} doesn't apply to this paper.", 409)
    r = c.execute(
        "SELECT id, status FROM impl_levels WHERE exercise_id = ? AND level = ?", (ex_id, level)
    ).fetchone()
    if r:
        return r[0], None
    if level > 1:
        prev = c.execute(
            "SELECT status FROM impl_levels WHERE exercise_id = ? AND level = ?", (ex_id, level - 1)
        ).fetchone()
        if prev is None or prev[0] != "ready":
            raise ImplError(f"Level {level} builds on level {level - 1}: open that one first.", 409)
    lid = _id("lvl")
    jid = queue.enqueue(c, "impl_author", {"level_id": lid})
    c.execute(
        "INSERT INTO impl_levels(id, exercise_id, level, status, attempts, job_id, timeout_s, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (lid, ex_id, level, "authoring", 0, jid, TIMEOUTS[level], _now()),
    )
    return lid, jid


def retry_level(c: sqlite3.Connection, level_id: str) -> str:
    lv = level_row(c, level_id)
    if lv["status"] not in ("failed",):
        raise ImplError("Only a level whose authoring failed can be retried.", 409)
    jid = queue.enqueue(c, "impl_author", {"level_id": level_id})
    c.execute(
        "UPDATE impl_levels SET status = 'authoring', attempts = 0, error = NULL, job_id = ?, files_json = NULL "
        "WHERE id = ?",
        (jid, level_id),
    )
    return jid


# ---- authoring with validation ---------------------------------------------------------------------
def _files(items: list[Any]) -> dict[str, str]:
    out = {}
    for f in items:
        path, content = (f.path, f.content) if hasattr(f, "path") else (f["path"], f["content"])
        out[workspace.safe_rel(path, allow_tests=True)] = content
    return out


def _tests(items: list[Any]) -> dict[str, str]:
    out = {}
    for rel, text in _files(items).items():
        if not rel.startswith("tests/"):
            rel = "tests/" + rel.rsplit("/", 1)[-1]
        out[workspace.safe_rel(rel, allow_tests=True)] = text
    return out


def _previous_files(c: sqlite3.Connection, ex_id: str, level: int, which: str) -> dict[str, str]:
    """Earlier levels' files: their solutions (for validation) or their skeletons."""
    out: dict[str, str] = {}
    for (blob,) in c.execute(
        f"SELECT {which} FROM impl_levels WHERE exercise_id = ? AND level < ? AND status = 'ready' ORDER BY level",
        (ex_id, level),
    ):
        out.update(_j(blob, {}))
    return out


def save_draft(c: sqlite3.Connection, level_id: str, d: Any) -> None:
    files, tests, sol = _files(d.files), _tests(d.tests), _files(d.solution)
    for rel in files:
        if rel.startswith("tests/"):
            raise ImplError("The model put a skeleton file in tests/.", 502)
    missing = set(files) - set(sol)
    if missing:
        raise ImplError(f"The model's solution is missing {sorted(missing)[0]}.", 502)
    reqs = envs.normalise(d.requirements)
    dataset = d.dataset.model_dump() if d.dataset else None
    c.execute(
        "UPDATE impl_levels SET title = ?, spec_md = ?, checklist_json = ?, from_paper = ?, files_json = ?, "
        "tests_json = ?, solution_json = ?, requirements_json = ?, env_hash = ?, threshold_json = ?, dataset_json = ? "
        "WHERE id = ?",
        (
            d.title.strip()[:120], d.spec_md, json.dumps(d.checklist),
            json.dumps({"text": d.from_paper, "page": d.from_page}) if d.from_paper else None,
            json.dumps(files), json.dumps(tests), json.dumps({k: v for k, v in sol.items() if k in files}),
            json.dumps(reqs), envs.env_hash(reqs), json.dumps({"text": d.threshold}) if d.threshold else None,
            json.dumps(dataset) if dataset else None, level_id,
        ),
    )  # fmt: skip
    ensure_env_row(c, envs.env_hash(reqs), reqs)


def ensure_env_row(c: sqlite3.Connection, h: str, reqs: list[str]) -> None:
    if not c.execute("SELECT 1 FROM impl_envs WHERE hash = ?", (h,)).fetchone():
        c.execute(
            "INSERT INTO impl_envs(hash, path, packages_json, status, created_at) VALUES (?,?,?,?,?)",
            (h, f"envs/{h}", json.dumps(reqs), "pending", _now()),
        )


def env_state(c: sqlite3.Connection, home: Path, h: str | None) -> dict[str, Any] | None:
    if not h:
        return None
    r = c.execute(
        "SELECT hash, packages_json, status, size_bytes, error, used_at FROM impl_envs WHERE hash = ?", (h,)
    ).fetchone()
    if r is None:
        return None
    reqs = _j(r[1], [])
    status = r[2]
    if status == "ready" and not envs.python_of(envs.env_dir(home, h)).exists():
        status = "pending"  # removed from disk behind our back
    return {
        "hash": r[0],
        "packages": envs.review(reqs),
        "status": status,
        "size_bytes": r[3],
        "error": r[4],
        "used_at": r[5],
    }


def summarise_report(rep: dict[str, Any] | None, limit: int = 3500) -> str:
    """Failing tests as text for the author's retry or a hint."""
    if not rep:
        return ""
    out = []
    for t in rep.get("tests", []):
        if t["outcome"] in ("failed", "error"):
            out.append(
                f"{t['id']} {t['outcome'].upper()}: {t.get('message', '')}\n{t.get('detail', '')[-600:]}"
            )
    return "\n\n".join(out)[:limit]


class ValidationFailed(Exception):
    pass


async def validate(
    db: Any, home: Path, level_id: str, mgr: Manager | None, on_line: Callable[[str], Any] | None = None
) -> None:
    """Tests against the solution (all pass) and the skeleton (some fail). ValidationFailed with feedback."""
    with db.read() as c:
        lv = _ctx(c, level_id)
        # earlier levels count as solved here, so only this level's TODOs decide pass or fail
        prev = _previous_files(c, lv["exercise_id"], lv["level"], "solution_json")
        spec = dataset_spec(c, home, lv)
    tests = _j(lv["tests_json"], {})
    sol = {**prev, **_j(lv["solution_json"], {})}
    skel = {**prev, **_j(lv["files_json"], {})}
    timeout = VALIDATE_TIMEOUT[lv["level"]]
    r1, rep1 = await run_pytest(
        db, home, lv, sol, tests, kind="validate", timeout_s=timeout, dataset=spec, mgr=mgr, on_line=on_line
    )
    tests_run = rep1.get("tests", []) if rep1 else []
    if r1 is None or not rep1 or not tests_run:
        raise ValidationFailed(
            "No tests ran against your solution (a collection or import error):\n" + summarise_report(rep1)
        )
    if r1.timed_out:
        raise ValidationFailed(
            f"Against your solution the tests took longer than {timeout} s; make them faster."
        )
    bad = [t for t in tests_run if t["outcome"] != "passed"]
    if bad or r1.returncode != 0:
        raise ValidationFailed(
            "These tests FAIL against your own solution, so either the test or the solution is wrong:\n\n"
            + summarise_report(rep1)
        )
    r2, rep2 = await run_pytest(
        db, home, lv, skel, tests, kind="validate", timeout_s=timeout, dataset=spec, mgr=mgr, on_line=on_line
    )
    if (
        r2 is not None
        and r2.returncode == 0
        and rep2
        and all(t["outcome"] == "passed" for t in rep2.get("tests", []))
    ):
        raise ValidationFailed(
            "Every test PASSES against the untouched skeleton, so the tests check nothing the learner writes. "
            "Make the tests exercise the TODOs."
        )


async def author(
    db: Any, home: Path, level_id: str, run_agent: RunAgent, mgr: Manager | None, bus: Any = None
) -> str:
    """The impl_author job body. Returns the final status."""

    def publish(status: str) -> None:
        if bus is not None:
            bus.publish("impl.changed", level_id=level_id, status=status)

    feedback = ""
    while True:
        with db.read() as c:
            lv = _ctx(c, level_id)
        if lv["files_json"] is None:
            if lv["attempts"] >= MAX_ATTEMPTS:
                return await _fail(db, level_id, feedback, publish)
            deps = await _author_deps(db, lv, feedback)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_levels SET attempts = attempts + 1, status = 'authoring' WHERE id = ?",
                    (level_id,),
                )
            try:
                draft = await run_agent("impl_author", deps)
                async with db.write() as c:
                    save_draft(c, level_id, draft)
            except (ImplError, workspace.PathRefused, ValueError) as e:
                feedback = f"Your output was rejected before running: {e}"
                continue
            publish("authoring")
        with db.read() as c:
            lv = _ctx(c, level_id)
            env = env_state(c, home, lv["env_hash"])
        if env is None or env["status"] != "ready":
            async with db.write() as c:
                c.execute("UPDATE impl_levels SET status = 'needs_env' WHERE id = ?", (level_id,))
            publish("needs_env")
            return "needs_env"
        with db.read() as c:
            spec = dataset_spec(c, home, lv)
        if lv["level"] == 3 and _j(lv["dataset_json"]) and spec is None:
            async with db.write() as c:
                if not auto_subset(c, home, lv):
                    c.execute("UPDATE impl_levels SET status = 'needs_data' WHERE id = ?", (level_id,))
                    publish("needs_data")
                    return "needs_data"
        async with db.write() as c:
            c.execute("UPDATE impl_levels SET status = 'validating' WHERE id = ?", (level_id,))
        publish("validating")
        try:
            await validate(db, home, level_id, mgr)
        except ValidationFailed as e:
            feedback = str(e)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_levels SET files_json = NULL, error = ? WHERE id = ?",
                    (feedback[:2000], level_id),
                )
            continue
        async with db.write() as c:
            lv = _ctx(c, level_id)
            root = lv["ws_dir"]
            for rel, text in _j(lv["files_json"], {}).items():
                if not (root / rel).exists():  # never overwrite your work
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text(text)
            c.execute("UPDATE impl_levels SET status = 'ready', error = NULL WHERE id = ?", (level_id,))
        publish("ready")
        return "ready"


async def _fail(db: Any, level_id: str, feedback: str, publish: Callable[[str], None]) -> str:
    msg = (
        f"The model couldn't write tests that pass on its own solution and fail on the skeleton in {MAX_ATTEMPTS} "
        "tries. Retry, or route the Implementation role to a stronger model in Preferences."
    )
    async with db.write() as c:
        c.execute(
            "UPDATE impl_levels SET status = 'failed', error = ? WHERE id = ?",
            (msg + ("\n\n" + feedback[:1500] if feedback else ""), level_id),
        )
    publish("failed")
    return "failed"


async def _author_deps(db: Any, lv: dict[str, Any], feedback: str) -> ImplDeps:
    from paperpath.services import quiz as qsvc

    with db.read() as c:
        n = node_info(c, lv["node_id"])
        try:
            pages = qsvc._pages_for(c, n["paper_id"])
        except qsvc.QuizError as e:
            raise ImplError(str(e).replace("a quiz", "an exercise"), 409) from e
        concepts = [
            r[0]
            for r in c.execute(
                "SELECT DISTINCT k.name FROM paper_concepts pc JOIN concepts k ON k.id = pc.concept_id "
                "WHERE pc.paper_id = ? ORDER BY k.name LIMIT 20",
                (n["paper_id"],),
            )
        ]
        previous = [
            {"path": k, "content": v}
            for k, v in _previous_files(c, lv["exercise_id"], lv["level"], "solution_json").items()
        ]
    return ImplDeps(
        paper=PaperCtx(paper_id=n["paper_id"], title=n["title"] or ""),
        path=PathCtx(title=n["path_title"] or ""),
        exercise=ExerciseCtx(level=lv["level"], level_name=LEVEL_NAMES[lv["level"]]),
        input=Input.model_validate(
            {"pages": pages, "concepts": concepts, "previous": previous, "feedback": feedback}
        ),
    )


# ---- datasets ---------------------------------------------------------------------------------------
def dataset_entry(lv: dict[str, Any]) -> ds.Entry | None:
    d = _j(lv.get("dataset_json"))
    return ds.find(d["name"]) or ds.find(d.get("adapter", "")) if d else None


def dataset_row(
    c: sqlite3.Connection, home: Path, e: ds.Entry, *, create: bool = True
) -> dict[str, Any] | None:
    r = c.execute(
        "SELECT id, path, size_bytes FROM datasets WHERE name = ? AND version = ?", (e.name, e.version)
    ).fetchone()
    if r:
        return {"id": r[0], "path": r[1], "size_bytes": r[2]}
    if not create:
        return None
    did = _id("ds")
    root = ds.dataset_root(home, e)
    c.execute(
        "INSERT INTO datasets(id, name, adapter, version, spec_json, path, size_bytes, license_note, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (did, e.name, e.adapter, e.version, json.dumps({"ident": e.ident, "downloaded": e.adapter == "synthetic"}),
         str(root), e.size_bytes, e.licence, _now()),
    )  # fmt: skip
    return {"id": did, "path": str(root), "size_bytes": e.size_bytes}


def dataset_downloaded(c: sqlite3.Connection, dataset_id: str) -> bool:
    r = c.execute("SELECT spec_json FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
    return bool(r and _j(r[0], {}).get("downloaded"))


def dataset_spec(c: sqlite3.Connection, home: Path, lv: dict[str, Any]) -> dict[str, Any] | None:
    """The PP_DATASET contents for this level's chosen subset, or None."""
    if not lv.get("subset_id"):
        return None
    r = c.execute(
        "SELECT s.spec_json, s.index_path, d.name, d.path FROM dataset_subsets s JOIN datasets d ON d.id = s.dataset_id WHERE s.id = ?",
        (lv["subset_id"],),
    ).fetchone()
    if r is None or not Path(r[1]).exists():
        return None
    e = ds.find(r[2])
    if e is None:
        return None
    sp = _j(r[0], {})
    p = ds.SubsetParams(
        str(sp.get("split", "train")),
        int(sp.get("n", 0)),
        tuple(sp.get("classes") or ()),
        int(sp.get("seed", 0)),
    )
    return ds.run_spec(e, Path(r[3]), Path(r[1]), p)


def auto_subset(c: sqlite3.Connection, home: Path, lv: dict[str, Any]) -> bool:
    """The synthetic set needs no choices: make its default subset so validation can run."""
    e = dataset_entry(lv)
    if e is None or e.adapter != "synthetic":
        return False
    d = _j(lv["dataset_json"], {})
    p = ds.clamp(e, ds.SubsetParams(n=int(d.get("suggested_samples") or 400)))
    sid = make_subset_sync(c, home, e, p)
    c.execute("UPDATE impl_levels SET subset_id = ? WHERE id = ?", (sid, lv["id"]))
    lv["subset_id"] = sid
    return True


def _subset_row(c: sqlite3.Connection, home: Path, e: ds.Entry, p: ds.SubsetParams) -> tuple[str, Path, bool]:
    drow = dataset_row(c, home, e)
    assert drow is not None
    index = Path(drow["path"]) / "subsets" / f"{p.key()}.json"
    r = c.execute(
        "SELECT id FROM dataset_subsets WHERE dataset_id = ? AND index_path = ?", (drow["id"], str(index))
    ).fetchone()
    if r:
        return r[0], index, index.exists()
    sid = _id("sub")
    c.execute(
        "INSERT INTO dataset_subsets(id, dataset_id, spec_json, index_path, n_samples, created_at) VALUES (?,?,?,?,?,?)",
        (
            sid,
            drow["id"],
            json.dumps({"split": p.split, "n": p.n, "classes": list(p.classes), "seed": p.seed}),
            str(index),
            p.n,
            _now(),
        ),
    )
    return sid, index, False


def make_subset_sync(c: sqlite3.Connection, home: Path, e: ds.Entry, p: ds.SubsetParams) -> str:
    """Synthetic only: the index is computed in-process (numpy) with the same code the env runs."""
    sid, index, exists = _subset_row(c, home, e, p)
    if not exists:
        ns: dict[str, Any] = {}
        exec(
            compile(ds.ADAPTERS_SOURCE, "paperpath_adapters", "exec"), ns
        )  # our own source, not model output
        spec = ds.run_spec(e, index.parent.parent, index, p)
        idx = ns["make_index"](spec, p.split, p.n, list(p.classes), p.seed)
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_text(json.dumps({"indices": idx, "split": p.split, "seed": p.seed}))
    return sid


# ---- runs -------------------------------------------------------------------------------------------
RUN_COLS = ("id", "workspace_id", "level", "status", "cmd_json", "log_path", "tb_logdir", "result_json", "created_at",
            "started_at", "ended_at", "level_id", "kind", "runner_id", "cost_estimate", "cost_actual", "budget_cap",
            "price_per_hr", "deadman_deadline", "remote_ref_json", "experiment_id")  # fmt: skip


def run_row(c: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    r = c.execute(f"SELECT {', '.join(RUN_COLS)} FROM impl_runs WHERE id = ?", (run_id,)).fetchone()
    if r is None:
        raise ImplError("That run doesn't exist.", 404)
    d: dict[str, Any] = dict(zip(RUN_COLS, r, strict=True))
    d["result"] = _j(d.pop("result_json"), None)
    d["cmd"] = _j(d.pop("cmd_json"), None)
    ref = _j(d.pop("remote_ref_json"), {}) or {}
    t = ref.get("target") or {}
    # where it runs, without paths or keys
    d["remote"] = {"kind": ref.get("kind"), "host": t.get("host"), "pod_id": ref.get("pod_id"), "gpu": ref.get("gpu"),
                   "machine": ref.get("machine"), "machine_name": ref.get("machine_name") or ref.get("gpu"),
                   "terminated": bool(ref.get("terminated"))} if ref else None  # the run's own machine (Fable 4)  # fmt: skip
    return d


PYTEST = ["-m", "pytest", "-p", "_pp_report", "-p", "no:cacheprovider", "-q", "--color=no", "-rN", "tests"]


def level_spec(c: sqlite3.Connection, home: Path, level_id: str, kind: str, rid: str) -> RunSpec:
    """An exercise level's run, independent of where it runs (docs/phases/M9a.md §9.1)."""
    lv = _ctx(c, level_id)
    dataset = dataset_spec(c, home, lv)
    if lv["level"] == 3 and dataset is None:
        raise ImplError("Pick a dataset subset first (the Dataset button).")
    files = {
        rel: workspace.read_file(lv["ws_dir"], rel)
        for rel in workspace.list_files(lv["ws_dir"])
        if not rel.startswith("tests/")
    }
    tests = _j(lv["tests_json"], {}) if kind == "tests" else {}
    env = {"PP_REPORT": "{run}/report.json", "TB_LOGDIR": "{run}/tb", "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg"}  # fmt: skip
    if dataset:
        env["PP_DATASET"] = "{run}/dataset.json"
    pk = c.execute("SELECT packages_json FROM impl_envs WHERE hash = ?", (lv["env_hash"],)).fetchone()
    reqs = _j(pk[0] if pk else None, []) or _j(lv["requirements_json"], [])
    return RunSpec(
        run_id=rid, owner=Owner.level(level_id, lv["workspace_id"]), kind=kind,
        materialise=lambda d: workspace.make_run_dir(d, user_files=files, tests=tests),
        cmd=["{python}", *PYTEST] if kind == "tests" else ["{python}", "train.py"], env=env,
        env_hash=lv["env_hash"], requirements=reqs, timeout_s=float(min(MAX_TIMEOUT, lv["timeout_s"] or TIMEOUTS[lv["level"]])),
        dataset=dataset, entry="train.py" if kind == "train" else None,
    )  # fmt: skip


def tb_root(home: Path, ws_id: str) -> Path:
    workspace.workspace_dir(home, ws_id)  # validates the id
    return home / "runs" / "tb" / ws_id


async def run_pytest(
    db: Any,
    home: Path,
    lv: dict[str, Any],
    files: dict[str, str],
    tests: dict[str, str],
    *,
    kind: str,
    timeout_s: float,
    dataset: dict[str, Any] | None,
    mgr: Manager | None,
    run_id: str | None = None,
    on_line: Callable[[str], Any] | None = None,
) -> tuple[proc.ProcResult | None, dict[str, Any] | None]:
    """One pytest run in a fresh run dir. Records an impl_runs row unless one was passed in."""
    h = lv["env_hash"]
    env_path = envs.env_dir(home, h)
    python = envs.python_of(env_path)
    rid = run_id or _id("val" if kind == "validate" else "run")
    rdir = home / "runs" / rid
    workspace.make_run_dir(rdir, user_files=files, tests=tests)
    extra = {"PP_REPORT": str(rdir / "report.json"), "PAPERPATH_DEVICE": await device_for(mgr, python, rdir)}
    if dataset:
        (rdir / "dataset.json").write_text(json.dumps(dataset))
        extra["PP_DATASET"] = str(rdir / "dataset.json")
    cmd = [str(python), *PYTEST]
    if run_id is None:
        async with db.write() as c:
            c.execute(
                "INSERT INTO impl_runs(id, workspace_id, runner_id, level, status, cmd_json, log_path, created_at, started_at, level_id, kind) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rid,
                    lv["workspace_id"],
                    "local",
                    lv["level"],
                    "running",
                    json.dumps(cmd),
                    str(rdir / "log.txt"),
                    _now(),
                    _now(),
                    lv["id"],
                    kind,
                ),
            )
    p = proc.Proc()
    if mgr is not None:
        mgr.procs[rid] = p
    logf = (rdir / "log.txt").open("a", encoding="utf-8")

    def line(s: str) -> Any:
        logf.write(s + "\n")
        return on_line(s) if on_line else None

    try:
        r = await p.run(
            cmd, cwd=rdir, env=proc.scrubbed_env(env_path, extra), timeout_s=timeout_s, on_line=line
        )
    finally:
        logf.close()
        if mgr is not None:
            mgr.procs.pop(rid, None)
    rep = None
    with contextlib.suppress(OSError, ValueError):
        rep = json.loads((rdir / "report.json").read_text())
    if run_id is None:
        await finish_run(db, rid, r, rep)
    return r, rep


async def finish_run(db: Any, rid: str, r: proc.ProcResult, rep: dict[str, Any] | None) -> str:
    status = (
        "cancelled"
        if r.cancelled
        else "timed_out"
        if r.timed_out
        else "succeeded"
        if r.returncode == 0
        else "failed"
    )
    result = {
        "returncode": r.returncode,
        "seconds": round(r.seconds, 2),
        "timed_out": r.timed_out,
        "tests": (rep or {}).get("tests", []),
        "passed": sum(1 for t in (rep or {}).get("tests", []) if t["outcome"] == "passed"),
        "total": len((rep or {}).get("tests", [])),
    }
    async with db.write() as c:
        c.execute(
            "UPDATE impl_runs SET status = ?, result_json = ?, ended_at = ? WHERE id = ?",
            (status, json.dumps(result), _now(), rid),
        )
    return status


async def device_for(mgr: Manager | None, python: Path, cwd: Path) -> str:
    if mgr is not None and str(python) in mgr.devices:
        return mgr.devices[str(python)]
    d = await proc.detect_device(python, cwd)
    if mgr is not None:
        mgr.devices[str(python)] = d
    return d


def award(c: sqlite3.Connection, lv: dict[str, Any], path_id: str | None) -> float:
    """All tests of a level passed: points once (half when you'd seen the solution)."""
    if lv["passed_at"]:
        return 0.0
    assisted = bool(lv["solution_seen"])
    pts = streak.IMPL_POINTS[lv["level"]] * (0.5 if assisted else 1.0)
    got = streak.record(
        c, "impl", pts, f"impl:{lv['id']}", paper_id=lv["paper_id"], path_id=path_id,
        meta={"level": lv["level"], "assisted": assisted},
    )  # fmt: skip
    c.execute(
        "UPDATE impl_levels SET passed_at = ?, assisted = ?, points_awarded = ? WHERE id = ?",
        (_now(), int(assisted), got, lv["id"]),
    )
    return got


def mark_solution_seen(c: sqlite3.Connection, level_id: str) -> dict[str, str]:
    lv = level_row(c, level_id)
    if lv["status"] != "ready":
        raise ImplError("This level isn't ready yet.", 409)
    c.execute(
        "UPDATE impl_levels SET solution_seen = 1, assisted = CASE WHEN passed_at IS NULL THEN 1 ELSE assisted END WHERE id = ?",
        (level_id,),
    )
    sol: dict[str, str] = _j(lv["solution_json"], {})
    return sol


class Manager:
    """Owns the long-running work: env installs and your runs. One run at a time per workspace."""

    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        self.procs: dict[str, proc.Proc] = {}
        self.devices: dict[str, str] = {}
        self._buf: dict[str, list[str]] = {}
        self._flusher: asyncio.Task[None] | None = None
        from paperpath.services.remote_runs import Remote

        self.remote = Remote(self)
        self.closing = False  # set at shutdown: remote runs keep going and are reattached next time

    @property
    def home(self) -> Path:
        return Path(self.rt.settings.home)

    # streaming: lines are batched every 200 ms so a chatty run doesn't flood the event stream
    def _line(self, key: str, field_: str, s: str) -> None:
        self._buf.setdefault(f"{field_}:{key}", []).append(s[:2000])
        if self._flusher is None or self._flusher.done():
            self._flusher = asyncio.create_task(self._flush_soon())

    async def _flush_soon(self) -> None:
        await asyncio.sleep(0.2)
        self._flush_now()

    def _flush_now(self) -> None:
        buf, self._buf = self._buf, {}
        for k, lines in buf.items():
            field_, key = k.split(":", 1)
            self.rt.bus.publish("impl.log", **{field_: key}, lines=lines)

    # ---- envs
    def install(self, h: str) -> None:
        if f"env:{h}" in self.tasks and not self.tasks[f"env:{h}"].done():
            return
        self.tasks[f"env:{h}"] = asyncio.create_task(self._install(h))

    async def _install(self, h: str) -> None:
        db, bus = self.rt.db, self.rt.bus
        with db.read() as c:
            r = c.execute("SELECT packages_json FROM impl_envs WHERE hash = ?", (h,)).fetchone()
        reqs = _j(r[0], []) if r else []
        async with db.write() as c:
            c.execute("UPDATE impl_envs SET status = 'installing', error = NULL WHERE hash = ?", (h,))
        bus.publish("impl.env", hash=h, status="installing")
        p = proc.Proc()
        self.procs[f"env:{h}"] = p
        try:
            env = await envs.install(self.home, h, reqs, on_line=lambda s: self._line(h, "env", s), proc=p)
            size = await asyncio.to_thread(envs.dir_size, env)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_envs SET status = 'ready', size_bytes = ?, used_at = ? WHERE hash = ?",
                    (size, _now(), h),
                )
            bus.publish("impl.env", hash=h, status="ready")
            await self._resume_levels(h)
        except Exception as e:
            msg = str(e) if isinstance(e, envs.InstallError) else f"Install failed: {type(e).__name__}: {e}"
            async with db.write() as c:
                c.execute("UPDATE impl_envs SET status = 'failed', error = ? WHERE hash = ?", (msg[:1000], h))
            bus.publish("impl.env", hash=h, status="failed", error=msg)
        finally:
            self.procs.pop(f"env:{h}", None)

    async def _resume_levels(self, h: str) -> None:
        async with self.rt.db.write() as c:
            ids = [
                r[0]
                for r in c.execute(
                    "SELECT id FROM impl_levels WHERE env_hash = ? AND status = 'needs_env'", (h,)
                )
            ]
            for lid in ids:
                jid = queue.enqueue(c, "impl_author", {"level_id": lid})
                c.execute("UPDATE impl_levels SET status = 'validating', job_id = ? WHERE id = ?", (jid, lid))
        if ids:
            self.rt.worker.notify()
            for lid in ids:
                self.rt.bus.publish("impl.changed", level_id=lid, status="validating")

    def stop_install(self, h: str) -> bool:
        p = self.procs.get(f"env:{h}")
        if p is None:
            return False
        p.cancel()
        return True

    # ---- datasets
    def prepare_subset(self, level_id: str, e: ds.Entry, p: ds.SubsetParams) -> str:
        key = f"data:{level_id}"
        if key in self.tasks and not self.tasks[key].done():
            raise ImplError("A download for this level is already running.", 409)
        self.tasks[key] = asyncio.create_task(self._prepare(level_id, e, p))
        return key

    async def _prepare(self, level_id: str, e: ds.Entry, p: ds.SubsetParams) -> None:
        db, bus = self.rt.db, self.rt.bus
        try:
            async with db.write() as c:
                lv = _ctx(c, level_id)
                sid, index, exists = _subset_row(c, self.home, e, p)
                drow = dataset_row(c, self.home, e)
                assert drow is not None
                downloaded = dataset_downloaded(c, drow["id"])
            if e.adapter == "synthetic":
                async with db.write() as c:
                    make_subset_sync(c, self.home, e, p)
            elif not exists:
                python = envs.python_of(envs.env_dir(self.home, lv["env_hash"]))
                if not python.exists():
                    raise ImplError(
                        "Install this level's Python environment first: the download runs inside it."
                    )
                work = self.home / "runs" / _id("run")
                work.mkdir(parents=True)
                (work / "paperpath_adapters.py").write_text(ds.ADAPTERS_SOURCE)
                spec = ds.run_spec(e, Path(drow["path"]), index, p)
                (work / "spec.json").write_text(json.dumps(spec))
                Path(drow["path"]).mkdir(parents=True, exist_ok=True)
                index.parent.mkdir(parents=True, exist_ok=True)
                for step in (["download"] if not downloaded else []) + ["index"]:
                    bus.publish("impl.data", level_id=level_id, status=step)
                    pr = proc.Proc()
                    self.procs[f"data:{level_id}"] = pr
                    r = await pr.run([str(python), "paperpath_adapters.py", step, "spec.json"], cwd=work,
                                     env=proc.scrubbed_env(python.parent.parent), timeout_s=3600,
                                     on_line=lambda s: self._line(level_id, "data", s))  # fmt: skip
                    if not r.ok:
                        raise ImplError(
                            "Stopped." if r.cancelled else f"The {step} step failed; the console shows why."
                        )
                    if step == "download":
                        async with db.write() as c:
                            c.execute("UPDATE datasets SET spec_json = ? WHERE id = ?",
                                      (json.dumps({"ident": e.ident, "downloaded": True}), drow["id"]))  # fmt: skip
            async with db.write() as c:
                c.execute("UPDATE impl_levels SET subset_id = ? WHERE id = ?", (sid, level_id))
                status = c.execute("SELECT status FROM impl_levels WHERE id = ?", (level_id,)).fetchone()[0]
                if status == "needs_data":
                    jid = queue.enqueue(c, "impl_author", {"level_id": level_id})
                    c.execute(
                        "UPDATE impl_levels SET status = 'validating', job_id = ? WHERE id = ?",
                        (jid, level_id),
                    )
                    self.rt.worker.notify()
            bus.publish("impl.data", level_id=level_id, status="ready", subset_id=sid)
            bus.publish("impl.changed", level_id=level_id, status="subset")
        except Exception as e2:
            msg = str(e2) if isinstance(e2, ImplError) else f"{type(e2).__name__}: {e2}"
            bus.publish("impl.data", level_id=level_id, status="failed", error=msg[:500])
        finally:
            self.procs.pop(f"data:{level_id}", None)

    # ---- your runs
    def busy(self, ws_id: str, c: sqlite3.Connection | None = None) -> bool:
        return self.owner_busy(Owner.level("", ws_id), c)

    def owner_busy(self, owner: Owner, c: sqlite3.Connection | None = None) -> bool:
        """A run task is alive and its row hasn't ended (the task outlives the row by a moment)."""
        t = self.tasks.get(owner.busy_key)
        if t is None or t.done():
            return False
        if c is None:
            return True
        col, val = (
            ("workspace_id", owner.workspace_id) if owner.kind == "level" else ("experiment_id", owner.id)
        )
        return (
            c.execute(
                f"SELECT 1 FROM impl_runs WHERE {col} = ? AND status IN ('queued','provisioning','running') LIMIT 1",
                (val,),
            ).fetchone()
            is not None
        )

    async def owner_finished(
        self, owner: Owner, rid: str, kind: str | None, r: proc.ProcResult | None, rep: dict[str, Any] | None
    ) -> None:
        """The owner's hook when any run ends: a level's passing tests earn its points; an experiment keeps
        the run's outputs and gets a journal entry (docs/phases/M9a.md §9.2)."""
        from paperpath.services import research

        async with self.rt.db.write() as c:  # the research checklist (M10b): built / experiment
            research.run_finished(c, self.home, owner_kind=owner.kind, owner_id=owner.id, run_id=rid)
        if owner.kind == "level" and kind == "tests" and r is not None:
            await self.award_if_passed(owner.id, r, rep)
        elif owner.kind == "experiment":
            from paperpath.services import experiments as exps

            got: dict[str, Any] = {}
            with contextlib.suppress(OSError, ValueError, exps.ExperimentError):
                got = await asyncio.to_thread(exps.collect_outputs, self.home, owner.id, rid)
            from paperpath.services import code_runs

            async with self.rt.db.write() as c:
                exps.add_run_entry(c, owner.id, rid)
                ok = c.execute("SELECT status FROM impl_runs WHERE id = ?", (rid,)).fetchone()
                unlocked = (  # a pass 4 experiment's first counting run (M16)
                    code_runs.newly_counts(c, self.home, owner.id) if ok and ok[0] == "succeeded" else None
                )
                if got.get("left"):
                    c.execute(
                        "UPDATE impl_runs SET result_json = json_set(coalesce(result_json, '{}'), '$.outputs_left', json(?)) WHERE id = ?",
                        (json.dumps(got["left"][:50]), rid),
                    )
            # M11-3: a separate, guarded step after the entry is saved: the run's metrics, succeeded runs only
            with contextlib.suppress(Exception):
                await self._record_metrics(owner.id, rid)
            self.rt.bus.publish("journal.changed", experiment_id=owner.id, run_id=rid)
            if unlocked is not None:
                self.rt.bus.publish("passes.changed", paper_id=unlocked)

    async def _record_metrics(self, exp_id: str, rid: str) -> None:
        from paperpath.services import experiments as exps
        from paperpath.services import findings

        async with self.rt.db.write() as c:
            row = c.execute("SELECT status FROM impl_runs WHERE id = ?", (rid,)).fetchone()
            if row is not None and row[0] == "succeeded":
                findings.record_run_metrics(c, exps.folder(self.home, exp_id) / "runs" / rid / "outputs", rid)

    async def start_experiment_run(
        self, exp_id: str, confirm: dict[str, Any] | None = None, continue_from: dict[str, Any] | None = None
    ) -> str:
        """Run an experiment's command on its runner: this Mac, an SSH host, or Modal (after you confirm
        the cost). Its volumes are attached in the same transaction; `continue_from` {volume_id, version}
        attaches that version read-write with PP_RESUME_FROM set (M9c-1 §c.5)."""
        from paperpath.services import experiments as exps
        from paperpath.services import remote_runs, volumes

        db = self.rt.db
        owner = Owner.experiment(exp_id)
        async with db.write() as c:
            e = exps.get(c, self.home, exp_id)
            if self.owner_busy(owner, c) or e["live_run"]:
                raise ImplError("A run is already going for this experiment: stop it first.", 409)
            exps.parse_command(e["command"])
            reqs, _ = exps.requirements(self.home, exp_id)
            h = envs.env_hash(reqs)
            ensure_env_row(c, h, reqs)
            default = c.execute("SELECT id FROM runners WHERE is_default = 1 AND is_archived = 0").fetchone()
            runner = remote_runs.runner_row(c, e["runner_id"] or (default[0] if default else "local"))
            if runner["kind"] not in EXPERIMENT_KINDS or runner["is_archived"]:
                runner = remote_runs.runner_row(c, "local")
            be = self.remote.backend(runner["kind"])
            if be.paid and not confirm:
                raise ImplError(f"A {runner['name']} run needs your confirmation of its cost first.", 409)
            if not be.detached:
                env = env_state(c, self.home, h)
                if env is None or env["status"] != "ready":
                    raise ImplError("Install this experiment's Python environment first.", 409)
            rid = _id("run")
            c.execute(
                "INSERT INTO impl_runs(id, workspace_id, experiment_id, runner_id, status, log_path, created_at, kind) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (rid, None, exp_id, runner["id"], "queued", str(self.home / "runs" / rid / "log.txt"), _now(), "command"),
            )  # fmt: skip
            if be.paid:  # the confirmed machine, saved and held against the cap from now (§9.10.7 1, 3, 12)
                confirm = remote_runs.admit(c, owner, runner, rid, confirm or {})
            try:
                atts = volumes.attach(c, self.home, run_id=rid, eid=exp_id, continue_from=continue_from)
            except volumes.VolumeError as e:
                raise ImplError(str(e), e.status) from None
            from paperpath.services import volume_sync

            if (
                atts and be.detached and runner["kind"] not in volume_sync.SUPPORTED
            ):  # RunPod, Modal: their steps
                raise ImplError(
                    "Volumes attach to runs on this Mac, SSH hosts and RunPod for now; detach them or run there. "
                    f"{runner['name']} gets volumes next.",
                    409,
                )
            c.execute("UPDATE experiments SET env_hash = ?, updated_at = ? WHERE id = ?", (h, _now(), exp_id))
            c.execute("UPDATE impl_envs SET used_at = ? WHERE hash = ?", (_now(), h))
        build = lambda c: exps.spec(c, self.home, exp_id, rid)  # noqa: E731
        if be.detached:
            self.remote.stops[rid] = asyncio.Event()
            self.tasks[owner.busy_key] = asyncio.create_task(
                self.remote.run(rid, owner, runner, confirm, build)
            )
        else:
            self.tasks[owner.busy_key] = asyncio.create_task(self._run_local(rid, owner, build))
        self.rt.bus.publish("impl.changed", **owner.fields, run_id=rid, status="queued")
        return rid

    async def _run_local(
        self, rid: str, owner: Owner, build: Callable[[sqlite3.Connection], RunSpec]
    ) -> None:
        """A RunSpec on this Mac, through the pipe (not detached: closing PaperPath stops it)."""
        db, bus = self.rt.db, self.rt.bus
        status = "failed"
        r: proc.ProcResult | None = None
        kind: str | None = None
        rdir = self.home / "runs" / rid

        def note(s: str) -> None:  # a line of PaperPath's own in the run's log, as well as on the page
            with contextlib.suppress(OSError), (rdir / "log.txt").open("a", encoding="utf-8") as f:
                f.write(s + "\n")
            self._line(rid, "run_id", s)

        try:
            with db.read() as c:
                spec = build(c)
            kind = spec.kind
            await asyncio.to_thread(spec.materialise, rdir)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET status = 'running', started_at = ? WHERE id = ?", (_now(), rid)
                )
                first = milestones.first_run_for_run(c, self.home, rid)  # an experiment's First run (M15)
            bus.publish("impl.changed", **owner.fields, run_id=rid, status="running")
            if first:
                bus.publish("journal.changed", experiment_id=first)
            venv = envs.env_dir(self.home, spec.env_hash)
            python = envs.python_of(venv)
            cmd, env = spec.resolve(str(python))
            cmd = [a.replace("{run}", str(rdir)) for a in cmd]
            env = {k: v.replace("{run}", str(rdir)) for k, v in env.items()}
            env["PAPERPATH_DEVICE"] = await device_for(self, python, rdir)
            with db.read() as c:
                atts = volumes.lease_attachments(c, rid)
            if atts:  # each volume as its own clone; the managed folder is never written (M9c-1 §c.3)
                note(
                    "Attaching "
                    + ", ".join(f"{a['name']} v{a['version_in']} ({a['mode']})" for a in atts)
                    + "…",
                )
                env.update(await asyncio.to_thread(volumes.prepare_local, self.home, rid, atts))
            async with db.write() as c:
                c.execute("UPDATE impl_runs SET cmd_json = ? WHERE id = ?", (json.dumps(cmd), rid))
            p = proc.Proc()
            self.procs[rid] = p
            logf = (rdir / "log.txt").open("a", encoding="utf-8")

            def line(s: str) -> Any:
                logf.write(s + "\n")
                self._line(rid, "run_id", s)

            try:
                r = await p.run(
                    cmd, cwd=rdir, env=proc.scrubbed_env(venv, env), timeout_s=spec.timeout_s, on_line=line
                )
            finally:
                logf.close()
                self.procs.pop(rid, None)
            status = await finish_run(db, rid, r, None)
        except Exception as e:
            msg = (
                str(e)
                if isinstance(e, ImplError) or type(e).__name__ == "ExperimentError"
                else f"{type(e).__name__}: {e}"
            )
            self._line(rid, "run_id", msg)
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET status = 'failed', result_json = ?, ended_at = ? WHERE id = ? AND status IN ('queued','running')",
                    (json.dumps({"error": msg[:1000], "tests": []}), _now(), rid),
                )
            status = "failed"
        finally:
            try:
                for a in await volumes.release_local(db, self.home, rid):
                    if a["version_out"]:
                        note(f"Kept {a['name']} as v{a['version_out']}.")
                    elif a["message"]:
                        note(a["message"])
            except Exception:
                log.warning("run %s: releasing volumes failed", rid, exc_info=True)
            try:
                await self.owner_finished(owner, rid, kind, r, None)
            except Exception:
                log.warning("experiment run %s: finishing failed", rid, exc_info=True)
            self._flush_now()
            bus.publish("impl.changed", **owner.fields, run_id=rid, status=status)

    async def start_run(self, level_id: str, kind: str, confirm: dict[str, Any] | None = None) -> str:
        from paperpath.services import remote_runs

        db = self.rt.db
        async with db.write() as c:
            lv = _ctx(c, level_id)
            if lv["status"] != "ready":
                raise ImplError("This level isn't ready yet.", 409)
            if self.busy(lv["workspace_id"], c):
                raise ImplError("A run is already going in this workspace: stop it first.", 409)
            env = env_state(c, self.home, lv["env_hash"])
            if env is None or env["status"] != "ready":
                raise ImplError("Install the Python environment for this level first.", 409)
            if kind == "train" and lv["level"] != 3:
                raise ImplError("Only level 3 trains.", 409)
            runner = remote_runs.runner_for(c, lv["workspace_id"])
            be = self.remote.backend(runner["kind"])
            if be.paid and not confirm:
                raise ImplError(f"A {runner['name']} run needs your confirmation of its cost first.", 409)
            rid = _id("run")
            c.execute(
                "INSERT INTO impl_runs(id, workspace_id, runner_id, level, status, log_path, tb_logdir, created_at, level_id, kind) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rid, lv["workspace_id"], runner["id"], lv["level"], "queued", str(self.home / "runs" / rid / "log.txt"),
                 str(tb_root(self.home, lv["workspace_id"]) / rid) if kind == "train" else None, _now(), level_id, kind),
            )  # fmt: skip
            if be.paid:  # the confirmed machine, held against the cap from now (§9.10.7 1, 3; never saved)
                confirm = remote_runs.admit(
                    c, Owner.level(level_id, lv["workspace_id"]), runner, rid, confirm or {}
                )
            c.execute("UPDATE impl_envs SET used_at = ? WHERE hash = ?", (_now(), lv["env_hash"]))
        owner = Owner.level(level_id, lv["workspace_id"])
        if not be.detached:
            self.tasks[owner.busy_key] = asyncio.create_task(self._run(rid, level_id, kind))
        else:
            self.remote.stops[rid] = asyncio.Event()
            build = lambda c: level_spec(c, self.home, level_id, kind, rid)  # noqa: E731
            self.tasks[owner.busy_key] = asyncio.create_task(
                self.remote.run(rid, owner, runner, confirm, build)
            )
        self.rt.bus.publish("impl.changed", level_id=level_id, run_id=rid, status="queued")
        return rid

    async def _run(self, rid: str, level_id: str, kind: str) -> None:
        db, bus = self.rt.db, self.rt.bus
        status = "failed"
        try:
            with db.read() as c:
                lv = _ctx(c, level_id)
                spec = dataset_spec(c, self.home, lv)
            files = {
                rel: workspace.read_file(lv["ws_dir"], rel)
                for rel in workspace.list_files(lv["ws_dir"])
                if not rel.startswith("tests/")
            }
            tests = _j(lv["tests_json"], {})
            async with db.write() as c:
                c.execute(
                    "UPDATE impl_runs SET status = 'running', started_at = ? WHERE id = ?", (_now(), rid)
                )
            bus.publish("impl.changed", level_id=level_id, run_id=rid, status="running")
            if lv["level"] == 3 and spec is None:
                raise ImplError("Pick a dataset subset first (the Dataset button).")
            timeout = min(MAX_TIMEOUT, lv["timeout_s"] or TIMEOUTS[lv["level"]])
            on_line = lambda s: self._line(rid, "run_id", s)  # noqa: E731
            if kind == "tests":
                r, rep = await run_pytest(db, self.home, lv, files, tests, kind=kind, timeout_s=timeout, dataset=spec,
                                          mgr=self, run_id=rid, on_line=on_line)  # fmt: skip
                assert r is not None
                status = await finish_run(db, rid, r, rep)
                await self.owner_finished(Owner.level(level_id, lv["workspace_id"]), rid, kind, r, rep)
            else:
                status = await self._train(rid, lv, files, spec, timeout, on_line)
        except Exception as e:
            msg = str(e) if isinstance(e, ImplError) else f"{type(e).__name__}: {e}"
            async with db.write() as c:
                c.execute("UPDATE impl_runs SET status = 'failed', result_json = ?, ended_at = ? WHERE id = ?",
                          (json.dumps({"error": msg[:1000], "tests": []}), _now(), rid))  # fmt: skip
            status = "failed"
        finally:
            self._flush_now()  # the last log lines go out before the change event
            bus.publish("impl.changed", level_id=level_id, run_id=rid, status=status)

    async def _train(self, rid: str, lv: dict[str, Any], files: dict[str, str], spec: dict[str, Any] | None, timeout: float,
                     on_line: Callable[[str], Any]) -> str:  # fmt: skip
        python = envs.python_of(envs.env_dir(self.home, lv["env_hash"]))
        rdir = self.home / "runs" / rid
        workspace.make_run_dir(rdir, user_files=files, tests={})
        tb = tb_root(self.home, lv["workspace_id"]) / rid
        tb.mkdir(parents=True, exist_ok=True)
        extra = {"TB_LOGDIR": str(tb), "PAPERPATH_DEVICE": await device_for(self, python, rdir)}
        if spec:
            (rdir / "dataset.json").write_text(json.dumps(spec))
            extra["PP_DATASET"] = str(rdir / "dataset.json")
        entry = "train.py" if (rdir / "train.py").exists() else None
        if entry is None:
            raise ImplError("There's no train.py in this workspace to run.")
        cmd = [str(python), entry]
        async with self.rt.db.write() as c:
            c.execute("UPDATE impl_runs SET cmd_json = ? WHERE id = ?", (json.dumps(cmd), rid))
        p = proc.Proc()
        self.procs[rid] = p
        logf = (rdir / "log.txt").open("a", encoding="utf-8")

        def line(s: str) -> Any:
            logf.write(s + "\n")
            return on_line(s)

        try:
            r = await p.run(
                cmd,
                cwd=rdir,
                env=proc.scrubbed_env(python.parent.parent, extra),
                timeout_s=timeout,
                on_line=line,
            )
        finally:
            logf.close()
            self.procs.pop(rid, None)
        return await finish_run(self.rt.db, rid, r, None)

    async def award_if_passed(self, level_id: str, r: proc.ProcResult, rep: dict[str, Any] | None) -> float:
        ok = (
            r.returncode == 0
            and rep
            and rep.get("tests")
            and all(t["outcome"] == "passed" for t in rep["tests"])
        )
        if not ok:
            return 0.0
        async with self.rt.db.write() as c:
            lv = _ctx(c, level_id)
            got = award(c, lv, node_info(c, lv["node_id"])["path_id"])
        if got:
            self.rt.bus.publish("habit.changed", kind="impl", points=got)
        return got

    def stop(self, run_id: str) -> bool:
        if self.remote.stop(run_id):
            return True
        p = self.procs.get(run_id)
        if p is None:
            return False
        p.cancel()
        return True

    async def shutdown(self) -> None:
        self.closing = True
        for p in list(self.procs.values()):
            p.cancel()
        for t in list(self.tasks.values()):
            if not t.done():
                t.cancel()
        for t in list(self.tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(t, 5)


def sweep_interrupted(c: sqlite3.Connection) -> int:
    """At boot: runs and installs that were going when PaperPath closed are marked as such."""
    n = c.execute(
        "UPDATE impl_runs SET status = 'cancelled', ended_at = ?, result_json = COALESCE(result_json, ?) "
        "WHERE status IN ('queued', 'running', 'provisioning') AND runner_id = 'local'",
        (_now(), json.dumps({"error": "Stopped when PaperPath closed.", "tests": []})),
    ).rowcount
    c.execute(
        "UPDATE impl_envs SET status = 'pending', error = 'Interrupted when PaperPath closed.' WHERE status = 'installing'"
    )
    return n


# ---- hints ------------------------------------------------------------------------------------------
_TEST_NAME = re.compile(r"[^A-Za-z0-9_]")


def last_tests_run(c: sqlite3.Connection, level_id: str) -> dict[str, Any] | None:
    r = c.execute(
        "SELECT id FROM impl_runs WHERE level_id = ? AND kind = 'tests' AND status IN ('succeeded','failed','timed_out') "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (level_id,),
    ).fetchone()
    return run_row(c, r[0]) if r else None


def hint_deps(
    c: sqlite3.Connection, lv: dict[str, Any], *, n: int = 0, test: str = "", output: str = ""
) -> ImplDeps:
    node = node_info(c, lv["node_id"])
    files = [
        {"path": rel, "content": workspace.read_file(lv["ws_dir"], rel)[:12000]}
        for rel in workspace.list_files(lv["ws_dir"])
        if rel in _j(lv["files_json"], {})
    ]
    return ImplDeps(
        paper=PaperCtx(paper_id=node["paper_id"], title=node["title"] or ""),
        exercise=ExerciseCtx(level=lv["level"], level_name=LEVEL_NAMES[lv["level"]], hint=n, test=test),
        input=Input.model_validate({"spec": lv["spec_md"] or "", "files": files, "output": output}),
    )


async def hint(db: Any, level_id: str, run_agent: RunAgent) -> dict[str, Any]:
    with db.read() as c:
        lv = _ctx(c, level_id)
        if lv["status"] != "ready":
            raise ImplError("This level isn't ready yet.", 409)
        n = (
            1
            + c.execute(
                "SELECT COUNT(*) FROM impl_hints WHERE level_id = ? AND kind = 'hint'", (level_id,)
            ).fetchone()[0]
        )
        if n > MAX_HINTS:
            raise ImplError(
                "That was the last hint. Show solution reveals the rest (the level then counts as assisted).",
                409,
            )
        last = last_tests_run(c, level_id)
        output = (
            summarise_report(
                {"tests": (last or {}).get("result", {}) and last["result"].get("tests", [])}, 3000
            )
            if last
            else ""
        )
        deps = hint_deps(c, lv, n=n, output=output)
    out = await run_agent("impl_hint", deps)
    text = out.text.strip()
    if out.points_at and n >= 2:
        text += f"\n\nLook at: `{out.points_at.strip()[:120]}`"
    if out.snippet and n >= 3:
        text += f"\n\n```python\n{out.snippet.strip()[:1500]}\n```"
    async with db.write() as c:
        c.execute(
            "INSERT INTO impl_hints(id, level_id, kind, n, text, created_at) VALUES (?,?,?,?,?,?)",
            (_id("hint"), level_id, "hint", n, text, _now()),
        )
    return {"n": n, "text": text}


async def explain(db: Any, level_id: str, test_id: str, run_agent: RunAgent) -> dict[str, Any]:
    with db.read() as c:
        lv = _ctx(c, level_id)
        last = last_tests_run(c, level_id)
        t = next((x for x in ((last or {}).get("result") or {}).get("tests", []) if x["id"] == test_id), None)
        if t is None or t["outcome"] not in ("failed", "error"):
            raise ImplError("That test didn't fail in the last run.", 409)
        name = _TEST_NAME.sub("_", t["name"])[:80]
        output = f"{t.get('message', '')}\n{t.get('detail', '')[-2500:]}"
        deps = hint_deps(c, lv, test=name, output=output)
    out = await run_agent("impl_hint", deps)
    text = out.text.strip()
    async with db.write() as c:
        c.execute(
            "INSERT INTO impl_hints(id, level_id, kind, n, test_name, text, created_at) VALUES (?,?,?,?,?,?,?)",
            (_id("hint"), level_id, "explain", 0, name, text, _now()),
        )
    return {"test": t["id"], "text": text}


# ---- views ------------------------------------------------------------------------------------------
def node_view(c: sqlite3.Connection, home: Path, node_id: str) -> dict[str, Any]:
    n = node_info(c, node_id)
    allowed = levels_for(n["implementability"])
    ex = c.execute("SELECT id FROM impl_exercises WHERE path_node_id = ?", (node_id,)).fetchone()
    by_level: dict[int, dict[str, Any]] = {}
    ws_id = None
    if ex:
        w = c.execute("SELECT id FROM impl_workspaces WHERE exercise_id = ?", (ex[0],)).fetchone()
        ws_id = w[0] if w else None
        for lid, level, status, title, passed_at, assisted, pts in c.execute(
            "SELECT id, level, status, title, passed_at, assisted, points_awarded FROM impl_levels WHERE exercise_id = ? ORDER BY level",
            (ex[0],),
        ):
            by_level[level] = {
                "id": lid,
                "status": status,
                "title": title,
                "passed": bool(passed_at),
                "assisted": bool(assisted),
                "points": pts,
            }
    levels = []
    for lvl in (1, 2, 3):
        b = by_level.get(lvl)
        prev_ready = lvl == 1 or (by_level.get(lvl - 1) or {}).get("status") == "ready"
        levels.append({
            "level": lvl, "name": LEVEL_TITLES[lvl], "applies": lvl in allowed,
            "can_open": lvl in allowed and (b is not None or prev_ready),
            "points": streak.IMPL_POINTS[lvl], **({"state": b} if b else {"state": None}),
        })  # fmt: skip
    return {
        "node_id": node_id, "path_id": n["path_id"], "paper_id": n["paper_id"], "title": n["title"],
        "path_title": n["path_title"], "node_status": n["status"], "implementability": n["implementability"] if n["implementability"] in ("full", "partial") else "none", "workspace_id": ws_id,
        "levels": levels,
    }  # fmt: skip


def level_view(
    c: sqlite3.Connection, home: Path, level_id: str, mgr: Manager | None = None
) -> dict[str, Any]:
    lv = _ctx(c, level_id)
    own = _j(lv["files_json"], {})
    files = []
    if lv["status"] not in ("authoring",) and own:
        for rel in workspace.list_files(lv["ws_dir"]):
            if rel.startswith("tests/"):
                continue
            files.append({"path": rel, "content": workspace.read_file(lv["ws_dir"], rel), "level_file": rel in own,
                          "resettable": rel in own})  # fmt: skip
        files.sort(key=lambda f: (not f["level_file"], f["path"]))
    tests = (
        [{"path": k, "content": v} for k, v in _j(lv["tests_json"], {}).items()]
        if lv["status"] == "ready"
        else []
    )
    hints = [
        {"kind": k, "n": n, "test": t, "text": x}
        for k, n, t, x in c.execute(
            "SELECT kind, n, test_name, text FROM impl_hints WHERE level_id = ? ORDER BY created_at, rowid",
            (level_id,),
        )
    ]
    last = c.execute(
        "SELECT id FROM impl_runs WHERE level_id = ? AND kind IN ('tests','train') ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (level_id,),
    ).fetchone()
    e = dataset_entry(lv)
    subset = None
    if lv["subset_id"]:
        r = c.execute(
            "SELECT spec_json, n_samples FROM dataset_subsets WHERE id = ?", (lv["subset_id"],)
        ).fetchone()
        subset = {"id": lv["subset_id"], **_j(r[0], {}), "n_samples": r[1]} if r else None
    job = None
    if lv["job_id"]:
        j = queue.get(c, lv["job_id"])
        job = {"id": j["id"], "status": j["status"], "stage": j.get("stage")} if j else None
    return {
        "id": level_id, "node_id": lv["node_id"], "workspace_id": lv["workspace_id"], "level": lv["level"],
        "name": LEVEL_TITLES[lv["level"]], "status": lv["status"], "title": lv["title"], "spec_md": lv["spec_md"],
        "checklist": _j(lv["checklist_json"], []), "from_paper": _j(lv["from_paper"]), "files": files,
        "tests": tests, "threshold": (_j(lv["threshold_json"]) or {}).get("text"),
        "dataset": {**_j(lv["dataset_json"], {}), "entry": e.public() if e else None} if lv["dataset_json"] else None,
        "subset": subset, "env": env_state(c, home, lv["env_hash"]), "attempts": lv["attempts"], "error": lv["error"],
        "job": job, "passed": bool(lv["passed_at"]), "assisted": bool(lv["assisted"]),
        "solution_seen": bool(lv["solution_seen"]), "points": streak.IMPL_POINTS[lv["level"]],
        "points_awarded": lv["points_awarded"], "timeout_s": lv["timeout_s"] or TIMEOUTS[lv["level"]],
        "hints": hints, "hints_left": MAX_HINTS - sum(1 for h in hints if h["kind"] == "hint"),
        "solution": [{"path": k, "content": v} for k, v in _j(lv["solution_json"], {}).items()] if lv["solution_seen"] else None,
        "last_run": run_row(c, last[0]) if last else None,
        "running": bool(mgr and mgr.busy(lv["workspace_id"], c)),
        "runner": _runner_brief(c, lv["workspace_id"]),
    }  # fmt: skip


def _runner_brief(c: sqlite3.Connection, workspace_id: str) -> dict[str, Any]:
    from paperpath.services import remote_runs

    r = remote_runs.runner_for(c, workspace_id)
    host = r["config"].get("host") if r["kind"] == "ssh" else None
    return {"id": r["id"], "kind": r["kind"], "name": r["name"], "host": host}


def run_log(home: Path, run: dict[str, Any], tail: int = 400) -> list[str]:
    p = Path(run.get("log_path") or "")
    if not p.is_file() or not p.resolve().is_relative_to((home / "runs").resolve()):
        return []
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-tail:]


def save_file(c: sqlite3.Connection, level_id: str, rel: str, text: str) -> None:
    lv = _ctx(c, level_id)
    workspace.write_file(lv["ws_dir"], rel, text)
    c.execute("UPDATE impl_workspaces SET updated_at = ? WHERE id = ?", (_now(), lv["workspace_id"]))


def reset_file(c: sqlite3.Connection, level_id: str, rel: str) -> str:
    lv = _ctx(c, level_id)
    rel = workspace.safe_rel(rel)
    skel = _j(lv["files_json"], {})
    if rel not in skel:
        raise ImplError("Only the exercise's own files can be reset.", 409)
    text: str = skel[rel]
    workspace.write_file(lv["ws_dir"], rel, text)
    return text


def set_timeout(c: sqlite3.Connection, level_id: str, seconds: int) -> int:
    lv = level_row(c, level_id)
    if lv["level"] != 3:
        raise ImplError("Only level 3's time limit can be changed.", 409)
    s = max(60, min(MAX_TIMEOUT, int(seconds)))
    c.execute("UPDATE impl_levels SET timeout_s = ? WHERE id = ?", (s, level_id))
    return s


def compute_summary(c: sqlite3.Connection, home: Path) -> dict[str, Any]:
    rows = c.execute(
        "SELECT hash, packages_json, status, size_bytes, used_at FROM impl_envs ORDER BY used_at DESC"
    ).fetchall()
    in_use = {r[0] for r in c.execute("SELECT DISTINCT env_hash FROM impl_levels WHERE env_hash IS NOT NULL")}
    in_use |= {
        r[0]
        for r in c.execute(
            "SELECT env_hash FROM experiments WHERE env_hash IS NOT NULL AND deleted_at IS NULL"
        )
    }
    out = []
    for h, pk, status, size, used in rows:
        on_disk = envs.python_of(envs.env_dir(home, h)).exists()
        out.append({"hash": h, "packages": _j(pk, []), "status": status if on_disk or status != "ready" else "pending",
                    "size_bytes": size if on_disk else 0, "used_at": used, "in_use": h in in_use})  # fmt: skip
    return {"envs": out, "disk_bytes": sum(e["size_bytes"] or 0 for e in out), "envs_dir": str(home / "envs"),
            "uv": envs.uv_binary() is not None}  # fmt: skip


def clean_envs(
    c: sqlite3.Connection, home: Path, *, older_than_days: int = 30, only_unused: bool = True
) -> list[str]:
    """Remove envs no level uses (or not used for a while). The uv cache stays, so reinstalling is quick."""
    in_use = {r[0] for r in c.execute("SELECT DISTINCT env_hash FROM impl_levels WHERE env_hash IS NOT NULL")}
    in_use |= {
        r[0]
        for r in c.execute(
            "SELECT env_hash FROM experiments WHERE env_hash IS NOT NULL AND deleted_at IS NULL"
        )
    }
    cutoff = time.time() - older_than_days * 86400
    removed = []
    for h, used in c.execute(
        "SELECT hash, used_at FROM impl_envs WHERE status IN ('ready','failed','pending')"
    ).fetchall():
        stale = False
        if used:
            with contextlib.suppress(ValueError):
                from datetime import datetime

                stale = datetime.fromisoformat(used).timestamp() < cutoff
        if h not in in_use or (stale and not only_unused):
            envs.remove_env(home, envs.env_dir(home, h))
            c.execute("UPDATE impl_envs SET status = 'pending', size_bytes = NULL WHERE hash = ?", (h,))
            removed.append(h)
    return removed
