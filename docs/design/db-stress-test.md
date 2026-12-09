# PaperPath DB Stress Test (2026-11-24)

**Goal:** prove the §10 schema, its indexes and its hot queries before Phase 0 turns them into
`sql/migrations/0001_init.sql`, so no phase builds on a sub-optimal design.

**Result:** the v1 schema, transcribed directly from the plan, failed **28 of 51** checks: missing
indexes, wrong vector semantics, a search query 5× over budget, and two foreign-key designs that made
deletes impossible. The fixed draft passes every check that matters. The few remaining flags are
deliberate plans (explained below). The draft DDL has **no unindexed foreign-key columns and no foreign
key without an explicit `ON DELETE`**.

| Artifact | Path |
|---|---|
| Final draft DDL (portable) | `docs/design/db/0001_init.draft.sql` |
| Final draft DDL (SQLite-only: FTS5, sqlite-vec, triggers) | `docs/design/db/0001_init.sqlite.draft.sql` |
| Harness: data generator, query suite, v1/v2 schemas, raw results | `docs/design/db/stress/` |

---

## 1. Setup

- **Engine:** SQLite 3.42 (Python 3.10's bundled build; the app's Python 3.12 bundles a newer one), **sqlite-vec 0.1.9**, FTS5. WAL, `synchronous=NORMAL`, `foreign_keys=ON`, 64 MB page cache, 256 MB mmap.
- **Machine:** Apple Silicon laptop, local SSD.
- **Data: a heavy user after about 3 years** (deliberately pessimistic):

| Data | Rows | Why this size |
|---|---:|---|
| papers (metadata) | 60,000 | ~150 path builds × 300-paper candidate pools, plus the library |
| citations | 1,500,000 | induced pool subgraphs, power-law degree |
| paper_files / chunks / sections / bib entries | 2,500 / 250,000 / 37,500 / 100,000 | the library: 2,500 PDFs × 100 chunks |
| chunk vectors (384-d) | 100,000 | 1,000 files embedded (projected linearly to 250k) |
| concepts / paper_concepts / concept_edges | 15k / 120k / 50k | |
| paths / nodes / candidate pool | 150 / 2,250 / 45,000 | |
| annotations / threads / conversation entries | 60k / 12k / 150k | |
| quizzes / questions / sessions / attempts | 2.5k / 17.5k / 3.5k / 24.5k | |
| review cards / logs | 25k / 250k | |
| activity events / days | 400k / 1,100 | |
| jobs / job events / agent runs / http cache | 6k / 600k / 120k / 80k | |

- **Suite:** 45 queries, each taken from a real screen, agent tool or background job in the plan. For each one we record the median and max over 15 runs, plus the `EXPLAIN QUERY PLAN`. A query is flagged if its plan contains a table `SCAN` or a `TEMP B-TREE`. Also tested:
  - delete cascades under `foreign_keys=ON`, run inside a savepoint and rolled back;
  - a large retention prune;
  - heartbeat write throughput, at one transaction per event as the API does it;
  - reader latency while an ingest writer runs.
- **Budgets:** UI ≤ 20–30 ms, agent tools ≤ 50 ms (whole-library vector search ≤ 150 ms), background ≤ 100–300 ms, cascades ≤ 50–200 ms.
- **Data caveat:** the synthetic text uses a ~40-word vocabulary, so every full-text query matches almost every row. That makes FTS timings **worst-case**; real text is far more selective.

---

## 2. Findings and fixes

