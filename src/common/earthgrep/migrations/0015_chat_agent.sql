-- Which agent a chat talks to (earthgrep.agent_schemas.AgentName): set by its first message, fixed afterwards.
-- Older chats are the normal agent. No CHECK: the API validates the value, and a new agent needs no migration.
ALTER TABLE chats ADD COLUMN IF NOT EXISTS agent text NOT NULL DEFAULT 'default';
