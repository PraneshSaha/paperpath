"""Run the PaperPath hot-query suite. Usage: queries.py <db> <v1|v2> [--json out.json]"""
import json, os, random, sqlite3, statistics, struct, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "pylib"))
import sqlite_vec

DB, VARIANT = sys.argv[1], sys.argv[2]
OUT = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None

def connect():
    c = sqlite3.connect(DB, check_same_thread=False); c.enable_load_extension(True); sqlite_vec.load(c)
    c.executescript("PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-65536; PRAGMA temp_store=MEMORY; PRAGMA mmap_size=268435456;")
    return c
c = connect()
R = random.Random(7)
PATH = "P000000000000005"; FILE = "F000000000000010"; PAPER = 10; DAY = "2026-11-24"; NOW = "2026-11-24T10:00:00Z"
node_ids = [r[0] for r in c.execute("select paper_id from path_nodes where path_id=?", (PATH,))]
concept_ids = [r[0] for r in c.execute("select distinct pc.concept_id from path_nodes n join paper_concepts pc on pc.paper_id=n.paper_id where n.path_id=?", (PATH,))] or [1, 2, 3]
seed40 = R.sample(range(1, 15000), 40)
qvec = struct.pack("384f", *[R.uniform(-1, 1) for _ in range(384)])
inlist = lambda xs: ",".join(str(int(x)) for x in xs)
v2 = VARIANT == "v2"

