-- Older years and change between years (docs/multiyear-change-store.md, src/agents/earthgrep_agents/v2/tools/
-- set_scope.py): a search and its scopes say which kind of time they cover, a change round what it ran with.
-- year (0004, 0007) stays the year searched; for a change it is the later year.

ALTER TABLE searches ADD COLUMN IF NOT EXISTS time_kind text NOT NULL DEFAULT 'newest'
    CHECK (time_kind IN ('newest', 'older_year', 'change'));
ALTER TABLE searches ADD COLUMN IF NOT EXISTS year_from smallint;
ALTER TABLE searches ADD COLUMN IF NOT EXISTS direction text CHECK (direction IN ('gained', 'lost'));

ALTER TABLE scopes ADD COLUMN IF NOT EXISTS time_kind text NOT NULL DEFAULT 'newest'
    CHECK (time_kind IN ('newest', 'older_year', 'change'));
ALTER TABLE scopes ADD COLUMN IF NOT EXISTS year_from smallint;
ALTER TABLE scopes ADD COLUMN IF NOT EXISTS direction text CHECK (direction IN ('gained', 'lost'));

ALTER TABLE rounds ADD COLUMN IF NOT EXISTS year_from smallint;
ALTER TABLE rounds ADD COLUMN IF NOT EXISTS change jsonb;  -- earthgrep.agent_schemas.ChangeInfo