| # | Finding (v1) | Evidence | Fix (in the draft DDL) |
|---|---|---|---|
| F1 | **Per-paper keyword search scanned the whole corpus.** The FTS match runs across all 250k chunks, then filters by paper. | `tool.search_paper_fts` **256 ms** | Chunk ids are allocated **contiguously per file** at ingest (`paper_files.chunk_lo/chunk_hi`), and the query adds `rowid BETWEEN lo AND hi`, which FTS5 applies inside the index. → **15 ms** (worst-case vocabulary) |
| F2 | **Per-paper vector search returned wrong results.** KNN picked the global top-8, *then* filtered to the paper, which usually leaves 0 rows. It was also slow. | `tool.search_paper_vec` **96 ms**, mostly empty | `vec0 … paper_file_n integer partition key`: exact per-paper KNN. → **0.08 ms** |
| F3 | **A partition-key trap in sqlite-vec.** It reserves 1,024 vector slots per partition, so with ~100 chunks per paper about 90% of the space is wasted (~1.5 GB at full scale). | 5% build: 75 MB of vectors for 5k chunks | `chunk_size=128` on the vec0 table |
| F4 | **Whole-library semantic search grows linearly.** Brute-force KNN over every chunk. | 96–117 ms at 100k chunks, projected ~240+ ms at 250k | Two stages: `vec_library_papers` (one SPECTER2 vector per library paper, **0.8 ms** for 2,500), then per-paper chunk KNN (F2). Never KNN over all chunks. |
| F5 | **Deleting a path was impossible.** FKs without an `ON DELETE` (`quizzes.path_node_id`, `threads.path_id`, …) made `DELETE` fail. | `cascade.delete_path`: *FOREIGN KEY constraint failed* | Every FK now has an explicit `ON DELETE` (CASCADE / SET NULL / RESTRICT). → **17.6 ms** |
| F6 | **Deleting a conversation was impossible.** `threads.conversation_id` had no delete rule. | *FOREIGN KEY constraint failed* | `threads.conversation_id … ON DELETE CASCADE`. → **0.3 ms** |
| F7 | **Unindexed FK child columns made every cascade scan its child tables.** | deleting a paper **569 ms**, deleting a review card **130 ms** | **Rule: every FK column leads an index** (checked automatically, §4). → 46 ms / 0.3 ms |
| F8 | **Missing lookup indexes** on the reader, quiz, review and concept screens. | `review.logs_for_card` 21 ms, `conv.entries_for_conversation` **182 ms**, `reader.bib_entries` 3.9 ms, `concept_detail` 3.4 ms, plus 8 more | Composite indexes that match each query's filter and sort, e.g. `(card_id, reviewed_at)`, `(paper_file_id, idx)`, `(quiz_id, attempt_no)`, `(concept_id, paper_id)`. → all **≤ 0.03 ms** |
| F9 | **The resolver's title match scanned all 60k papers.** | `resolver.by_title_year` **47 ms** (called once per imported PDF and per followed reference) | A stored `title_norm` column plus an index on `(title_norm, year)`. → **0.00 ms** |
| F10 | **Sorting on a value inside JSON.** "Why not X?" sorted by `json_extract(score_breakdown_json)`, so it scanned and sorted. | 1.7 ms (and grows with pool size) | The score moved to a real `candidate_pool.score` column; the table is keyed `(path_id, paper_id)`, `WITHOUT ROWID`, with an index on `(path_id, is_selected, score DESC)`. → 0.02 ms |
| F11 | **Cache purge evaluated a date expression on every row.** | 124 ms | A stored `expires_at` column with an index. → 1.8 ms |
| F12 | **A `messages` table duplicated the conversation store.** | 56 MB of duplicate text; two sources of truth | The table is dropped. Thread display reads the pydantic-ai conversation store (history walk **0.03 ms**). What the store can't hold, the "required reading" chips, goes in `thread_turn_refs` keyed by entry id. |
| F13 | **Agent traces were 25% of the database file.** They sat inline in `agent_runs` (470 MB at 120k runs), which slowed every scan of that table. | dbstat | Moved to `agent_run_traces(trace_zlib BLOB)`, zlib-compressed (≥3.6× smaller even on synthetic text), with its own retention (30 days or 500 MB) |
| F14 | **Indexing all known papers made library search slower.** A first fix indexed all 60k known papers in FTS, which made the Library search *slower* than v1's `LIKE` (79 ms vs 0.29 ms, since the library is only 2,500 rows). | v2 run | `library_fts` indexes **library papers only**, maintained by triggers on `is_in_library`. → **2.5 ms**, with ranked title and abstract search. Searching papers outside the library goes to S2/arXiv anyway. |
| F15 | **Composite-key tables carried a redundant rowid** (citations, paper_concepts, concept_edges, candidate_pool). | Citations: 63 MB across the table plus 2 indexes | `WITHOUT ROWID`, plus a covering reverse index `(cited_id, citing_id)` for forward expansion |
| F16 | **The paths list sorted after grouping.** `GROUP BY` blocked the `(status, updated_at)` index. | temp B-tree | Count with correlated subqueries; the plan becomes `SEARCH … USING INDEX ix_paths_status_updated_at` (0.11 ms) |
| F17 | **"Remove from library" was the wrong operation.** v1 deleted the `papers` row, which paths, citations and quizzes still reference. | design | "Remove from library" deletes the **paper file(s)** (which cascades chunks, sections, bib entries, and FTS/vec rows through triggers) plus that paper's reading data. The **metadata row stays.** `path_nodes.paper_id` and `quizzes.paper_id` are `RESTRICT`. → **15.5 ms** |
| F18 | **The vector partition key must be an integer**, but file ids were ULID text. | sqlite-vec constraint | `paper_files.id` is now `INTEGER PRIMARY KEY`, like the other tables that back virtual tables |