# (id, area, budget_ms, sql, params)
Q = [
 ("home.today_points", "UI", 20, "SELECT coalesce(sum(points),0) FROM activity_events WHERE day=?", (DAY,)),
 ("home.heatmap_182d", "UI", 20, "SELECT day,points,goal,is_met,is_freeze_used FROM daily_stats WHERE day>=? ORDER BY day", ("2026-05-26",)),
 ("home.due_count", "UI", 20, "SELECT count(*) FROM review_cards WHERE is_suspended=0 AND due_at<=?", (NOW,)),
 ("home.current_path_progress", "UI", 20, "SELECT count(*), sum(status='done') FROM path_nodes WHERE path_id=?", (PATH,)),
 ("paths.list_by_status", "UI", 20,
  "SELECT p.id,p.title,p.status,p.updated_at,count(n.id),sum(n.status='done') FROM paths p LEFT JOIN path_nodes n ON n.path_id=p.id WHERE p.status=? GROUP BY p.id ORDER BY p.updated_at DESC", ("completed",)),
 ("path.nodes_view", "UI", 20, "SELECT n.*,p.title,p.year,p.citation_count FROM path_nodes n LEFT JOIN papers p ON p.id=n.paper_id WHERE n.path_id=? ORDER BY n.order_idx", (PATH,)),
 ("path.edges", "UI", 20, "SELECT src,dst,kind FROM path_edges WHERE path_id=?", (PATH,)),
 ("path.citation_subgraph", "UI", 20, f"SELECT citing_id,cited_id FROM citations WHERE citing_id IN ({inlist(node_ids)}) AND cited_id IN ({inlist(node_ids)})", ()),
 ("path.concept_map_nodes", "UI", 20, "SELECT DISTINCT pc.concept_id,c.name,pc.role,cm.mastery FROM path_nodes n JOIN paper_concepts pc ON pc.paper_id=n.paper_id JOIN concepts c ON c.id=pc.concept_id LEFT JOIN concept_mastery cm ON cm.concept_id=c.id WHERE n.path_id=?", (PATH,)),
 ("path.concept_map_edges", "UI", 20, f"SELECT src,dst,kind FROM concept_edges WHERE src IN ({inlist(concept_ids)}) AND dst IN ({inlist(concept_ids)})", ()),
 ("path.concept_detail_papers", "UI", 20, "SELECT paper_id,role FROM paper_concepts WHERE concept_id=?", (concept_ids[0],)),
 ("path.why_not_candidates", "UI", 20,
  ("SELECT paper_id,score,reason FROM candidate_pool WHERE path_id=? AND is_selected=0 ORDER BY score DESC LIMIT 20" if v2 else
   "SELECT paper_id,json_extract(score_breakdown_json,'$.total') s,reason FROM candidate_pool WHERE path_id=? AND is_selected=0 ORDER BY s DESC LIMIT 20"), (PATH,)),
 ("path.paper_membership", "UI", 20, "SELECT path_id FROM path_nodes WHERE paper_id=?", (PAPER,)),
 ("library.page1_recent", "UI", 30,
  "SELECT p.id,p.title,p.year,f.source,rp.max_page,(SELECT count(*) FROM annotations a WHERE a.paper_id=p.id) FROM paper_files f JOIN papers p ON p.id=f.paper_id LEFT JOIN reading_progress rp ON rp.paper_id=p.id ORDER BY f.created_at DESC LIMIT 50", ()),
 ("library.title_search", "UI", 30,
  ("SELECT p.id,p.title FROM papers_fts JOIN papers p ON p.id=papers_fts.rowid WHERE papers_fts MATCH 'pyramid attention' AND p.is_in_library=1 ORDER BY rank LIMIT 50" if v2 else
   "SELECT p.id,p.title FROM papers p JOIN paper_files f ON f.paper_id=p.id WHERE p.title LIKE '%pyramid%' AND p.title LIKE '%attention%' LIMIT 50"), ()),
 ("resolver.by_arxiv", "BG", 5, "SELECT id FROM papers WHERE arxiv_id=?", ("1110.00010",)),
 ("resolver.by_title_year", "BG", 5,
  ("SELECT id FROM papers WHERE title_norm=? AND year=?" if v2 else "SELECT id FROM papers WHERE lower(title)=? AND year=?"), ("x", 2014)),
 ("reader.annotations", "UI", 20, "SELECT * FROM annotations WHERE paper_id=? ORDER BY page", (PAPER,)),
 ("reader.threads", "UI", 20, "SELECT * FROM threads WHERE paper_id=? ORDER BY updated_at DESC", (PAPER,)),
 ("reader.thread_messages", "UI", 20, ("SELECT entry_id,refs_json FROM thread_turn_refs WHERE thread_id=?" if v2 else "SELECT * FROM messages WHERE thread_id=? ORDER BY created_at"), ("T000000000000010",)),
 ("reader.bib_entries", "UI", 20, "SELECT marker,resolved_paper_id,dest_page FROM bib_entries WHERE paper_file_id=?", (FILE,)),
 ("reader.outline", "UI", 20, "SELECT idx,title,level,page_start FROM sections WHERE paper_file_id=? ORDER BY idx", (FILE,)),
 ("tool.get_page_text", "TOOL", 50, "SELECT text FROM chunks WHERE paper_file_id=? AND page=? ORDER BY id", (FILE, 3)),
 ("tool.search_paper_fts", "TOOL", 50,
  ("SELECT c.id,c.page,bm25(chunks_fts) FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid WHERE chunks_fts MATCH ? AND chunks_fts.rowid BETWEEN ? AND ? ORDER BY rank LIMIT 8" if v2 else
   "SELECT c.id,c.page,bm25(chunks_fts) FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid WHERE chunks_fts MATCH ? AND c.paper_file_id=? ORDER BY rank LIMIT 8"),
  (("pooling anchor", 901, 1000) if v2 else ("pooling anchor", FILE))),
 ("tool.search_paper_vec", "TOOL", 50,
  ("SELECT rowid,distance FROM vec_chunks WHERE embedding MATCH ? AND k=8 AND paper_file_n=?" if v2 else
   "SELECT v.rowid,v.distance FROM (SELECT rowid,distance FROM vec_chunks WHERE embedding MATCH ? AND k=8) v JOIN chunks c ON c.id=v.rowid WHERE c.paper_file_id=?"),
  ((qvec, 10) if v2 else (qvec, FILE))),
 ("tool.library_vec_search_all", "TOOL", 150, "SELECT rowid,distance FROM vec_chunks WHERE embedding MATCH ? AND k=10", (qvec,)),
 ("pathbuilder.backward_cocited", "BG", 300, f"SELECT cited_id,count(*) n FROM citations WHERE citing_id IN ({inlist(seed40)}) GROUP BY cited_id HAVING n>=2", ()),
 ("pathbuilder.forward_citers", "BG", 300, f"SELECT citing_id FROM citations WHERE cited_id IN ({inlist(seed40)})", ()),
 ("pathbuilder.induced_subgraph_300", "BG", 300, None, ()),
 ("review.due_list", "UI", 20, "SELECT id,front,due_at FROM review_cards WHERE is_suspended=0 AND due_at<=? ORDER BY due_at LIMIT 50", (NOW,)),
 ("review.cards_for_concept", "BG", 20, "SELECT id FROM review_cards WHERE concept_id=?", (concept_ids[0],)),
 ("review.logs_for_card", "UI", 20, "SELECT rating,reviewed_at FROM review_logs WHERE card_id=? ORDER BY reviewed_at", ("R000000000000010",)),
 ("streak.rollover_14d", "BG", 20, "SELECT day,sum(points) FROM activity_events WHERE day BETWEEN ? AND ? GROUP BY day", ("2026-11-10", "2026-11-23")),
 ("streak.idempotency_check", "BG", 5, "SELECT 1 FROM activity_events WHERE idempotency_key=?", ("hb:123",)),
 ("quiz.for_node", "UI", 20, "SELECT id,status,score FROM quizzes WHERE path_node_id=?", (f"{PATH}N03",)),
 ("quiz.sessions_for_quiz", "UI", 20, "SELECT * FROM quiz_sessions WHERE quiz_id=? ORDER BY attempt_no", ("Q000000000000010",)),
 ("quiz.attempts_for_session", "UI", 20, "SELECT * FROM quiz_attempts WHERE session_id=?", ("QS000000000000010",)),
 ("conv.history_walk", "TOOL", 20,
  "WITH RECURSIVE h(id,parent_id,message_json,d) AS (SELECT id,parent_id,message_json,0 FROM conversation_entries WHERE id=(SELECT head_id FROM conversations WHERE conversation_id=?) UNION ALL SELECT e.id,e.parent_id,e.message_json,d+1 FROM conversation_entries e JOIN h ON e.id=h.parent_id) SELECT * FROM h",
  ("C000000000000010",)),
 ("conv.entries_for_conversation", "BG", 20, "SELECT id FROM conversation_entries WHERE conversation_id=?", ("C000000000000010",)),
 ("jobs.events_tail", "UI", 20, "SELECT * FROM job_events WHERE job_id=? AND id>? ORDER BY id LIMIT 200", ("J000000000000010", "JE000000000000000")),
 ("jobs.active", "UI", 20, "SELECT id,kind,progress FROM jobs WHERE status IN ('queued','running') ORDER BY created_at", ()),
 ("runs.recent_by_agent", "UI", 30, "SELECT id,model,duration_ms,created_at FROM agent_runs WHERE agent=? ORDER BY created_at DESC LIMIT 50", ("reader_qa",)),
 ("cache.get", "BG", 5, "SELECT body_json FROM http_cache WHERE key=?", ("s2:/paper/123",)),
 ("cache.purge_expired_count", "BG", 100,
  ("SELECT count(*) FROM http_cache WHERE expires_at<?" if v2 else "SELECT count(*) FROM http_cache WHERE datetime(fetched_at,'+'||ttl_s||' seconds')<?"), (NOW,)),
]

