"""The research day checklist on Today (docs/phases/M10b.md).

Five items, each ticked only by work done in the app, recorded **where the work happens** (like every
other points hook, M4.md): `tick()` is called from runs ending, discussion turns, Ask, Questions and the
journal. Each item is worth 3 points once per habit day (kind `research`, key `research:<item>:<day>`);
the event's `meta_json` (source, label, link) is what the card shows, so a tick stands once earned.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from paperpath.services import prefs, streak

ITEMS: dict[str, str] = {
    "built": "I built or modified something that runs.",
    "uncertainty": "I investigated one concrete uncertainty.",
    "experiment": "I ran or analysed an experiment.",
    "learned": "I wrote down one thing I learned or one assumption I disproved.",
    "next": "I identified the next smallest experiment.",
}
POINTS = 3.0
WRITABLE = ("uncertainty", "learned", "next")  # the card can write the real thing for these
_SKIP = ("runs", "outputs", "sessions", "__pycache__", "node_modules")
MAX_WALK = 2000  # files looked at when checking "changed today"

# set at start-up (runtime) so a tick refreshes Today wherever it happened; None in plain tests
publish: Callable[..., Any] | None = None


class ResearchError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def enabled(c: sqlite3.Connection) -> bool:
    return bool(prefs.get_pref(c, "research_checklist"))


def tick(
    c: sqlite3.Connection,
    item: str,
    *,
    source: str,
    label: str,
    link: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> float:
    """Record `item` for today (once). Returns the points earned: 0 for a repeat or with the card off."""
    if item not in ITEMS:
        raise ValueError(item)
    if not enabled(c):
        return 0.0
    lnow = streak.local_now(now)
    day = streak.ensure_rollover(c, lnow)
    got = streak.record(
        c,
        "research",
        POINTS,
        f"research:{item}:{day.isoformat()}",
        meta={"item": item, "source": source, "label": label[:200], "link": link},
        now=lnow,
    )
    if got and publish is not None:
        publish("habit.changed", kind="research", item=item, points=got)
    return got


def day_start(c: sqlite3.Connection, now: datetime | None = None) -> datetime:
    """When today's habit day began (local rollover hour), as an aware time."""
    lnow = streak.local_now(now)
    hour = streak.rollover_hour(c)
    d = streak.day_of(lnow, hour)
    return datetime.combine(d, time(hour), tzinfo=lnow.tzinfo)


def changed_today(
    root: Path,
    since: datetime,
    *,
    pristine: Mapping[str, str] | None = None,
    not_before: datetime | None = None,
) -> bool:
    """Did you change a file under `root` this habit day? A file counts when it was modified after
    `since` (and after `not_before`, e.g. the experiment's creation, so an untouched template doesn't),
    and, for a file the app wrote (`pristine`: its starting text), when its text differs from that."""
    floor = max(since, not_before) if not_before else since
    cutoff = floor.timestamp()
    seen = 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP]
        for name in files:
            seen += 1
            if seen > MAX_WALK:
                return False
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            try:
                if p.stat().st_mtime < cutoff:
                    continue
                rel = p.relative_to(root).as_posix()
                if (
                    pristine is not None
                    and rel in pristine
                    and p.read_text(errors="replace") == pristine[rel]
                ):
                    continue
            except OSError:
                continue
            return True
    return False


