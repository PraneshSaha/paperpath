-- 0001_init — PaperPath initial schema (portable part).
-- Stress-tested 2026-11-24: docs/design/db-stress-test.md. SQLite-only objects: sql/migrations/sqlite/0001_init.sql
-- Never edit an applied migration; add a new numbered file instead.
-- Rule: every FK column is indexed; every FK has an explicit ON DELETE.
-- Conventions: TEXT/INTEGER/REAL only, *_json TEXT, *_at ISO-8601 UTC TEXT, is_/has_ INTEGER 0/1

-- library ---------------------------------------------------------------
CREATE TABLE papers (
  id INTEGER PRIMARY KEY,
  s2_id TEXT, arxiv_id TEXT, doi TEXT, openalex_id TEXT,
  title TEXT NOT NULL, abstract TEXT, year INTEGER, venue TEXT, authors_json TEXT,
  citation_count INTEGER, influential_citation_count INTEGER, tldr TEXT, oa_pdf_url TEXT,
  fields_json TEXT, metadata_fetched_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  title_norm TEXT NOT NULL DEFAULT '',          -- lowercased, punctuation-stripped, for resolver matching
  is_in_library INTEGER NOT NULL DEFAULT 0       -- denormalised: has at least one paper_file
);
CREATE INDEX ix_papers_title_norm_year ON papers(title_norm, year);
CREATE UNIQUE INDEX uq_papers_s2_id ON papers(s2_id);
CREATE UNIQUE INDEX uq_papers_arxiv_id ON papers(arxiv_id);
CREATE UNIQUE INDEX uq_papers_doi ON papers(doi);
CREATE UNIQUE INDEX uq_papers_openalex_id ON papers(openalex_id);

CREATE TABLE paper_files (
  id INTEGER PRIMARY KEY,                        -- integer: it is the vec0 partition key
  paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  path TEXT NOT NULL, source TEXT NOT NULL, sha256 TEXT NOT NULL, arxiv_version INTEGER,
  size INTEGER, page_count INTEGER, parse_status TEXT NOT NULL, parse_error TEXT,
  parsed_at TEXT, created_at TEXT NOT NULL,
  chunk_lo INTEGER, chunk_hi INTEGER             -- contiguous chunk id range → FTS rowid-range filter
);
CREATE INDEX ix_paper_files_created_at ON paper_files(created_at);
CREATE UNIQUE INDEX uq_paper_files_path ON paper_files(path);
CREATE INDEX ix_paper_files_sha256 ON paper_files(sha256);
CREATE INDEX ix_paper_files_paper_id ON paper_files(paper_id);

CREATE TABLE watched_folders (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, is_recursive INTEGER, is_enabled INTEGER, last_scan_at TEXT);

CREATE TABLE citations (
  citing_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  cited_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  is_influential INTEGER, intents_json TEXT, contexts_json TEXT,
  PRIMARY KEY (citing_id, cited_id)
) WITHOUT ROWID;
CREATE INDEX ix_citations_cited_id_citing_id ON citations(cited_id, citing_id);

CREATE TABLE sections (
  id TEXT PRIMARY KEY, paper_file_id INTEGER NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  idx INTEGER, title TEXT, level INTEGER, page_start INTEGER, page_end INTEGER, char_start INTEGER, char_end INTEGER
);
CREATE INDEX ix_sections_paper_file_id_idx ON sections(paper_file_id, idx);
CREATE TABLE chunks (
  id INTEGER PRIMARY KEY, paper_file_id INTEGER NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  section_id TEXT REFERENCES sections(id) ON DELETE SET NULL, page INTEGER, text TEXT NOT NULL,
  char_start INTEGER, char_end INTEGER
);
CREATE INDEX ix_chunks_paper_file_id_page ON chunks(paper_file_id, page);
CREATE INDEX ix_chunks_section_id ON chunks(section_id);

CREATE TABLE bib_entries (
  id TEXT PRIMARY KEY, paper_file_id INTEGER NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  marker TEXT, raw_text TEXT, resolved_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  dest_page INTEGER, dest_rect_json TEXT, confidence REAL
);
CREATE INDEX ix_bib_entries_paper_file_id ON bib_entries(paper_file_id);
CREATE INDEX ix_bib_entries_resolved_paper_id ON bib_entries(resolved_paper_id);

