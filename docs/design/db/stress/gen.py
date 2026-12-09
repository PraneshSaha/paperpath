"""Build a PaperPath DB at heavy-user scale. Usage: gen.py <schema.sql> <extras.sql> <out.db> [scale]"""
import json, random, sqlite3, struct, sys, time, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "pylib"))
import sqlite_vec

schema, extras, out = sys.argv[1], sys.argv[2], sys.argv[3]
S = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
R = random.Random(42)
N = dict(papers=60000, cites=1_500_000, files=2500, chunks_per_file=100, vec_files=1000, sections_per_file=15,
         bib_per_file=40, concepts=15000, pc=120000, cedges=50000, paths=150, nodes_per_path=15, pool_per_path=300,
         annotations=60000, threads=12000, entries=150000, quizzes=2500, qpq=7, cards=25000, rlogs=250000,
         activity=400000, days=1100, jobs=6000, job_events=600000, agent_runs=120000, http=80000)
N = {k: max(1, int(v * S)) for k, v in N.items()}
WORDS = ("region proposal convolutional feature map pooling anchor bounding box regression detector transformer "
         "attention query matching loss training inference backbone pyramid scale object instance mask segmentation "
         "classification softmax gradient network layer image dataset benchmark accuracy precision recall").split()
def text(n): return " ".join(R.choice(WORDS) for _ in range(n))
def ulid(i, prefix="0"): return f"{prefix}{i:015d}"
def ts(day, sec=0): return f"2024-{1 + (day // 28) % 12:02d}-{1 + day % 28:02d}T{(sec // 3600) % 24:02d}:{(sec // 60) % 60:02d}:00Z"
def dayname(d):  # monotonically increasing ISO days from 2023-12-01
    import datetime; return (datetime.date(2023, 12, 1) + datetime.timedelta(days=d)).isoformat()

if os.path.exists(out): os.remove(out)
c = sqlite3.connect(out); c.enable_load_extension(True); sqlite_vec.load(c)
c.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=OFF;")
c.executescript(open(schema).read()); c.executescript(open(extras).read())
cols = {r[1] for r in c.execute("PRAGMA table_info(papers)")}
tbl_exists = lambda n: c.execute("select 1 from sqlite_master where name=?", (n,)).fetchone() is not None
t0 = time.time(); now = "2026-11-24T10:00:00Z"
ins = lambda t, rows: c.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows) if rows else None
def insd(t, dicts):
    if not dicts: return
    keys = list(dicts[0]); c.executemany(f"INSERT INTO {t} ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})", [tuple(d[k] for k in keys) for d in dicts])

# papers
rows = []
for i in range(1, N["papers"] + 1):
    t = text(9).title()
    d = dict(id=i, s2_id=f"s2{i:08x}", arxiv_id=f"{1100 + i % 1400}.{i:05d}" if i % 3 else None, doi=f"10.1/{i}" if i % 2 else None,
             openalex_id=f"W{i}", title=t, abstract=text(120), year=2000 + i % 26, venue="CVPR", authors_json=json.dumps(["A", "B"]),
             citation_count=int(R.paretovariate(1.2) * 10), influential_citation_count=R.randint(0, 50), tldr=text(20),
             oa_pdf_url=None, fields_json="[]", metadata_fetched_at=now, created_at=ts(i % 1000), updated_at=ts(i % 1000))
    if "title_norm" in cols: d["title_norm"] = t.lower(); d["is_in_library"] = int(i <= N["files"])
    rows.append(d)
insd("papers", rows)
# citations: preferential attachment-ish; citing > cited
seen = set(); rows = []
while len(rows) < N["cites"]:
    a = R.randint(2, N["papers"]); b = min(a - 1, int(R.paretovariate(0.9)) if R.random() < .5 else R.randint(1, a - 1))
    if b < 1 or (a, b) in seen: continue
    seen.add((a, b)); rows.append((a, b, int(R.random() < .1), None, None))
ins("citations", rows); del seen
# files, sections, chunks, bib
fcols = [r[1] for r in c.execute("PRAGMA table_info(paper_files)")]
files = [dict(id=ulid(i, "F"), paper_id=i, path=f"/lib/{i}.pdf", source=R.choice(["managed", "watched", "upload"]), sha256=f"{i:064x}",
              arxiv_version=1, size=10**6, page_count=12, parse_status="parsed", parse_error=None, parsed_at=now, created_at=ts(i % 1000, i), chunk_lo=(i - 1) * N["chunks_per_file"] + 1, chunk_hi=i * N["chunks_per_file"]) for i in range(1, N["files"] + 1)]
