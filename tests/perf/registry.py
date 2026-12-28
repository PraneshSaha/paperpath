"""Registered hot queries: every screen, agent tool and background job query that must stay fast.

Each phase adds its new queries here (DB rule 9 in docs/design/db-stress-test.md). A query whose plan
contains a table SCAN or TEMP B-TREE fails the gate unless it is listed in WHITELIST with a reason.
"""

from __future__ import annotations

import random
import struct
from dataclasses import dataclass

from tests.perf.generate import CARD, CONV, FILE, JOB, PAPER, PATH, QSESSION, QUIZ, THREAD, WORKSPACE

NOW = "2026-11-24T10:00:00Z"
DAY = "2026-11-24"
_R = random.Random(7)
QVEC = struct.pack("384f", *[_R.uniform(-1, 1) for _ in range(384)])
QVEC768 = struct.pack("768f", *[_R.uniform(-1, 1) for _ in range(768)])
SEED40 = _R.sample(range(1, 15000), 40)


def inlist(xs: list[int]) -> str:
    return ",".join(str(int(x)) for x in xs)


@dataclass(frozen=True)
class Q:
    id: str
    area: str  # UI | TOOL | BG
    budget_ms: float
    sql: str
    params: tuple[object, ...] = ()


# id → reason. Keep this short; each entry is a reviewed decision.
WHITELIST: dict[str, str] = {
    "library.page1_recent": "walks ix_paper_files_created_at in order and stops at LIMIT 50",
    "jobs.active": "scans the partial index ix_jobs_active, which holds only queued/running jobs",
    "impl.live_runs": "scans the partial index ix_impl_runs_live (orphan sweep; a handful of rows)",
    "path.concept_map_nodes": "DISTINCT over ~100 rows of one path",
    "pathbuilder.backward_cocited": "GROUP BY is the computation itself (0.35 ms at full scale)",
    "conversations.list_recent": "walks ix_conversations_updated_at in order and stops at LIMIT 50",
    "providers.list": "a handful of configured providers",
    "routing.resolve": "role_routing/providers hold a few rows; after ANALYZE the planner scans them (correctly)",
    "library.list_all": "one pass over the partial index ix_papers_in_library (library papers only) to count by "
    "status; the sort is over the library, not over every known paper",
    "reader.annotations": "sorts one paper's annotations (tens of rows) found via ix_annotations_paper_id_page",
    "speed.pass_groups": "the Learning speed card's one grouped pass over the covering index (M15 §15.1.5); "
    "every timed slot is the input",
    "path.expansions_by_parent": "sorts one parent's children (a handful), found via ix_paths_parent_path_id",
    "path.progress_counts": "count(DISTINCT stage_idx) over each listed path's nodes (~100 rows a path), found "
    "via ix_path_nodes_path_id_order_idx",
    "carry.read_everywhere": "one pass over reading_progress (a row per paper ever opened, not per paper known) "
    "when an expansion is created or rebuilt; each row probes ix_path_nodes_paper_id",
}