CREATE TABLE embed_models (name TEXT PRIMARY KEY, dim INTEGER NOT NULL, table_suffix TEXT NOT NULL UNIQUE,
  is_active INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);   -- switching model → re-embed job
CREATE UNIQUE INDEX uq_embed_models_active ON embed_models(is_active) WHERE is_active = 1;

-- concepts --------------------------------------------------------------
CREATE TABLE concepts (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, aliases_json TEXT, description TEXT, created_at TEXT);
CREATE TABLE paper_concepts (
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  role TEXT NOT NULL, evidence TEXT, PRIMARY KEY (paper_id, concept_id, role)
) WITHOUT ROWID;
CREATE INDEX ix_paper_concepts_concept_id ON paper_concepts(concept_id, paper_id);
CREATE TABLE concept_edges (
  src INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  dst INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, weight REAL, PRIMARY KEY (src, dst, kind)
) WITHOUT ROWID;
CREATE INDEX ix_concept_edges_dst ON concept_edges(dst, src);
CREATE TABLE concept_mastery (concept_id INTEGER PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE, mastery REAL, n_obs INTEGER, updated_at TEXT);

-- paths -----------------------------------------------------------------
CREATE TABLE jobs (
  id TEXT PRIMARY KEY, kind TEXT, status TEXT, progress REAL, stage TEXT, payload_json TEXT, result_json TEXT,
  error TEXT, parent_id TEXT REFERENCES jobs(id) ON DELETE CASCADE, created_at TEXT, started_at TEXT, ended_at TEXT
);
CREATE INDEX ix_jobs_active ON jobs(created_at) WHERE status IN ('queued','running');
CREATE INDEX ix_jobs_parent_id ON jobs(parent_id);
CREATE TABLE paths (
  id TEXT PRIMARY KEY, title TEXT, input_kind TEXT, input_json TEXT, depth TEXT, topic_spec_json TEXT,
  status TEXT, build_job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL, parent_path_id TEXT REFERENCES paths(id) ON DELETE SET NULL,
  extension_kind TEXT, completed_at TEXT, archived_at TEXT, created_at TEXT, updated_at TEXT
);
CREATE INDEX ix_paths_status_updated_at ON paths(status, updated_at);
CREATE INDEX ix_paths_build_job_id ON paths(build_job_id);
CREATE INDEX ix_paths_parent_path_id ON paths(parent_path_id);
CREATE TABLE path_nodes (
  id TEXT PRIMARY KEY, path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  paper_id INTEGER REFERENCES papers(id) ON DELETE RESTRICT, kind TEXT, stage_idx INTEGER, stage_title TEXT, order_idx INTEGER,
  is_on_spine INTEGER, is_anchor INTEGER, branch_of TEXT REFERENCES path_nodes(id) ON DELETE SET NULL, rationale TEXT, focus_json TEXT,
  score_breakdown_json TEXT, implementability TEXT, is_impl_override INTEGER, dataset_spec_json TEXT, status TEXT
);
CREATE INDEX ix_path_nodes_path_id_order_idx ON path_nodes(path_id, order_idx);
CREATE INDEX ix_path_nodes_paper_id ON path_nodes(paper_id);
CREATE INDEX ix_path_nodes_branch_of ON path_nodes(branch_of);
CREATE TABLE path_edges (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  src TEXT NOT NULL REFERENCES path_nodes(id) ON DELETE CASCADE,
  dst TEXT NOT NULL REFERENCES path_nodes(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                      -- spine | branch | bridge
  PRIMARY KEY (src, dst, kind)
) WITHOUT ROWID;
CREATE INDEX ix_path_edges_path_id ON path_edges(path_id);
CREATE INDEX ix_path_edges_dst ON path_edges(dst);
CREATE TABLE open_problems (id TEXT PRIMARY KEY, path_id TEXT REFERENCES paths(id) ON DELETE CASCADE, statement TEXT, sources_json TEXT, attacked_by_json TEXT, is_revealed INTEGER);
CREATE INDEX ix_open_problems_path_id ON open_problems(path_id);
CREATE TABLE candidate_pool (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE, paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  score REAL NOT NULL, score_breakdown_json TEXT, is_selected INTEGER, reason TEXT,   -- score promoted out of JSON for ORDER BY
  PRIMARY KEY (path_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX ix_candidate_pool_path_sel_score ON candidate_pool(path_id, is_selected, score DESC);
CREATE INDEX ix_candidate_pool_paper_id ON candidate_pool(paper_id);

-- reading & Q&A ---------------------------------------------------------
CREATE TABLE annotations (
  id TEXT PRIMARY KEY, paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE, anchor_sha TEXT,
  kind TEXT, color TEXT, tag TEXT, page INTEGER, rects_json TEXT, quote_exact TEXT, quote_prefix TEXT,
  quote_suffix TEXT, text_offset INTEGER, image_path TEXT, note_md TEXT, is_orphaned INTEGER, created_at TEXT, updated_at TEXT
);
CREATE INDEX ix_annotations_paper_id_page ON annotations(paper_id, page);
-- pydantic-ai ConversationStore backing (db/conversations.py). Entries form a tree shared by a
-- conversation and its forks, so they belong to a LINEAGE (the root conversation id, inherited by forks),
-- not to one conversation. Deleting a conversation sweeps only entries no remaining record of the same
-- lineage reaches (mark-and-sweep scoped to one lineage). parent_id is a tree pointer kept consistent by
-- the store, deliberately without an FK (entries are released by the sweep, never by cascade).
CREATE TABLE conversations (
  conversation_id TEXT PRIMARY KEY, lineage_id TEXT NOT NULL, head_id TEXT, scope TEXT,
  forked_from TEXT, forked_at TEXT, title TEXT, metadata_json TEXT, usage_json TEXT,
  deferred_tool_requests_json TEXT, branches_json TEXT, revision TEXT NOT NULL,
  format_version INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX ix_conversations_scope_updated_at ON conversations(scope, updated_at);
CREATE INDEX ix_conversations_updated_at ON conversations(updated_at);
CREATE INDEX ix_conversations_lineage_id ON conversations(lineage_id);
CREATE TABLE conversation_entries (
  id TEXT PRIMARY KEY, lineage_id TEXT NOT NULL, parent_id TEXT, kind TEXT NOT NULL,
  message_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX ix_conversation_entries_lineage_id ON conversation_entries(lineage_id);
CREATE TABLE threads (
  id TEXT PRIMARY KEY, paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  annotation_id TEXT REFERENCES annotations(id) ON DELETE SET NULL, path_id TEXT REFERENCES paths(id) ON DELETE SET NULL,
  title TEXT, conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE, created_at TEXT, updated_at TEXT
);
CREATE INDEX ix_threads_paper_id_updated_at ON threads(paper_id, updated_at);
CREATE INDEX ix_threads_annotation_id ON threads(annotation_id);
CREATE INDEX ix_threads_path_id ON threads(path_id);
CREATE INDEX ix_threads_conversation_id ON threads(conversation_id);
-- messages table REMOVED: it duplicated conversation_entries. Only what the store can't hold lives here:
CREATE TABLE thread_turn_refs (
  entry_id TEXT PRIMARY KEY REFERENCES conversation_entries(id) ON DELETE CASCADE,
  thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE, refs_json TEXT NOT NULL, agent_run_id TEXT
);
CREATE INDEX ix_thread_turn_refs_thread_id ON thread_turn_refs(thread_id);
CREATE TABLE reading_progress (paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE, last_page INTEGER, max_page INTEGER, pages_seen_json TEXT, active_seconds INTEGER, finished_at TEXT);

-- quizzes & review --------------------------------------------------------
CREATE TABLE quizzes (id TEXT PRIMARY KEY, path_node_id TEXT REFERENCES path_nodes(id) ON DELETE CASCADE, paper_id INTEGER REFERENCES papers(id) ON DELETE RESTRICT, kind TEXT, status TEXT, score REAL, created_at TEXT, completed_at TEXT);
CREATE INDEX ix_quizzes_path_node_id ON quizzes(path_node_id);
CREATE INDEX ix_quizzes_paper_id ON quizzes(paper_id);
CREATE TABLE quiz_questions (id TEXT PRIMARY KEY, quiz_id TEXT REFERENCES quizzes(id) ON DELETE CASCADE, idx INTEGER, qtype TEXT, prompt TEXT, options_json TEXT, answer_key_json TEXT, rubric TEXT, concept_id INTEGER REFERENCES concepts(id) ON DELETE SET NULL, source_page INTEGER);
CREATE INDEX ix_quiz_questions_quiz_id_idx ON quiz_questions(quiz_id, idx);
CREATE INDEX ix_quiz_questions_concept_id ON quiz_questions(concept_id);
CREATE TABLE quiz_sessions (id TEXT PRIMARY KEY, quiz_id TEXT REFERENCES quizzes(id) ON DELETE CASCADE, attempt_no INTEGER, score REAL, started_at TEXT, submitted_at TEXT);
CREATE INDEX ix_quiz_sessions_quiz_id_attempt_no ON quiz_sessions(quiz_id, attempt_no);
CREATE TABLE quiz_attempts (id TEXT PRIMARY KEY, session_id TEXT REFERENCES quiz_sessions(id) ON DELETE CASCADE, question_id TEXT REFERENCES quiz_questions(id) ON DELETE CASCADE, response TEXT, score REAL, feedback TEXT, misconception TEXT, graded_at TEXT);
CREATE INDEX ix_quiz_attempts_session_id ON quiz_attempts(session_id);
CREATE INDEX ix_quiz_attempts_question_id ON quiz_attempts(question_id);
CREATE TABLE socratic_sessions (id TEXT PRIMARY KEY, path_id TEXT REFERENCES paths(id) ON DELETE CASCADE, initial_answer TEXT, conversation_id TEXT REFERENCES conversations(conversation_id) ON DELETE SET NULL, assessment_json TEXT, status TEXT);
CREATE INDEX ix_socratic_sessions_path_id ON socratic_sessions(path_id);
CREATE INDEX ix_socratic_sessions_conversation_id ON socratic_sessions(conversation_id);
CREATE TABLE review_cards (id TEXT PRIMARY KEY, source_kind TEXT, source_id TEXT, concept_id INTEGER REFERENCES concepts(id) ON DELETE SET NULL, front TEXT, back TEXT, fsrs_json TEXT, due_at TEXT, is_suspended INTEGER, created_at TEXT);
CREATE INDEX ix_review_cards_due_at ON review_cards(due_at) WHERE is_suspended = 0;
CREATE INDEX ix_review_cards_concept_id ON review_cards(concept_id);
CREATE INDEX ix_review_cards_source ON review_cards(source_kind, source_id);
CREATE TABLE review_logs (id TEXT PRIMARY KEY, card_id TEXT REFERENCES review_cards(id) ON DELETE CASCADE, rating TEXT, response TEXT, grade REAL, reviewed_at TEXT);
CREATE INDEX ix_review_logs_card_id_reviewed_at ON review_logs(card_id, reviewed_at);

-- implementation & compute ----------------------------------------------
CREATE TABLE impl_exercises (
  id TEXT PRIMARY KEY, path_node_id TEXT REFERENCES path_nodes(id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE RESTRICT,
  spec_md TEXT, levels_json TEXT, files_json TEXT, tests_json TEXT, solution_json TEXT, requirements_json TEXT,
  dataset_spec_json TEXT, is_validated INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE INDEX ix_impl_exercises_path_node_id ON impl_exercises(path_node_id);
CREATE INDEX ix_impl_exercises_paper_id ON impl_exercises(paper_id);
CREATE TABLE impl_workspaces (            -- user code lives ON DISK only (workspaces/<id>/)
  id TEXT PRIMARY KEY, exercise_id TEXT NOT NULL REFERENCES impl_exercises(id) ON DELETE CASCADE,
  dir_path TEXT NOT NULL, level_status_json TEXT, updated_at TEXT NOT NULL
);
CREATE INDEX ix_impl_workspaces_exercise_id ON impl_workspaces(exercise_id);
CREATE TABLE datasets (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, adapter TEXT NOT NULL, version TEXT NOT NULL, spec_json TEXT,
  path TEXT, size_bytes INTEGER, license_note TEXT, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_datasets_name_version ON datasets(name, version);
CREATE TABLE dataset_subsets (
  id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  spec_json TEXT, index_path TEXT, n_samples INTEGER, created_at TEXT NOT NULL
);
CREATE INDEX ix_dataset_subsets_dataset_id ON dataset_subsets(dataset_id);
CREATE TABLE runners (                    -- kind: local | ssh | runpod; secrets via secret_ref (OS keyring)
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, config_json TEXT, secret_ref TEXT,
  is_default INTEGER NOT NULL DEFAULT 0, is_archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_runners_default ON runners(is_default) WHERE is_default = 1;
CREATE TABLE impl_runs (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES impl_workspaces(id) ON DELETE CASCADE,
  runner_id TEXT NOT NULL REFERENCES runners(id) ON DELETE RESTRICT,   -- runners with runs are archived, not deleted
  level INTEGER, status TEXT NOT NULL,     -- queued|provisioning|running|succeeded|failed|cancelled
  cmd_json TEXT, log_path TEXT, tb_logdir TEXT, result_json TEXT,
  cost_estimate REAL, cost_actual REAL, budget_cap REAL,
  remote_ref_json TEXT,                    -- pod id + name tag, written BEFORE provisioning (orphan sweep)
  deadman_deadline TEXT, created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT
);
CREATE INDEX ix_impl_runs_workspace_id_created_at ON impl_runs(workspace_id, created_at);
CREATE INDEX ix_impl_runs_runner_id ON impl_runs(runner_id);
CREATE INDEX ix_impl_runs_live ON impl_runs(created_at) WHERE status IN ('queued','provisioning','running');
CREATE TABLE spend_ledger (month TEXT PRIMARY KEY, runpod_usd REAL NOT NULL DEFAULT 0, cap_usd REAL);

-- habit -----------------------------------------------------------------
CREATE TABLE activity_events (
  id TEXT PRIMARY KEY, ts TEXT, day TEXT, utc_offset_min INTEGER, kind TEXT, points REAL, idempotency_key TEXT UNIQUE,
  paper_id INTEGER, path_id TEXT, meta_json TEXT
);
CREATE INDEX ix_activity_events_day_points ON activity_events(day, points);   -- covering for daily sums
CREATE TABLE streak_state (id INTEGER PRIMARY KEY CHECK (id = 1), current INTEGER, longest INTEGER, freezes INTEGER, met_days_since_freeze INTEGER, last_rollover_day TEXT);
CREATE TABLE daily_stats (day TEXT PRIMARY KEY, utc_offset_min INTEGER, points REAL, goal REAL, is_met INTEGER, is_freeze_used INTEGER);

-- system ----------------------------------------------------------------
CREATE TABLE settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE providers (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,                      -- claude_code | codex | api | ollama
  provider TEXT,                           -- kind=api: any pydantic-ai provider id (anthropic, openai, xai, …)
  name TEXT NOT NULL, model TEXT, base_url TEXT,
  secret_ref TEXT,                         -- OS keyring key; the secret itself is never stored here
  capabilities_json TEXT, is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_providers_default ON providers(is_default) WHERE is_default = 1;
CREATE TABLE role_routing (role TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES providers(id) ON DELETE CASCADE);
CREATE INDEX ix_role_routing_provider_id ON role_routing(provider_id);
CREATE TABLE job_steps (                  -- checkpoints → resumable path builds
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, step TEXT NOT NULL, status TEXT NOT NULL,
  output_json TEXT, finished_at TEXT, PRIMARY KEY (job_id, step)
) WITHOUT ROWID;
CREATE TABLE job_events (id TEXT PRIMARY KEY, job_id TEXT REFERENCES jobs(id) ON DELETE CASCADE, ts TEXT, level TEXT, message TEXT, data_json TEXT);
CREATE INDEX ix_job_events_job_id_id ON job_events(job_id, id);
CREATE INDEX ix_jobs_ended_at ON jobs(ended_at);  -- retention sweeps of finished jobs' events
CREATE TABLE agent_runs (id TEXT PRIMARY KEY, agent TEXT, role TEXT, provider_id TEXT, model TEXT, status TEXT, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, duration_ms INTEGER, agent_version INTEGER, error TEXT, created_at TEXT);
CREATE INDEX ix_agent_runs_created_at ON agent_runs(created_at);
CREATE INDEX ix_agent_runs_agent_created_at ON agent_runs(agent, created_at);
-- traces split out: big, rarely read, pruned on their own schedule (30 days / 500 MB)
CREATE TABLE agent_run_traces (run_id TEXT PRIMARY KEY REFERENCES agent_runs(id) ON DELETE CASCADE,
  trace_zlib BLOB NOT NULL, raw_bytes INTEGER NOT NULL, created_at TEXT NOT NULL);   -- zlib-compressed JSON
CREATE INDEX ix_agent_run_traces_created_at ON agent_run_traces(created_at);
CREATE TABLE http_cache (key TEXT PRIMARY KEY, source TEXT, body_json TEXT, status INTEGER, fetched_at TEXT, ttl_s INTEGER, expires_at TEXT NOT NULL);
CREATE INDEX ix_http_cache_expires_at ON http_cache(expires_at);
