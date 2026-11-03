-- Files the v2 agent's make_file tool wrote for a chat (earthgrep.agent_schemas.ChatFile): a PDF report, CSV or
-- GeoJSON of a search round. Served by GET /api/v1/chats/{chat_id}/files/{file_id} to the chat's owner only; they
-- go with their chat (a deleted chat reads as missing, purging it removes them).
CREATE TABLE IF NOT EXISTS chat_files (
    id         uuid PRIMARY KEY,
    chat_id    uuid NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
    message_id uuid NOT NULL,
    search_id  uuid,
    job_id     text NOT NULL,
    user_id    text NOT NULL,
    format     text NOT NULL CHECK (format IN ('pdf', 'csv', 'geojson')),
    name       text NOT NULL,
    media_type text NOT NULL,
    size       integer NOT NULL CHECK (size BETWEEN 0 AND 5000000),
    round      integer,
    places     integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    content    bytea NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_files_chat ON chat_files (chat_id, created_at);
CREATE INDEX IF NOT EXISTS chat_files_message ON chat_files (message_id);