def plan_flags(sql, params):
    rows = c.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    flags = []
    for r in rows:
        d = r[3]
        if d.startswith("SCAN") and "VIRTUAL TABLE" not in d and "CONSTANT ROW" not in d and not d.startswith("SCAN h") and "CO-ROUTINE" not in d:
            flags.append(d)
        if "TEMP B-TREE" in d: flags.append(d)
    return flags, [r[3] for r in rows]

def timeit(fn, n=15):
    fn(); xs = []
    for _ in range(n):
        t = time.perf_counter(); fn(); xs.append((time.perf_counter() - t) * 1000)
    return statistics.median(xs), max(xs)

def induced():
    pool = list(c.execute("SELECT id FROM papers ORDER BY citation_count DESC LIMIT 300"))
    ids = inlist(x[0] for x in pool)
    return c.execute(f"SELECT citing_id,cited_id FROM citations WHERE citing_id IN ({ids}) AND cited_id IN ({ids})").fetchall()

res = []
for qid, area, budget, sql, params in Q:
    if sql is None:
        med, mx = timeit(induced, 5); flags, plan = [], ["(python: 300-id IN list both sides)"]
    else:
        flags, plan = plan_flags(sql, params)
        med, mx = timeit(lambda: c.execute(sql, params).fetchall(), 9 if "vec" in qid else 15)
    res.append(dict(id=qid, area=area, budget=budget, med_ms=round(med, 2), max_ms=round(mx, 2), ok=med <= budget and not flags, flags=flags, plan=plan))

# --- cascades (FK ON) inside a savepoint, rolled back
def cascade(sql, params):
    c.execute("SAVEPOINT s"); t = time.perf_counter()
    if sql == "REMOVE":  # service-level: drop files (cascades chunks/fts/vec/sections/bib) + reading data; metadata row stays
        for s_ in ("DELETE FROM paper_files WHERE paper_id=?", "DELETE FROM annotations WHERE paper_id=?", "DELETE FROM conversations WHERE conversation_id IN (SELECT conversation_id FROM threads WHERE paper_id=?)", "DELETE FROM reading_progress WHERE paper_id=?"): c.execute(s_, params)
    else: c.execute(sql, params)
    dt = (time.perf_counter() - t) * 1000; c.execute("ROLLBACK TO s"); c.execute("RELEASE s"); return dt
