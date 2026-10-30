-- The cost ledger: one row per Anthropic API response, written by the Meter (the only Anthropic client). Never
-- deleted (a trigger refuses DELETE), no foreign keys, so per-user totals stay exact after a chat is purged.
-- anthropic_id is the response's message id: a retried insert never books twice.
CREATE TABLE IF NOT EXISTS llm_calls (
    id                    bigserial PRIMARY KEY,
    anthropic_id          text NOT NULL UNIQUE,
    job_id                text,
    user_id               text NOT NULL,
    chat_id               uuid,
    message_id            uuid,
    search_id             uuid,
    step_id               uuid,
    purpose               text NOT NULL CHECK (purpose IN ('agent', 'check', 'find_feedback', 'title', 'other')),
    model                 text NOT NULL,
    input_tokens          integer NOT NULL DEFAULT 0,
    cache_write_5m_tokens integer NOT NULL DEFAULT 0,
    cache_write_1h_tokens integer NOT NULL DEFAULT 0,
    cache_read_tokens     integer NOT NULL DEFAULT 0,
    output_tokens         integer NOT NULL DEFAULT 0,
    web_search_requests   integer NOT NULL DEFAULT 0,
    web_fetch_requests    integer NOT NULL DEFAULT 0,
    price_version         text NOT NULL,
    usd                   numeric(12, 6) NOT NULL,
    ms                    integer,
    fallback              boolean NOT NULL DEFAULT false,
    created_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_calls_user ON llm_calls (user_id, created_at);
CREATE INDEX IF NOT EXISTS llm_calls_message ON llm_calls (message_id);
CREATE INDEX IF NOT EXISTS llm_calls_chat ON llm_calls (chat_id);

CREATE OR REPLACE FUNCTION llm_calls_keep() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'llm_calls is an append-only ledger: rows are never deleted';
END;
$$;
DROP TRIGGER IF EXISTS llm_calls_keep ON llm_calls;
CREATE TRIGGER llm_calls_keep BEFORE DELETE OR TRUNCATE ON llm_calls FOR EACH STATEMENT EXECUTE FUNCTION llm_calls_keep();