insd("paper_files", [{k: v for k, v in f.items() if k in fcols} for f in files])
secs, chunks, bibs, vec = [], [], [], []
cid = 0
for fi, f in enumerate(files):
    for s in range(N["sections_per_file"]): secs.append((f"{f['id']}S{s:02d}", f["id"], s, text(3), 1, s, s + 1, 0, 0))
    for k in range(N["chunks_per_file"]):
        cid += 1; chunks.append((cid, f["id"], f"{f['id']}S{k * N['sections_per_file'] // N['chunks_per_file']:02d}", 1 + k // 9, text(60), 0, 0))
    for b in range(N["bib_per_file"]): bibs.append((f"{f['id']}B{b:02d}", f["id"], f"[{b + 1}]", text(12), R.randint(1, N["papers"]), 9, None, .9))
ins("sections", secs); ins("chunks", chunks); ins("bib_entries", bibs)
c.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
if tbl_exists("papers_fts"): c.execute("INSERT INTO papers_fts(papers_fts) VALUES('rebuild')")
vcols = [r[1] for r in c.execute("PRAGMA table_info(vec_chunks)")] if c.execute("select 1 from sqlite_master where name='vec_chunks'").fetchone() else []
fvec = lambda: struct.pack("384f", *[R.uniform(-1, 1) for _ in range(384)])
batch = []
for ch in chunks:
    if int(ch[1][1:]) > N["vec_files"]: break
    batch.append((ch[0], fvec(), int(ch[1][1:])) if "paper_file_n" in vcols else (ch[0], fvec()))
    if len(batch) == 5000:
        c.executemany(f"INSERT INTO vec_chunks(rowid, embedding{', paper_file_n' if 'paper_file_n' in vcols else ''}) VALUES (?,?{',?' if 'paper_file_n' in vcols else ''})", batch); batch = []
if batch: c.executemany(f"INSERT INTO vec_chunks(rowid, embedding{', paper_file_n' if 'paper_file_n' in vcols else ''}) VALUES (?,?{',?' if 'paper_file_n' in vcols else ''})", batch)
del chunks
# concepts
ins("concepts", [(i, f"concept {i}", "[]", text(15), now) for i in range(1, N["concepts"] + 1)])
seen = set(); rows = []
while len(rows) < N["pc"]:
    k = (R.randint(1, 15000 if N["papers"] > 15000 else N["papers"]), R.randint(1, N["concepts"]), R.choice(["introduces", "uses", "improves"]))
    if k in seen: continue
    seen.add(k); rows.append(k + (text(8),))
ins("paper_concepts", rows)
seen = set(); rows = []
while len(rows) < N["cedges"]:
    k = (R.randint(1, N["concepts"]), R.randint(1, N["concepts"]), "prerequisite")
    if k in seen or k[0] == k[1]: continue
    seen.add(k); rows.append(k + (1.0,))
ins("concept_edges", rows)
ins("concept_mastery", [(i, R.random(), 3, now) for i in range(1, N["concepts"] // 3)])
# jobs, paths
ins("jobs", [(ulid(i, "J"), R.choice(["path_build", "parse", "download", "impl_run"]), "succeeded", 1.0, "done", "{}", "{}", None, None, ts(i % 1000), ts(i % 1000), ts(i % 1000)) for i in range(N["jobs"])])
pcols = [r[1] for r in c.execute("PRAGMA table_info(paths)")]
paths = []
for i in range(N["paths"]):
    d = dict(id=ulid(i, "P"), title=f"Path {i}", input_kind="text", input_json="{}", depth="standard", topic_spec_json="{}",
             status=R.choice(["ready", "ready", "completed", "archived"]), build_job_id=ulid(i, "J"), parent_path_id=None, extension_kind=None,
             completed_at=None, archived_at=None, created_at=ts(i * 7), updated_at=ts(i * 7))
    paths.append({k: v for k, v in d.items() if k in pcols})
insd("paths", paths)
ncols = [r[1] for r in c.execute("PRAGMA table_info(path_nodes)")]
nodes, edges, pool = [], [], []
cpcols = [r[1] for r in c.execute("PRAGMA table_info(candidate_pool)")]
for pi, p in enumerate(paths):
    ids = R.sample(range(1, 15000), N["nodes_per_path"])
    for k, pid in enumerate(ids):
        d = dict(id=f"{p['id']}N{k:02d}", path_id=p["id"], paper_id=pid, kind="paper", stage_idx=k // 4, stage_title="s", order_idx=k,
                 is_on_spine=int(k % 4 != 3), is_anchor=0, branch_of=None, rationale=text(30), focus_json="{}",
                 score_breakdown_json=json.dumps({"total": R.random()}), implementability="full", is_impl_override=0, dataset_spec_json=None,
                 status=R.choice(["done", "available", "locked"]), score=R.random())
        nodes.append({kk: v for kk, v in d.items() if kk in ncols})
        if k: edges.append((p["id"], f"{p['id']}N{k - 1:02d}", f"{p['id']}N{k:02d}", "cites"))
        if k > 1: edges.append((p["id"], f"{p['id']}N{k - 2:02d}", f"{p['id']}N{k:02d}", "concept"))
    for pid in R.sample(range(1, N["papers"]), N["pool_per_path"]):
        d = dict(path_id=p["id"], paper_id=pid, score_breakdown_json=json.dumps({"total": R.random(), "rel": R.random()}), is_selected=0, reason=text(10), score=R.random())
        pool.append({kk: v for kk, v in d.items() if kk in cpcols})
insd("path_nodes", nodes); ins("path_edges", edges); insd("candidate_pool", pool)
# reading
lib_papers = list(range(1, N["files"] + 1))
ins("annotations", [(ulid(i, "A"), R.choice(lib_papers), "sha", "highlight", "key", None, R.randint(1, 12), "[]", text(15), "", "", 0, None, None, 0, ts(i % 1000), ts(i % 1000)) for i in range(N["annotations"])])
ins("conversations", [(ulid(i, "C"), ulid(i * 12 + 11, "E"), "thread", None, None, "t", "{}", "{}", None, "[]", "r1", 1, ts(i % 1000)) for i in range(N["threads"])])
ins("conversation_entries", [(ulid(i, "E"), ulid(i // 12, "C"), ulid(i - 1, "E") if i % 12 else None, "message", json.dumps({"parts": [{"content": text(200)}]}), ts(i % 1000)) for i in range(N["entries"])])
ins("threads", [(ulid(i, "T"), R.choice(lib_papers), None, R.choice(paths)["id"], "t", ulid(i, "C"), ts(i % 1000), ts(i % 1000)) for i in range(N["threads"])])
if tbl_exists("messages"): ins("messages", [(ulid(i, "M"), ulid(i // 6, "T"), "assistant", text(80), "[]", None, ts(i % 1000)) for i in range(N["threads"] * 6)])
ins("reading_progress", [(p, 3, 9, "[]", 600, None) for p in lib_papers])
# quizzes
ins("quizzes", [(ulid(i, "Q"), nodes[i % len(nodes)]["id"], nodes[i % len(nodes)]["paper_id"], "paper", "graded", R.random(), ts(i % 1000), ts(i % 1000)) for i in range(N["quizzes"])])
ins("quiz_questions", [(ulid(i, "QQ"), ulid(i // N["qpq"], "Q"), i % N["qpq"], "mcq", text(20), "[]", "{}", "", R.randint(1, N["concepts"]), 2) for i in range(N["quizzes"] * N["qpq"])])
ins("quiz_sessions", [(ulid(i, "QS"), ulid(i % N["quizzes"], "Q"), 1 + i // N["quizzes"], R.random(), ts(i % 1000), ts(i % 1000)) for i in range(int(N["quizzes"] * 1.4))])
ins("quiz_attempts", [(ulid(i, "QA"), ulid(i // N["qpq"], "QS"), ulid(i % (N["quizzes"] * N["qpq"]), "QQ"), text(30), R.random(), text(20), None, ts(i % 1000)) for i in range(int(N["quizzes"] * 1.4) * N["qpq"])])
ins("review_cards", [(ulid(i, "R"), "quiz", "x", R.randint(1, N["concepts"]), text(20), text(40), "{}", dayname(R.randint(0, 1200)) + "T00:00:00Z", int(R.random() < .05), ts(i % 1000)) for i in range(N["cards"])])
ins("review_logs", [(ulid(i, "RL"), ulid(R.randrange(N["cards"]), "R"), "good", text(20), R.random(), ts(i % 1000)) for i in range(N["rlogs"])])
# habit
rows = []
for i in range(N["activity"]):
    d = int(i * N["days"] / N["activity"])
    rows.append((ulid(i, "V"), dayname(d) + "T10:00:00Z", dayname(d), 330, "reading_minute", 1.0, f"hb:{i}", R.choice(lib_papers), None, None))
ins("activity_events", rows)
ins("daily_stats", [(dayname(d), 330, R.uniform(5, 40), 25, int(R.random() < .7), 0) for d in range(N["days"])])
# system
ins("job_events", [(ulid(i, "JE"), ulid(i % N["jobs"], "J"), ts(i % 1000), "info", text(10), "{}") for i in range(N["job_events"])])
acols = [r[1] for r in c.execute("PRAGMA table_info(agent_runs)")]
trace = json.dumps({"events": [text(30) for _ in range(10)]})
insd("agent_runs", [{k: v for k, v in dict(id=ulid(i, "AR"), agent=R.choice(["reader_qa", "quiz_gen", "quiz_grade", "concept", "pedagogy"]), role="r", provider_id="claude_code", model="m",
      status="ok", input_tokens=1000, output_tokens=300, cost_usd=0.0, duration_ms=3000, trace_json=trace, error=None, created_at=ts(i % 1000, i)).items() if k in acols} for i in range(N["agent_runs"])])
if "agent_run_traces" in {r[0] for r in c.execute("select name from sqlite_master")}:
    ins("agent_run_traces", [(ulid(i, "AR"), trace) for i in range(N["agent_runs"])])
hcols = [r[1] for r in c.execute("PRAGMA table_info(http_cache)")]
body = json.dumps({"data": [text(40) for _ in range(5)]})
insd("http_cache", [{k: v for k, v in dict(key=f"s2:/paper/{i}", source="s2", body_json=body, status=200, fetched_at=ts(i % 1000), ttl_s=604800, expires_at=ts(i % 1000 + 7)).items() if k in hcols} for i in range(N["http"])])
c.commit(); c.execute("ANALYZE"); c.commit(); c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
print(json.dumps({"build_s": round(time.time() - t0, 1), "db_mb": round(os.path.getsize(out) / 2**20)}))
