-- M9b §9b.13 (docs/phases/M9b.md): packages installed into a running kernel. Per live session, the lines
-- its overlay satisfies, {canonical name: requirement line}; the requirements notice treats a line equal to
-- one of them as installed.
ALTER TABLE notebook_sessions ADD COLUMN overlay_json TEXT;
