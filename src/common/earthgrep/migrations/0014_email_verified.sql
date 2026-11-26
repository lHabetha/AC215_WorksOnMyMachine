-- Email verification (src/api/earthgrep_api/accounts.py). Open sign-up mails a link; the account can't use the app
-- until the link is opened. Every account that exists when this runs counts as verified, so nobody is locked out
-- (migrations run once, so the UPDATE never touches later sign-ups). NULL = not verified yet.
-- 0012 and 0013 are taken by other work (Massachusetts data, API keys).
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at timestamptz;
UPDATE users SET email_verified_at = created_at WHERE email_verified_at IS NULL;