def run_finished(
    c: sqlite3.Connection,
    home: Path,
    *,
    owner_kind: str,
    owner_id: str,
    run_id: str,
    now: datetime | None = None,
) -> None:
    """A run ended. `built`: a learner run (tests / train / command) that succeeded after you changed its
    code today. `experiment`: an experiment run that started and really ended (not cancelled, not a
    setup failure)."""
    r = c.execute("SELECT kind, status, started_at FROM impl_runs WHERE id = ?", (run_id,)).fetchone()
    if r is None:
        return
    kind, status, started = r
    if kind not in ("tests", "train", "command"):
        return  # `validate` runs are the app checking its own reference solution
    since = day_start(c, now)
    if owner_kind == "experiment":
        e = c.execute("SELECT title, created_at FROM experiments WHERE id = ?", (owner_id,)).fetchone()
        if e is None:
            return
        title, created = e
        link = {"to": "experiment", "id": owner_id, "run_id": run_id}
        if started and status in ("succeeded", "failed", "timed_out"):
            word = {"succeeded": "succeeded", "failed": "failed", "timed_out": "timed out"}[status]
            tick(c, "experiment", source="run", label=f"{title}: a run {word}", link=link, now=now)
        if status == "succeeded":
            made = _parse(created) + timedelta(seconds=5)
            if changed_today(home / "experiments" / owner_id, since, not_before=made):
                tick(c, "built", source="run", label=f"{title}: your changed code ran", link=link, now=now)
    elif owner_kind == "level" and status == "succeeded":
        lv = c.execute(
            "SELECT l.title, l.files_json, l.id, w.dir_path FROM impl_levels l "
            "JOIN impl_runs r ON r.level_id = l.id LEFT JOIN impl_workspaces w ON w.id = r.workspace_id "
            "WHERE r.id = ?",
            (run_id,),
        ).fetchone()
        if lv is None or not lv[3]:
            return
        title, files_json, level_id, ws_dir = lv
        skeleton = json.loads(files_json) if files_json else {}
        if changed_today(Path(ws_dir), since, pristine=skeleton):
            tick(c, "built", source="exercise", label=f"{title}: your code passed",
                 link={"to": "level", "id": level_id}, now=now)  # fmt: skip


def view(c: sqlite3.Connection, now: datetime | None = None) -> dict[str, Any]:
    """Today's checklist for the card: what ticked each item, from the events themselves."""
    on = enabled(c)
    day = streak.ensure_rollover(c, now).isoformat()
    got: dict[str, dict[str, Any]] = {}
    for meta_json, ts in c.execute(
        "SELECT meta_json, ts FROM activity_events WHERE day = ? AND kind = 'research'", (day,)
    ):
        m = json.loads(meta_json) if meta_json else {}
        if m.get("item") in ITEMS:
            got[m["item"]] = {**m, "at": ts}
    items = [
        {
            "id": k,
            "label": text,
            "ticked": k in got,
            "source": got.get(k, {}).get("source"),
            "text": got.get(k, {}).get("label"),
            "link": _live_link(c, got.get(k, {}).get("link")),
            "at": got.get(k, {}).get("at"),
            "writable": k in WRITABLE,
        }
        for k, text in ITEMS.items()
    ]
    active = c.execute(
        "SELECT id, title FROM experiments WHERE deleted_at IS NULL AND status IN ('running','planned') "
        "ORDER BY (status = 'running') DESC, updated_at DESC LIMIT 1"
    ).fetchone()
    return {
        "on": on,
        "done": len(got),
        "points": len(got) * POINTS,
        "max": len(ITEMS) * POINTS,
        "items": items,
        "experiment": {"id": active[0], "title": active[1]} if active else None,
    }


def _live_link(c: sqlite3.Connection, link: dict[str, Any] | None) -> dict[str, Any] | None:
    """A link whose target was deleted since shows as plain text (None)."""
    if not link:
        return None
    to, i = link.get("to"), link.get("id")
    table = {
        "experiment": "SELECT 1 FROM experiments WHERE id = ? AND deleted_at IS NULL",
        "level": "SELECT 1 FROM impl_levels WHERE id = ?",
        "discussion": "SELECT 1 FROM discussions WHERE id = ? AND deleted_at IS NULL",
        "item": "SELECT 1 FROM research_items WHERE id = ?",
        "entry": "SELECT 1 FROM journal_entries WHERE id = ?",
        "paper": "SELECT 1 FROM papers WHERE id = ?",
        "path": "SELECT 1 FROM paths WHERE id = ?",
    }.get(str(to))
    if table is None or c.execute(table, (i,)).fetchone() is None:
        return None
    return link


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def short(text: str, n: int = 80) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"
