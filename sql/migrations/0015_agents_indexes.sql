-- M10-2: fixes to 0014, which was already applied (0014 can't change: migrations are checksummed).
-- Index names follow the ix_/uq_ convention, and agents.provider_id gets the index every FK column has.
DROP INDEX ux_agents_name;
DROP INDEX ux_agents_handle;
CREATE UNIQUE INDEX uq_agents_name ON agents(lower(name)) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX uq_agents_handle ON agents(handle) WHERE deleted_at IS NULL;
CREATE INDEX ix_agents_provider_id ON agents(provider_id);
