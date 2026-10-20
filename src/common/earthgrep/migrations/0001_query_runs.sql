-- One row per agent job (docs/ms2/agent-contracts.md, "Queue and job store"). Written once by the agent worker
-- when the job ends (done or failed). JSON columns hold what the events showed, plus what they did not
-- (tokens, cost, timings, models, code version).
CREATE TABLE IF NOT EXISTS query_runs (
    id                 bigserial PRIMARY KEY,
    job_id             text NOT NULL UNIQUE,
    session_id         text NOT NULL,
    conversation_id    text,
    client_msg_id      text,
    text               text NOT NULL,
    status             text NOT NULL,          -- done | failed
    error              jsonb,                  -- the error event's data for failed jobs
    plan               jsonb,
    seeds              jsonb,                  -- candidates with kept/rejected + reason
    query_vector_stats jsonb,
    search_stats       jsonb,
    sites              jsonb,                  -- the final results FeatureCollection
    verdicts           jsonb,                  -- every vision check (seeds and results)
    models             jsonb,
    tokens             jsonb,
    cost_usd           numeric(10, 5),
    timings            jsonb,
    budget             jsonb,                  -- limits and which one (if any) was hit
    layer              text,
    build_id           text,
    code_version       text,
    created_at         timestamptz NOT NULL,
    finished_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS query_runs_created_at ON query_runs (created_at);
CREATE INDEX IF NOT EXISTS query_runs_session ON query_runs (session_id);
