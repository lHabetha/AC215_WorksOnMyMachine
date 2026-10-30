-- Every model call and tool call of a v2 agent turn (earthgrep.agent_schemas.Step): what find_feedback reads and
-- what the process panel's "full output" link opens. No foreign keys: when a chat is purged, input/output are
-- cleared but ids and timings stay, like the ledger.
CREATE TABLE IF NOT EXISTS agent_steps (
    id         uuid PRIMARY KEY,
    job_id     text NOT NULL,
    user_id    text NOT NULL,
    chat_id    uuid,
    message_id uuid,
    search_id  uuid,
    seq        integer NOT NULL CHECK (seq >= 1),
    kind       text NOT NULL CHECK (kind IN ('model_call', 'tool_call', 'server_tool', 'gate')),
    name       text NOT NULL,
    input      jsonb NOT NULL DEFAULT '{}',
    output     jsonb,
    summary    text NOT NULL DEFAULT '',
    status     text,
    started_at timestamptz NOT NULL,
    ms         integer,
    UNIQUE (job_id, seq)
);
CREATE INDEX IF NOT EXISTS agent_steps_search ON agent_steps (search_id, started_at);
CREATE INDEX IF NOT EXISTS agent_steps_message ON agent_steps (message_id, seq);
