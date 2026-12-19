-- M9a-4 (docs/phases/M9a.md §9.10.2): the machine an experiment runs on, per paid provider:
-- {"modal": {"gpu", "cpu", "memory_gib"}, "runpod": {"kind": "gpu", ...} | {"kind": "cpu", ...}}.
-- NULL (or a provider missing) means that provider's defaults from Compute. Each run keeps the machine it
-- started with in its own remote_ref_json, so changing this never touches a run.
ALTER TABLE experiments ADD COLUMN machine_json TEXT;
