"""The perf registry is a hand copy of app SQL: keep the copies that are verbatim in sync with the app.

Not a perf test (no timing, no big DB): it runs in the default suite. A registry query is "verbatim" when
its SQL, whitespace- and case-normalised, appears in a string literal under backend/paperpath (f-string
holes match anything). Most entries are representative approximations instead; those are listed in
KNOWN_APPROXIMATE so a new entry has to be classified on purpose, and an approximation that becomes
verbatim is moved over (the list only shrinks).
"""

from __future__ import annotations

import ast
import re
from functools import cache
from pathlib import Path

from tests.perf.registry import QUERIES

APP = Path(__file__).resolve().parents[2] / "backend" / "paperpath"

KNOWN_APPROXIMATE = frozenset(
    {
        "library.list_all", "reader.bib_entries", "reader.bib_entry_links", "home.heatmap_182d", "home.current_path_progress",
        "paths.list_by_status", "path.nodes_view", "path.concept_map_nodes", "path.concept_detail_papers",
        "path.why_not_candidates", "path.paper_membership", "library.page1_recent", "library.title_search",
        "library.semantic_papers", "reader.threads", "reader.outline",
        "tool.get_page_text", "tool.search_paper_fts", "tool.search_paper_vec", "pathbuilder.backward_cocited",
        "pathbuilder.forward_citers", "review.due_list", "review.cards_for_concept", "review.logs_for_card",
        "streak.rollover_14d", "quiz.sessions_for_quiz", "quiz.attempts_for_session",
        "conversations.history_walk", "conversations.lineage_entries", "conversations.list_recent",
        "jobs.events_tail", "jobs.active", "runs.recent_by_agent", "cache.purge_expired_count",
        "impl.runs_for_workspace", "impl.live_runs", "routing.resolve",
    }
)  # fmt: skip


def _norm(sql: str) -> str:
    s = re.sub(r"\s+", " ", sql.lower()).strip()
    return re.sub(r"\s*([(),=<>*+-])\s*", r"\1", s).rstrip(";")


@cache
def _app_sql() -> tuple[str, tuple[re.Pattern[str], ...]]:
    """All string literals in the app, joined, and one pattern per f-string (holes match anything)."""
    plain: list[str] = []
    fstrings: list[re.Pattern[str]] = []
    for f in sorted(APP.rglob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                plain.append(_norm(n.value))
            elif isinstance(n, ast.JoinedStr):
                parts = [_norm(v.value) for v in n.values if isinstance(v, ast.Constant)]
                # a pattern needs both keywords in its fixed text: f"SELECT {cols} {frm}" would match any SQL
                fixed = " ".join(parts)
                if "select" in fixed and "from" in fixed:
                    fstrings.append(re.compile(".*?".join(re.escape(p) for p in parts)))
    return "\n".join(plain), tuple(fstrings)


def is_verbatim(sql: str) -> bool:
    s = _norm(sql)
    plain, fstrings = _app_sql()
    return s in plain or any(p.fullmatch(s) for p in fstrings)


def test_registry_entries_are_classified():
    ids = [q.id for q in QUERIES]
    # ids key the baseline and the results: two queries under one id compare against each other's timing
    assert len(ids) == len(set(ids)), sorted({i for i in ids if ids.count(i) > 1})
    assert set(ids) >= KNOWN_APPROXIMATE, sorted(KNOWN_APPROXIMATE - set(ids))  # no stale names


def test_verbatim_registry_queries_still_match_the_app():
    drifted = [q.id for q in QUERIES if q.id not in KNOWN_APPROXIMATE and not is_verbatim(q.sql)]
    assert not drifted, (
        f"{drifted}: the registry SQL is no longer in backend/paperpath. Update the registry to the app's "
        "query (or, only if it can't be copied verbatim, add it to KNOWN_APPROXIMATE)."
    )


def test_approximations_that_became_verbatim_leave_the_list():
    now_verbatim = sorted(q.id for q in QUERIES if q.id in KNOWN_APPROXIMATE and is_verbatim(q.sql))
    assert not now_verbatim, f"{now_verbatim} now match the app verbatim: remove them from KNOWN_APPROXIMATE"


def test_the_matcher_tells_app_sql_from_invented_sql():
    assert is_verbatim("SELECT id FROM papers WHERE  arxiv_id = ?") or is_verbatim(
        "SELECT 1 FROM paper_files WHERE path = ?"
    )
    assert not is_verbatim("SELECT secret_column FROM no_such_table WHERE x = ?")