QUERIES: list[Q] = [
    # ---- M1 library + reader -----------------------------------------------------------------------
    Q(
        "library.list_all",
        "UI",
        100,
        "SELECT p.id, p.title, p.year, f.id, f.parse_status, f.identify_status, rp.last_page, rp.finished_at "
        "FROM papers p LEFT JOIN paper_files f ON f.id = (SELECT id FROM paper_files WHERE paper_id = p.id "
        "ORDER BY (parse_status = 'missing'), coalesce(arxiv_version, 0) DESC, created_at DESC, id DESC LIMIT 1) "
        "LEFT JOIN reading_progress rp ON rp.paper_id = p.id WHERE p.is_in_library = 1 "
        "ORDER BY coalesce(f.created_at, p.created_at) DESC",
    ),
    Q(
        "reader.annotations",
        "UI",
        20,
        "SELECT * FROM annotations WHERE paper_id = ? AND kind <> 'question' ORDER BY is_orphaned, page, text_offset, created_at",
        (PAPER,),
    ),
    Q(
        "reader.sections",
        "UI",
        10,
        "SELECT id, idx, title, level, page_start, page_end FROM sections WHERE paper_file_id = ? ORDER BY idx",
        (FILE,),
    ),
    Q(
        "reader.bib_entries",
        "UI",
        20,
        "SELECT id, marker, raw_text, resolved_paper_id FROM bib_entries WHERE paper_file_id = ? ORDER BY rowid",
        (FILE,),
    ),
    Q(
        "library.by_sha",
        "BG",
        5,
        "SELECT id, paper_id FROM paper_files WHERE sha256 = ? ORDER BY id LIMIT 1",
        ("ab" * 32,),
    ),
    Q("library.by_path", "BG", 5, "SELECT 1 FROM paper_files WHERE path = ?", ("/x/y.pdf",)),
    Q(
        "home.today_points",
        "UI",
        20,
        "SELECT coalesce(sum(points),0) FROM activity_events WHERE day=?",
        (DAY,),
    ),
    Q(
        "home.heatmap_182d",
        "UI",
        20,
        "SELECT day,points,goal,is_met,is_freeze_used FROM daily_stats WHERE day>=? ORDER BY day",
        ("2026-05-26",),
    ),
    Q(
        "home.due_count",
        "UI",
        20,
        "SELECT count(*) FROM review_cards WHERE is_suspended=0 AND due_at<=?",
        (NOW,),
    ),
    Q(
        "home.current_path_progress",
        "UI",
        20,
        "SELECT count(*), sum(status='done') FROM path_nodes WHERE path_id=?",
        (PATH,),
    ),
    Q(
        "paths.list_by_status",
        "UI",
        20,
        "SELECT p.id,p.title,p.status,p.updated_at,(SELECT count(*) FROM path_nodes n WHERE n.path_id=p.id),"
        "(SELECT sum(n.status='done') FROM path_nodes n WHERE n.path_id=p.id) "
        "FROM paths p WHERE p.status=? ORDER BY p.updated_at DESC",
        ("completed",),
    ),
    Q(
        "path.nodes_view",
        "UI",
        20,
        "SELECT n.*,p.title,p.year,p.citation_count FROM path_nodes n LEFT JOIN papers p ON p.id=n.paper_id "
        "WHERE n.path_id=? ORDER BY n.order_idx",
        (PATH,),
    ),
    Q("path.edges", "UI", 20, "SELECT src,dst,kind FROM path_edges WHERE path_id=?", (PATH,)),
    Q(
        "path.concept_map_nodes",
        "UI",
        20,
        "SELECT DISTINCT pc.concept_id,c.name,pc.role,cm.mastery FROM path_nodes n "
        "JOIN paper_concepts pc ON pc.paper_id=n.paper_id JOIN concepts c ON c.id=pc.concept_id "
        "LEFT JOIN concept_mastery cm ON cm.concept_id=c.id WHERE n.path_id=?",
        (PATH,),
    ),
    Q(
        "path.concept_detail_papers",
        "UI",
        20,
        "SELECT paper_id,role FROM paper_concepts WHERE concept_id=?",
        (5,),
    ),
    Q(
        "path.why_not_candidates",
        "UI",
        20,
        "SELECT paper_id,score,reason FROM candidate_pool WHERE path_id=? AND is_selected=0 ORDER BY score DESC LIMIT 20",
        (PATH,),
    ),
    Q("path.paper_membership", "UI", 20, "SELECT path_id FROM path_nodes WHERE paper_id=?", (PAPER,)),
    Q(
        "library.page1_recent",
        "UI",
        30,
        "SELECT p.id,p.title,p.year,f.source,rp.max_page,(SELECT count(*) FROM annotations a WHERE a.paper_id=p.id) "
        "FROM paper_files f JOIN papers p ON p.id=f.paper_id LEFT JOIN reading_progress rp ON rp.paper_id=p.id "
        "ORDER BY f.created_at DESC LIMIT 50",
    ),
    Q(
        "library.title_search",
        "UI",
        30,
        "SELECT p.id,p.title FROM library_fts JOIN papers p ON p.id=library_fts.rowid "
        "WHERE library_fts MATCH 'pyramid attention' ORDER BY rank LIMIT 50",
    ),
    Q(
        "library.semantic_papers",
        "TOOL",
        50,
        "SELECT rowid,distance FROM vec_library_papers WHERE embedding MATCH ? AND k=10",
        (QVEC768,),
    ),
    Q("resolver.by_arxiv", "BG", 5, "SELECT id FROM papers WHERE arxiv_id=?", ("1110.00010",)),
    Q("resolver.by_title_year", "BG", 5, "SELECT id FROM papers WHERE title_norm=? AND year=?", ("x", 2014)),
    Q(
        "reader.threads",
        "UI",
        20,
        "SELECT * FROM threads WHERE paper_id=? ORDER BY updated_at DESC",
        (PAPER,),
    ),
    Q(
        "reader.thread_refs",
        "UI",
        20,
        "SELECT entry_id,refs_json FROM thread_turn_refs WHERE thread_id=?",
        (THREAD,),
    ),
    Q(
        "reader.bib_entry_links",
        "UI",
        20,
        "SELECT marker,resolved_paper_id,dest_page FROM bib_entries WHERE paper_file_id=?",
        (FILE,),
    ),
    Q(
        "reader.outline",
        "UI",
        20,
        "SELECT idx,title,level,page_start FROM sections WHERE paper_file_id=? ORDER BY idx",
        (FILE,),
    ),
    Q(
        "tool.get_page_text",
        "TOOL",
        50,
        "SELECT text FROM chunks WHERE paper_file_id=? AND page=? ORDER BY id",
        (FILE, 3),
    ),
    Q(
        "tool.search_paper_fts",
        "TOOL",
        50,
        "SELECT c.id,c.page,bm25(chunks_fts) FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid "
        "WHERE chunks_fts MATCH ? AND chunks_fts.rowid BETWEEN "
        "(SELECT chunk_lo FROM paper_files WHERE id=?) AND (SELECT chunk_hi FROM paper_files WHERE id=?) "
        "ORDER BY rank LIMIT 8",
        ("pooling anchor", FILE, FILE),
    ),
    Q(
        "tool.search_paper_vec",
        "TOOL",
        50,
        "SELECT rowid,distance FROM vec_chunks WHERE embedding MATCH ? AND k=8 AND paper_file_n=?",
        (QVEC, FILE),
    ),
    Q(
        "pathbuilder.backward_cocited",
        "BG",
        300,
        f"SELECT cited_id,count(*) n FROM citations WHERE citing_id IN ({inlist(SEED40)}) GROUP BY cited_id HAVING n>=2",
    ),
    Q(
        "pathbuilder.forward_citers",
        "BG",
        300,
        f"SELECT citing_id FROM citations WHERE cited_id IN ({inlist(SEED40)})",
    ),
    Q(
        "review.due_list",
        "UI",
        20,
        "SELECT id,front,due_at FROM review_cards WHERE is_suspended=0 AND due_at<=? ORDER BY due_at LIMIT 50",
        (NOW,),
    ),
    Q("review.cards_for_concept", "BG", 20, "SELECT id FROM review_cards WHERE concept_id=?", (5,)),
    Q(
        "review.logs_for_card",
        "UI",
        20,
        "SELECT rating,reviewed_at FROM review_logs WHERE card_id=? ORDER BY reviewed_at",
        (CARD,),
    ),
    Q(
        "streak.rollover_14d",
        "BG",
        20,
        "SELECT day,sum(points) FROM activity_events WHERE day BETWEEN ? AND ? GROUP BY day",
        ("2026-11-10", "2026-11-23"),
    ),
    Q(
        "streak.idempotency_check",
        "BG",
        5,
        "SELECT 1 FROM activity_events WHERE idempotency_key=?",
        ("hb:123",),
    ),
    Q("quiz.for_node", "UI", 20, "SELECT id,status,score FROM quizzes WHERE path_node_id=?", (f"{PATH}N03",)),
    Q(
        "quiz.sessions_for_quiz",
        "UI",
        20,
        "SELECT * FROM quiz_sessions WHERE quiz_id=? ORDER BY attempt_no",
        (QUIZ,),
    ),
    Q("quiz.attempts_for_session", "UI", 20, "SELECT * FROM quiz_attempts WHERE session_id=?", (QSESSION,)),
    Q(
        "conversations.history_walk",
        "TOOL",
        20,
        "WITH RECURSIVE h(id,parent_id,message_json,d) AS (SELECT id,parent_id,message_json,0 FROM conversation_entries "
        "WHERE id=(SELECT head_id FROM conversations WHERE conversation_id=?) UNION ALL "
        "SELECT e.id,e.parent_id,e.message_json,d+1 FROM conversation_entries e JOIN h ON e.id=h.parent_id) SELECT * FROM h",
        (CONV,),
    ),
    Q(
        "conversations.lineage_entries",
        "BG",
        20,
        "SELECT id FROM conversation_entries WHERE lineage_id=?",
        (CONV,),
    ),
    Q(
        "conversations.list_recent",
        "UI",
        20,
        "SELECT conversation_id,title,updated_at FROM conversations ORDER BY updated_at DESC LIMIT 50",
    ),
    Q(
        "jobs.events_tail",
        "UI",
        20,
        "SELECT * FROM job_events WHERE job_id=? AND id>? ORDER BY id LIMIT 200",
        (JOB, "JE000000000000000"),
    ),
    Q(
        "jobs.active",
        "UI",
        20,
        "SELECT id,kind,progress FROM jobs WHERE status IN ('queued','running') ORDER BY created_at",
    ),
    Q(
        "runs.recent_by_agent",
        "UI",
        30,
        "SELECT id,model,duration_ms,created_at FROM agent_runs WHERE agent=? ORDER BY created_at DESC LIMIT 50",
        ("reader_qa",),
    ),
    Q("cache.get", "BG", 5, "SELECT body_json FROM http_cache WHERE key=?", ("s2:/paper/123",)),
    Q("cache.purge_expired_count", "BG", 100, "SELECT count(*) FROM http_cache WHERE expires_at<?", (NOW,)),
    Q(
        "impl.runs_for_workspace",
        "UI",
        20,
        "SELECT id,status,created_at FROM impl_runs WHERE workspace_id=? ORDER BY created_at DESC",
        (WORKSPACE,),
    ),
    Q(
        "impl.live_runs",
        "BG",
        20,
        "SELECT id,remote_ref_json,deadman_deadline FROM impl_runs WHERE status IN ('queued','provisioning','running') "
        "ORDER BY created_at",
    ),
    Q("providers.list", "UI", 20, "SELECT * FROM providers ORDER BY is_default DESC, name"),
    Q(
        "routing.resolve",
        "BG",
        5,
        "SELECT p.* FROM role_routing r JOIN providers p ON p.id=r.provider_id WHERE r.role=?",
        ("reader_qa",),
    ),
    # ---- M15 learning speed -------------------------------------------------------------------------
    Q(
        "speed.pass_groups",
        "UI",
        150,
        "SELECT paper_id, pass_no, COUNT(*), MIN(slot), MAX(slot) FROM focus_slots "
        "WHERE paper_id IS NOT NULL AND pass_no IS NOT NULL GROUP BY paper_id, pass_no",
    ),
    Q(
        "speed.paper_groups",
        "UI",
        20,
        "SELECT paper_id, pass_no, COUNT(*), MIN(slot), MAX(slot) FROM focus_slots "
        "WHERE paper_id = ? AND pass_no IS NOT NULL GROUP BY paper_id, pass_no",
        (PAPER,),
    ),
    Q(
        "library.reading_s",
        "UI",
        50,
        f"SELECT paper_id, COUNT(*) FROM focus_slots WHERE paper_id IN ({inlist(list(range(1, 51)))}) "
        "AND surface = 'read' GROUP BY paper_id",
    ),
    Q(
        "experiments.segment_active",
        "UI",
        5,
        "SELECT COUNT(*) FROM focus_slots WHERE experiment_id = ? AND slot >= ? AND slot < ?",
        ("exp-000000000001", 0, 2**40),
    ),  # ---- M18 expand from one paper -----------------------------------------------------------------
    Q(
        "path.expansions_by_parent",
        "UI",
        20,
        "SELECT id, title, status, seed_paper_id, json_extract(input_json, '$.direction') FROM paths "
        "WHERE parent_path_id = ? AND extension_kind = 'expand' ORDER BY created_at",
        (PATH,),
    ),
    Q(
        "path.progress_counts",
        "UI",
        30,
        "SELECT path_id, count(*), coalesce(sum(status = 'done'), 0), count(DISTINCT stage_idx) FROM path_nodes "
        "WHERE path_id IN (?, ?, ?) GROUP BY path_id",
        (PATH, "P000000000000001", "P000000000000002"),
    ),
    Q(
        "path.progress_spine",
        "UI",
        30,
        "SELECT path_id, status FROM path_nodes WHERE path_id IN (?, ?, ?) AND is_on_spine = 1 "
        "ORDER BY path_id, order_idx",
        (PATH, "P000000000000001", "P000000000000002"),
    ),
    Q(
        "carry.read_everywhere",
        "BG",
        100,
        "SELECT p.id, p.title, p.year, rp.finished_at FROM reading_progress rp JOIN papers p ON p.id = rp.paper_id "
        "WHERE rp.finished_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM path_nodes n WHERE n.paper_id = p.id)",
    ),
]

