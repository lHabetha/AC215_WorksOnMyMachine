-- User accounts (src/api/earthgrep_api/accounts.py). Invite only: an admin makes an invite (or password reset) link,
-- the person opens it and sets a password. The first admin is created on an empty table with the old shared password.
CREATE TABLE IF NOT EXISTS users (
    id              text PRIMARY KEY,          -- uuid4 hex; also on jobs and query_runs for per-user cost
    email           text NOT NULL UNIQUE,      -- stored lower-case
    name            text NOT NULL,
    password_hash   text NOT NULL,             -- argon2id (argon2-cffi defaults)
    role            text NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    session_version integer NOT NULL DEFAULT 1, -- in the login cookie; bumped on disable or password change
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_login_at   timestamptz
);

CREATE TABLE IF NOT EXISTS invites (
    token_hash  text PRIMARY KEY,              -- sha256 hex of the link token (the token itself is never stored)
    kind        text NOT NULL CHECK (kind IN ('invite', 'reset')),
    email       text NOT NULL,
    role        text NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    user_id     text REFERENCES users (id),    -- reset: the account whose password is set
    created_by  text REFERENCES users (id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    used_at     timestamptz
);

ALTER TABLE query_runs ADD COLUMN IF NOT EXISTS user_id text;
CREATE INDEX IF NOT EXISTS query_runs_user ON query_runs (user_id, created_at);
