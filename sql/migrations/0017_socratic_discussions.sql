-- M10-3 (docs/phases/M10.md §10.3): the Socratic debate runs on the discussion engine.
-- Each session gets a discussion (kind 'socratic', its path, the hidden Opponent as the only member) and its
-- transcript is copied into discussion_turns. socratic_sessions.transcript_json, turns and conversation_id
-- (and the old scope='socratic' conversation rows) are left in place, unread.

INSERT INTO agents (id, name, handle, spec, speciality, tools_json, color, builtin, hidden, order_idx, created_at, updated_at) VALUES
 ('ag-opponent', 'Socratic opponent', 'socraticopponent', 'socratic', '', '[]', 6, 1, 1, 99,
  '2026-12-19T00:00:00+00:00', '2026-12-19T00:00:00+00:00');

ALTER TABLE socratic_sessions ADD COLUMN discussion_id TEXT REFERENCES discussions(id) ON DELETE CASCADE;
CREATE INDEX ix_socratic_sessions_discussion_id ON socratic_sessions(discussion_id);

-- one discussion per session, any status; ids are derived, so the copy is deterministic
INSERT INTO discussions (id, title, kind, path_id, token_cap, created_at, updated_at)
SELECT 'ds-' || s.id, COALESCE(p.title, 'Open problems'), 'socratic', s.path_id, 300000,
       COALESCE(s.created_at, '2026-12-19T00:00:00+00:00'),
       COALESCE(s.completed_at, s.created_at, '2026-12-19T00:00:00+00:00')
FROM socratic_sessions s LEFT JOIN paths p ON p.id = s.path_id;

INSERT INTO discussion_members (discussion_id, agent_id, order_idx)
SELECT 'ds-' || id, 'ag-opponent', 0 FROM socratic_sessions;

-- the transcript, in order: json_each's key is the position; NULL or broken transcripts are skipped
INSERT INTO discussion_turns (id, discussion_id, seq, speaker, agent_id, agent_name, text, status, created_at)
SELECT 'dt-' || s.id || '-' || j.key, 'ds-' || s.id, j.key + 1,
       CASE WHEN json_extract(j.value, '$.who') = 'opponent' THEN 'agent' ELSE 'learner' END,
       CASE WHEN json_extract(j.value, '$.who') = 'opponent' THEN 'ag-opponent' END,
       CASE WHEN json_extract(j.value, '$.who') = 'opponent' THEN 'Socratic opponent' END,
       COALESCE(json_extract(j.value, '$.text'), ''), 'ok',
       COALESCE(s.created_at, '2026-12-19T00:00:00+00:00')
FROM socratic_sessions s, json_each(s.transcript_json) j
WHERE s.transcript_json IS NOT NULL AND json_valid(s.transcript_json) AND json_type(s.transcript_json) = 'array';

UPDATE socratic_sessions SET discussion_id = 'ds-' || id;