for qid, sql, p, budget in [
    ("cascade.delete_library_paper", "DELETE FROM papers WHERE id=?", (PAPER,), 200),
    ("cascade.remove_from_library", "REMOVE", (PAPER,), 200),
    ("cascade.delete_path", "DELETE FROM paths WHERE id=?", (PATH,), 200),
    ("cascade.delete_review_card", "DELETE FROM review_cards WHERE id=?", ("R000000000000010",), 50),
    ("cascade.delete_conversation", "DELETE FROM conversations WHERE conversation_id=?", ("C000000000000010",), 50),
    ("prune.agent_runs_older_30d", "DELETE FROM agent_runs WHERE created_at<?", ("2024-02-01T00:00:00Z",), 2000)]:
    try: dt = cascade(sql, p); res.append(dict(id=qid, area="WRITE", budget=budget, med_ms=round(dt, 1), max_ms=round(dt, 1), ok=dt <= budget, flags=[], plan=[]))
    except Exception as e: res.append(dict(id=qid, area="WRITE", budget=budget, med_ms=-1, max_ms=-1, ok=False, flags=[str(e)], plan=[]))

# --- heartbeat write throughput (one txn per event, like the API)
t = time.perf_counter()
for i in range(500):
    c.execute("INSERT INTO activity_events(id,ts,day,utc_offset_min,kind,points,idempotency_key,paper_id) VALUES (?,?,?,?,?,?,?,?)", (f"ZZ{i:014d}", NOW, DAY, 330, "reading_minute", 1, f"zz:{i}", PAPER)); c.commit()
hb = (time.perf_counter() - t) * 1000 / 500
c.execute("DELETE FROM activity_events WHERE id LIKE 'ZZ%'"); c.commit()
res.append(dict(id="write.heartbeat_insert_commit", area="WRITE", budget=5, med_ms=round(hb, 2), max_ms=round(hb, 2), ok=hb <= 5, flags=[], plan=[]))

# --- reader latency while an ingest writer runs (WAL)
def ingest(stop):
    w = connect(); n = 10_000_000
    while not stop.is_set():
        w.execute("BEGIN")
        for k in range(100):
            n += 1; w.execute("INSERT INTO chunks(id,paper_file_id,section_id,page,text) VALUES (?,?,?,?,?)", (n, FILE, None, 1, "anchor pooling region " * 20))
        w.execute("INSERT INTO chunks_fts(rowid,text) SELECT id,text FROM chunks WHERE id>?", (n - 100,)) if not v2 else None
        w.execute("COMMIT"); time.sleep(0.005)
    w.execute("DELETE FROM chunks WHERE id>10000000"); w.commit()
r2 = connect()
def reader_p95():
    xs = []
    for _ in range(200):
        t = time.perf_counter(); r2.execute("SELECT * FROM annotations WHERE paper_id=? ORDER BY page", (PAPER,)).fetchall(); r2.execute("SELECT * FROM path_nodes WHERE path_id=?", (PATH,)).fetchall(); xs.append((time.perf_counter() - t) * 1000)
    xs.sort(); return xs[int(len(xs) * .95)]
idle = reader_p95(); stop = threading.Event(); th = threading.Thread(target=ingest, args=(stop,)); th.start(); time.sleep(0.3)
busy = reader_p95(); stop.set(); th.join()
res.append(dict(id="concurrency.reader_p95_idle_vs_ingest", area="UI", budget=20, med_ms=round(idle, 2), max_ms=round(busy, 2), ok=busy <= 20, flags=[], plan=[]))

fails = [r for r in res if not r["ok"]]
print(f"{'query':40} {'area':5} {'med':>8} {'max':>8} {'budget':>6}  status")
for r in res:
    print(f"{r['id']:40} {r['area']:5} {r['med_ms']:8} {r['max_ms']:8} {r['budget']:6}  {'OK' if r['ok'] else 'FAIL'}" + ("" if r["ok"] or not r["flags"] else "  ← " + " | ".join(r["flags"])[:150]))
print(f"\n{len(res) - len(fails)}/{len(res)} within budget with index-backed plans")
if OUT: json.dump(res, open(OUT, "w"), indent=1)
