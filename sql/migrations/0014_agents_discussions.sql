-- M10-2 (docs/phases/M10.md §10.2): your agents and group discussions.

CREATE TABLE agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  handle TEXT NOT NULL,                    -- for @mentions, derived from the name
  spec TEXT NOT NULL DEFAULT 'research_agent',
  speciality TEXT NOT NULL DEFAULT '',     -- the learner's own words, at most 4000 characters (checked in code)
  provider_id TEXT REFERENCES providers(id) ON DELETE SET NULL,  -- NULL: the research role
  tools_json TEXT NOT NULL DEFAULT '[]',   -- tool groups (services/agents.py TOOL_GROUPS)
  color INTEGER NOT NULL DEFAULT 1,        -- one of the agent colours, 1..6
  builtin INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,       -- never offered for discussions (the Socratic Opponent, M10-3)
  order_idx INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE UNIQUE INDEX ux_agents_name ON agents(lower(name)) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX ux_agents_handle ON agents(handle) WHERE deleted_at IS NULL;

CREATE TABLE discussions (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,                      -- experiment | question | journal | socratic (M10-3)
  experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
  item_id TEXT REFERENCES research_items(id) ON DELETE SET NULL,   -- a removed question leaves the talk
  path_id TEXT REFERENCES paths(id) ON DELETE CASCADE,             -- Socratic only
  range_from TEXT,                         -- journal: ISO dates, inclusive
  range_to TEXT,
  preset TEXT,                             -- 'look_back' (M10-4) or NULL
  token_cap INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX ix_discussions_experiment_id ON discussions(experiment_id);
CREATE INDEX ix_discussions_item_id ON discussions(item_id);
CREATE INDEX ix_discussions_path_id ON discussions(path_id);
CREATE INDEX ix_discussions_updated_at ON discussions(updated_at);

CREATE TABLE discussion_members (
  discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  order_idx INTEGER NOT NULL,
  PRIMARY KEY (discussion_id, agent_id)
) WITHOUT ROWID;
CREATE INDEX ix_discussion_members_agent_id ON discussion_members(agent_id);

CREATE TABLE discussion_papers (
  discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  PRIMARY KEY (discussion_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX ix_discussion_papers_paper_id ON discussion_papers(paper_id);

CREATE TABLE discussion_turns (
  id TEXT PRIMARY KEY,
  discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  speaker TEXT NOT NULL,                   -- learner | agent
  agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
  agent_name TEXT,                         -- kept, so an edited or deleted agent's turns still read right
  model TEXT,
  speciality_hash TEXT,
  text TEXT NOT NULL DEFAULT '',
  tools_json TEXT NOT NULL DEFAULT '[]',   -- [{tool, args, out, network}] shown on the turn, fed back to it
  agent_run_id TEXT,
  status TEXT NOT NULL DEFAULT 'ok',       -- ok | error | cancelled
  error TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cost_usd REAL,
  created_at TEXT NOT NULL,
  UNIQUE (discussion_id, seq)
);
CREATE INDEX ix_discussion_turns_agent_id ON discussion_turns(agent_id);

-- every run for a discussion (turns, nested web searches, summaries) counts toward its token cap
ALTER TABLE agent_runs ADD COLUMN discussion_id TEXT REFERENCES discussions(id) ON DELETE SET NULL;
CREATE INDEX ix_agent_runs_discussion_id ON agent_runs(discussion_id);

-- a saved turn or summary is a note that says where it came from
ALTER TABLE journal_entries ADD COLUMN discussion_id TEXT REFERENCES discussions(id) ON DELETE SET NULL;
ALTER TABLE journal_entries ADD COLUMN source_json TEXT;
CREATE INDEX ix_journal_entries_discussion_id ON journal_entries(discussion_id);

INSERT INTO agents (id, name, handle, speciality, tools_json, color, builtin, order_idx, created_at, updated_at) VALUES
 ('ag-skeptic', 'Skeptic', 'skeptic',
  'Find the weakest assumption in what is proposed, and the cheapest experiment that would break it. Be specific; no hedging. When the evidence is in the runs or the journal, cite it.',
  '["journal","papers"]', 1, 1, 1, '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00'),
 ('ag-methodologist', 'Methodologist', 'methodologist',
  'Check baselines, ablations, controls, metrics and statistics. Say what a careful reviewer would reject and exactly how to fix it.',
  '["journal","papers"]', 2, 1, 2, '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00'),
 ('ag-scout', 'Scout', 'scout',
  'Find related work: what has been tried, by whom, with what result. Cite every claim with the paper it comes from.',
  '["journal","papers","library","lookup"]', 3, 1, 3, '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00'),
 ('ag-builder', 'Builder', 'builder',
  'Turn an idea into the smallest experiment that runs in this app: which files, the command, the data subset, how long it takes and what it costs. Prefer one decisive run over many.',
  '["journal","papers"]', 4, 1, 4, '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00'),
 ('ag-reviewer', 'Reviewer', 'reviewer',
  'Help the learner look back over their journal. Ask, don''t tell: what did they set out to do, what did the runs show, what changed their mind, what is next. One or two questions at a time, grounded in the entries.',
  '["journal"]', 5, 1, 5, '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00');

