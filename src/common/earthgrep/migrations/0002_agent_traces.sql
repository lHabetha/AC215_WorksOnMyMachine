-- Agent traces (src/agents/earthgrep_agents/trace.py): one row per job pointing at its gzipped JSONL trace, plus the
-- job's full event list in query_runs (the Redis copy expires after 24 h).
CREATE TABLE IF NOT EXISTS agent_traces (
    job_id         text PRIMARY KEY,
    trace_uri      text,                   -- gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job_id>.jsonl.gz; NULL if the upload failed
    prompt_version text,                   -- sha256 prefix of the system prompts + tool definitions
    models         jsonb,
    steps          integer,
    tokens_in      bigint,                 -- input + cache read + cache write, all models
    tokens_out     bigint,
    usd            numeric(10, 5),
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS agent_traces_created_at ON agent_traces (created_at);
CREATE INDEX IF NOT EXISTS agent_traces_prompt_version ON agent_traces (prompt_version);
ALTER TABLE query_runs ADD COLUMN IF NOT EXISTS events jsonb;
