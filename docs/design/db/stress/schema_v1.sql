-- PaperPath schema v1 — straight transcription of PLAN.md §10 (pre-stress-test baseline)
-- Conventions: TEXT/INTEGER/REAL only, *_json TEXT, *_at ISO-8601 UTC TEXT, is_/has_ INTEGER 0/1

-- library ---------------------------------------------------------------
CREATE TABLE papers (
  id INTEGER PRIMARY KEY,
  s2_id TEXT, arxiv_id TEXT, doi TEXT, openalex_id TEXT,
  title TEXT NOT NULL, abstract TEXT, year INTEGER, venue TEXT, authors_json TEXT,
  citation_count INTEGER, influential_citation_count INTEGER, tldr TEXT, oa_pdf_url TEXT,
  fields_json TEXT, metadata_fetched_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_papers_s2_id ON papers(s2_id);
CREATE UNIQUE INDEX uq_papers_arxiv_id ON papers(arxiv_id);
CREATE UNIQUE INDEX uq_papers_doi ON papers(doi);
CREATE UNIQUE INDEX uq_papers_openalex_id ON papers(openalex_id);

CREATE TABLE paper_files (
  id TEXT PRIMARY KEY, paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  path TEXT NOT NULL, source TEXT NOT NULL, sha256 TEXT NOT NULL, arxiv_version INTEGER,
  size INTEGER, page_count INTEGER, parse_status TEXT NOT NULL, parse_error TEXT,
  parsed_at TEXT, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_paper_files_path ON paper_files(path);
CREATE INDEX ix_paper_files_sha256 ON paper_files(sha256);
CREATE INDEX ix_paper_files_paper_id ON paper_files(paper_id);

CREATE TABLE watched_folders (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, is_recursive INTEGER, is_enabled INTEGER, last_scan_at TEXT);

CREATE TABLE citations (
  citing_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  cited_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  is_influential INTEGER, intents_json TEXT, contexts_json TEXT,
  PRIMARY KEY (citing_id, cited_id)
);
CREATE INDEX ix_citations_cited_id ON citations(cited_id);

CREATE TABLE sections (
  id TEXT PRIMARY KEY, paper_file_id TEXT NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  idx INTEGER, title TEXT, level INTEGER, page_start INTEGER, page_end INTEGER, char_start INTEGER, char_end INTEGER
);
CREATE TABLE chunks (
  id INTEGER PRIMARY KEY, paper_file_id TEXT NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  section_id TEXT REFERENCES sections(id) ON DELETE SET NULL, page INTEGER, text TEXT NOT NULL,
  char_start INTEGER, char_end INTEGER
);
CREATE INDEX ix_chunks_paper_file_id ON chunks(paper_file_id);

CREATE TABLE bib_entries (
  id TEXT PRIMARY KEY, paper_file_id TEXT NOT NULL REFERENCES paper_files(id) ON DELETE CASCADE,
  marker TEXT, raw_text TEXT, resolved_paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
  dest_page INTEGER, dest_rect_json TEXT, confidence REAL
);

-- concepts --------------------------------------------------------------
CREATE TABLE concepts (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, aliases_json TEXT, description TEXT, created_at TEXT);
CREATE TABLE paper_concepts (
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  role TEXT NOT NULL, evidence TEXT, PRIMARY KEY (paper_id, concept_id, role)
);
CREATE TABLE concept_edges (
  src INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  dst INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, weight REAL, PRIMARY KEY (src, dst, kind)
);
CREATE TABLE concept_mastery (concept_id INTEGER PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE, mastery REAL, n_obs INTEGER, updated_at TEXT);

-- paths -----------------------------------------------------------------
CREATE TABLE jobs (
  id TEXT PRIMARY KEY, kind TEXT, status TEXT, progress REAL, stage TEXT, payload_json TEXT, result_json TEXT,
  error TEXT, parent_id TEXT, created_at TEXT, started_at TEXT, ended_at TEXT
);
CREATE TABLE paths (
  id TEXT PRIMARY KEY, title TEXT, input_kind TEXT, input_json TEXT, depth TEXT, topic_spec_json TEXT,
  status TEXT, build_job_id TEXT REFERENCES jobs(id), parent_path_id TEXT REFERENCES paths(id),
  extension_kind TEXT, completed_at TEXT, archived_at TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE path_nodes (
  id TEXT PRIMARY KEY, path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  paper_id INTEGER REFERENCES papers(id), kind TEXT, stage_idx INTEGER, stage_title TEXT, order_idx INTEGER,
  is_on_spine INTEGER, is_anchor INTEGER, branch_of TEXT REFERENCES path_nodes(id), rationale TEXT, focus_json TEXT,
  score_breakdown_json TEXT, implementability TEXT, is_impl_override INTEGER, dataset_spec_json TEXT, status TEXT
);
CREATE INDEX ix_path_nodes_path_id_order_idx ON path_nodes(path_id, order_idx);
CREATE TABLE path_edges (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
  src TEXT NOT NULL REFERENCES path_nodes(id) ON DELETE CASCADE,
  dst TEXT NOT NULL REFERENCES path_nodes(id) ON DELETE CASCADE, kind TEXT
);
CREATE INDEX ix_path_edges_path_id ON path_edges(path_id);
CREATE TABLE open_problems (id TEXT PRIMARY KEY, path_id TEXT REFERENCES paths(id) ON DELETE CASCADE, statement TEXT, sources_json TEXT, attacked_by_json TEXT, is_revealed INTEGER);
CREATE TABLE candidate_pool (
  path_id TEXT NOT NULL REFERENCES paths(id) ON DELETE CASCADE, paper_id INTEGER NOT NULL REFERENCES papers(id),
  score_breakdown_json TEXT, is_selected INTEGER, reason TEXT
);

-- reading & Q&A ---------------------------------------------------------
CREATE TABLE annotations (
  id TEXT PRIMARY KEY, paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE, anchor_sha TEXT,
  kind TEXT, color TEXT, tag TEXT, page INTEGER, rects_json TEXT, quote_exact TEXT, quote_prefix TEXT,
  quote_suffix TEXT, text_offset INTEGER, image_path TEXT, note_md TEXT, is_orphaned INTEGER, created_at TEXT, updated_at TEXT
);
CREATE INDEX ix_annotations_paper_id_page ON annotations(paper_id, page);
CREATE TABLE conversations (
  conversation_id TEXT PRIMARY KEY, head_id TEXT, scope TEXT, forked_from TEXT, forked_at TEXT, title TEXT,
  metadata_json TEXT, usage_json TEXT, deferred_tool_requests_json TEXT, branches_json TEXT, revision TEXT,
  format_version INTEGER, updated_at TEXT
);
CREATE TABLE conversation_entries (
  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  parent_id TEXT, kind TEXT, message_json TEXT, created_at TEXT
);
CREATE TABLE threads (
  id TEXT PRIMARY KEY, paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  annotation_id TEXT REFERENCES annotations(id) ON DELETE SET NULL, path_id TEXT REFERENCES paths(id),
  title TEXT, conversation_id TEXT REFERENCES conversations(conversation_id), created_at TEXT, updated_at TEXT
);
CREATE INDEX ix_threads_paper_id ON threads(paper_id);
CREATE TABLE messages (
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE, role TEXT,
  content_md TEXT, refs_json TEXT, agent_run_id TEXT, created_at TEXT
);
CREATE TABLE reading_progress (paper_id INTEGER PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE, last_page INTEGER, max_page INTEGER, pages_seen_json TEXT, active_seconds INTEGER, finished_at TEXT);

-- quizzes & review --------------------------------------------------------
CREATE TABLE quizzes (id TEXT PRIMARY KEY, path_node_id TEXT REFERENCES path_nodes(id), paper_id INTEGER REFERENCES papers(id), kind TEXT, status TEXT, score REAL, created_at TEXT, completed_at TEXT);
CREATE TABLE quiz_questions (id TEXT PRIMARY KEY, quiz_id TEXT REFERENCES quizzes(id) ON DELETE CASCADE, idx INTEGER, qtype TEXT, prompt TEXT, options_json TEXT, answer_key_json TEXT, rubric TEXT, concept_id INTEGER REFERENCES concepts(id), source_page INTEGER);
CREATE TABLE quiz_sessions (id TEXT PRIMARY KEY, quiz_id TEXT REFERENCES quizzes(id) ON DELETE CASCADE, attempt_no INTEGER, score REAL, started_at TEXT, submitted_at TEXT);
CREATE TABLE quiz_attempts (id TEXT PRIMARY KEY, session_id TEXT REFERENCES quiz_sessions(id) ON DELETE CASCADE, question_id TEXT REFERENCES quiz_questions(id), response TEXT, score REAL, feedback TEXT, misconception TEXT, graded_at TEXT);
CREATE TABLE socratic_sessions (id TEXT PRIMARY KEY, path_id TEXT REFERENCES paths(id), initial_answer TEXT, conversation_id TEXT, assessment_json TEXT, status TEXT);
CREATE TABLE review_cards (id TEXT PRIMARY KEY, source_kind TEXT, source_id TEXT, concept_id INTEGER REFERENCES concepts(id), front TEXT, back TEXT, fsrs_json TEXT, due_at TEXT, is_suspended INTEGER, created_at TEXT);
CREATE INDEX ix_review_cards_due_at ON review_cards(due_at) WHERE is_suspended = 0;
CREATE TABLE review_logs (id TEXT PRIMARY KEY, card_id TEXT REFERENCES review_cards(id) ON DELETE CASCADE, rating TEXT, response TEXT, grade REAL, reviewed_at TEXT);

-- habit -----------------------------------------------------------------
CREATE TABLE activity_events (
  id TEXT PRIMARY KEY, ts TEXT, day TEXT, utc_offset_min INTEGER, kind TEXT, points REAL, idempotency_key TEXT UNIQUE,
  paper_id INTEGER, path_id TEXT, meta_json TEXT
);
CREATE INDEX ix_activity_events_day ON activity_events(day);
CREATE TABLE daily_stats (day TEXT PRIMARY KEY, utc_offset_min INTEGER, points REAL, goal REAL, is_met INTEGER, is_freeze_used INTEGER);

-- system ----------------------------------------------------------------
CREATE TABLE job_events (id TEXT PRIMARY KEY, job_id TEXT REFERENCES jobs(id) ON DELETE CASCADE, ts TEXT, level TEXT, message TEXT, data_json TEXT);
CREATE INDEX ix_job_events_job_id_id ON job_events(job_id, id);
CREATE TABLE agent_runs (id TEXT PRIMARY KEY, agent TEXT, role TEXT, provider_id TEXT, model TEXT, status TEXT, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, duration_ms INTEGER, trace_json TEXT, error TEXT, created_at TEXT);
CREATE INDEX ix_agent_runs_created_at ON agent_runs(created_at);
CREATE TABLE http_cache (key TEXT PRIMARY KEY, source TEXT, body_json TEXT, status INTEGER, fetched_at TEXT, ttl_s INTEGER);