**These are already fine and stay as they are:**
- **Heartbeat writes:** 0.05–0.5 ms per committed insert. No batching needed.
- **Reader latency during heavy ingest (WAL):** p95 0.13 ms.
- **Citation queries:** the co-citation query is 0.35 ms, and the 300-paper induced subgraph is 38 ms.
- **Streak rollover** (14-day group-by): 0.4 ms.
- **Prune of 30-day-old agent runs:** 369 ms in a single transaction. Phase 0 batches it into chunks of 1,000 rows, so the writer is never blocked for more than about 10 ms.

### Remaining flags (deliberate, not defects)

| Query | Flag | Why it's fine |
|---|---|---|
| `library.page1_recent` | `SCAN … USING INDEX ix_paper_files_created_at` | Walks the index in order and stops at `LIMIT 50` (0.11 ms) |
| `jobs.active` | `SCAN … USING INDEX ix_jobs_active` | Scans a *partial* index that only holds queued and running jobs (a handful of rows) |
| `path.concept_map_nodes` | temp B-tree for `DISTINCT` | Sorts about 100 rows for one path (0.15 ms) |
| `pathbuilder.backward_cocited` | temp B-tree for `GROUP BY` | The grouping itself is the computation (0.35 ms) |

---

## 3. Before → after (every check that changed)

| Query | Area | v1 ms | final ms | Budget |
|---|---|---:|---:|---:|
| `tool.search_paper_fts` | tool | 255.96 | 15.28 | 50 |
| `tool.search_paper_vec` | tool | 96.45 (wrong rows) | 0.08 | 50 |
| library-wide semantic search | tool | 96–117 (projected 240+) | 0.79 + per-paper KNN | 150 |
| `conv.entries_for_conversation` | bg | 181.8 | 0.01 | 20 |
| `cache.purge_expired_count` | bg | 124.1 | 1.77 | 100 |
| `resolver.by_title_year` | bg | 46.89 | 0.00 | 5 |
| `review.logs_for_card` | UI | 20.86 | 0.01 | 20 |
| `reader.thread_messages` | UI | 7.53 | 0.00 | 20 |
| `reader.bib_entries` | UI | 3.87 | 0.03 | 20 |
| `path.concept_detail_papers` | UI | 3.44 | 0.01 | 20 |
| `review.cards_for_concept` | bg | 1.94 | 0.00 | 20 |
| `path.why_not_candidates` | UI | 1.74 | 0.02 | 20 |
| `reader.outline` | UI | 1.32 | 0.01 | 20 |
| `quiz.attempts_for_session` | UI | 1.18 | 0.01 | 20 |
| `library.title_search` | UI | 0.29 (LIKE, unranked) | 2.52 (FTS, ranked, abstracts) | 30 |
| `cascade.delete_library_paper` | write | 569.1 | 46.0 | 200 |
| `cascade.remove_from_library` | write | — | 15.5 | 200 |
| `cascade.delete_path` | write | **failed (FK)** | 17.6 | 200 |
| `cascade.delete_review_card` | write | 130.2 | 0.3 | 50 |
| `cascade.delete_conversation` | write | **failed (FK)** | 0.3 | 50 |