# Destructive operations, run inside a savepoint and rolled back. (id, budget_ms, statements)
CASCADES: list[tuple[str, float, list[tuple[str, tuple[object, ...]]]]] = [
    (
        "cascade.remove_from_library",
        200,
        [
            ("DELETE FROM paper_files WHERE paper_id=?", (PAPER,)),
            ("DELETE FROM annotations WHERE paper_id=?", (PAPER,)),
            (
                "DELETE FROM conversations WHERE conversation_id IN (SELECT conversation_id FROM threads WHERE paper_id=?)",
                (PAPER,),
            ),
            ("DELETE FROM reading_progress WHERE paper_id=?", (PAPER,)),
        ],
    ),
    ("cascade.delete_path", 200, [("DELETE FROM paths WHERE id=?", (PATH,))]),
    ("cascade.delete_review_card", 50, [("DELETE FROM review_cards WHERE id=?", (CARD,))]),
    (
        "cascade.delete_conversation_and_sweep",
        50,
        [
            ("DELETE FROM conversations WHERE conversation_id=?", (CONV,)),
            (
                "DELETE FROM conversation_entries WHERE lineage_id=? AND id NOT IN "
                "(SELECT head_id FROM conversations WHERE lineage_id=?)",
                (CONV, CONV),
            ),
        ],
    ),
    (
        "prune.agent_runs_batch_1000",
        50,
        [
            (
                "DELETE FROM agent_runs WHERE id IN (SELECT id FROM agent_runs WHERE created_at<? ORDER BY created_at LIMIT 1000)",
                ("2024-02-01T00:00:00Z",),
            ),
        ],
    ),
]
