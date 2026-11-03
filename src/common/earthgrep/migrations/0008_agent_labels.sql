-- Labels written by the v2 agent itself (labels.source = 'agent'): after it looked at a place's image with the tool
-- `look` (src/agents/earthgrep_agents/v2/tools/look.py) it may set its own label, which counts over Haiku's
-- (earthgrep.chats.latest_labels). 0004 named the inline CHECK labels_source_check (Postgres's default name).

ALTER TABLE labels DROP CONSTRAINT IF EXISTS labels_source_check;
ALTER TABLE labels ADD CONSTRAINT labels_source_check CHECK (source IN ('haiku', 'user', 'agent'));