Raw per-query results, with full query plans: `docs/design/db/stress/v1.json` and `v2.json`.

---

## 4. Database rules every phase must follow

1. **Every FK column leads an index, and every FK declares `ON DELETE`.** CI checks this automatically with `PRAGMA foreign_key_list` / `index_list`; the audit script is in the stress harness.
2. **Never sort or filter on a value inside JSON.** If a query orders or filters by it, it gets its own column.
3. **Composite-key link tables are `WITHOUT ROWID`,** with a reverse covering index when both directions are queried.
4. **Large, rarely read blobs live in their own table** (traces, raw HTTP bodies) with a retention policy, never inline in a hot table.
5. **Retention, enforced by a nightly job, in batches of 1,000:**
   - agent traces: 30 days or 500 MB;
   - job events of finished jobs: 30 days;
   - HTTP cache: by `expires_at`, plus a 300 MB LRU cap;
   - review logs and activity events: kept for good, because they are small and are your history.
6. **Vectors:**
   - one vec0 table per embedding model and dimension;
   - per-paper vectors use `partition key` with a `chunk_size` near the typical chunks per paper;
   - library-wide search is two-stage (papers first, then chunks within the top papers).
7. **Keyword search uses rowid ranges per file;** chunk ids are allocated contiguously in the file's ingest transaction.
8. **External-content FTS and vec tables are kept in sync by triggers** that live in the SQLite migration companion files.
9. **Every hot query is registered in `tests/perf/queries.py`.** CI runs the suite on a **10%-scale generated DB** and **fails on any new `SCAN` or `TEMP B-TREE`** in a registered query's plan, unless it's whitelisted with a reason as in the table above, or on a 3× timing regression. Each phase adds its new queries to the registry.
10. **Any phase that adds tables re-runs the full-scale stress test** before its migration is merged.

## 5. Changes made while building Phase 0 (W3)
Turning the draft into `sql/migrations/0001_init.sql` exposed four more issues. They are fixed, and the
perf gate (`tests/perf/`, run on the real migrations) passes at 10% **and** at full scale.
- **12 tables from PLAN §10.3 were missing from the stress test:** `settings`, `providers`, `role_routing`, `job_steps`, `embed_models`, `impl_exercises`, `impl_workspaces`, `impl_runs`, `runners`, `datasets`, `dataset_subsets`, `spend_ledger`. They are added with the same rules (indexed FKs, explicit `ON DELETE`, partial unique indexes for the single "default" row). `impl_runs.runner_id` is `RESTRICT`: a runner that has runs gets archived, not deleted, so the RunPod orphan sweep can still reach it. Their hot queries are registered in the gate.
- **`path_edges` had no primary key.** The generated SQLModel mirror caught it. It is now keyed `(src, dst, kind)`, `WITHOUT ROWID`.
- **Conversations: entries are shared by forks.** pydantic-ai's `ConversationStore` keeps each message once, and a fork shares its parent's entries. The draft's `conversation_entries.conversation_id … ON DELETE CASCADE` would have deleted entries a fork still uses. Entries now belong to a **lineage** (the root conversation id, inherited by forks). Deleting a conversation sweeps only the entries no remaining conversation of that lineage reaches. This is a contract test against real agent runs (`tests/backend/db/test_conversation_store.py`).
- **Guards added as tests:** every table has a primary key, index names follow `ix_`/`uq_`, the snapshot and the SQLModel mirror are in sync, and the FK audit runs.

## 6. Open items for later phases
- **Quantised chunk vectors.** int8 vectors would cut the 250k-chunk vector table from about 470 MB to about 120 MB. Recall needs measuring on real embeddings in Phase 1 before we switch.
- **Retest FTS timings on real text.** The synthetic data is worst case; real papers will be faster. Re-measure in Phase 1.
- **Postgres port.** The portable DDL is already in the dialect-neutral subset. The SQLite companion file maps to `tsvector` + GIN (FTS) and pgvector + HNSW (vectors).
