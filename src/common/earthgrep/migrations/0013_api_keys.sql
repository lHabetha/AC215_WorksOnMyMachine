-- API keys (src/api/earthgrep_api/apikeys.py, docs/api-keys.md): one key per account. Only the sha256 of the key is
-- stored; regenerating replaces key_hash in place, so the spend (and limit_usd) stays with the account. A revoked
-- key has key_hash NULL. 0012 is the Massachusetts agent's migration; the numbers only fix the order.
CREATE TABLE IF NOT EXISTS api_keys (
    user_id      text PRIMARY KEY REFERENCES users (id),
    key_hash     text UNIQUE,                      -- sha256 hex of the key; NULL once revoked
    prefix       text NOT NULL,                    -- the key's first characters, shown in the settings
    limit_usd    numeric(10, 2) NOT NULL DEFAULT 2.00,  -- hard cap on all API messages of the account together
    created_at   timestamptz NOT NULL DEFAULT now(),    -- of the current key (regenerate sets it again)
    last_used_at timestamptz
);

-- Which jobs came in through an API key: their llm_calls rows add up to the key's spend. No foreign keys, like the
-- ledger, so the total stays exact after a chat is purged.
CREATE TABLE IF NOT EXISTS api_key_jobs (
    job_id     text PRIMARY KEY,
    user_id    text NOT NULL,
    agent      text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS api_key_jobs_user ON api_key_jobs (user_id);
