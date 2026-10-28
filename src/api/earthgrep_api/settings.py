"""API settings: the shared earthgrep Settings plus login and rate limits (frontend contract 4.2, 4.7)."""

from pathlib import Path

from pydantic import Field

from earthgrep.config import Settings


class ApiSettings(Settings):
    session_secret: str | None = None  # EARTHGREP_SESSION_SECRET: signs eg_session (same value on every App VM)
    app_password_hash: str | None = None  # EARTHGREP_APP_PASSWORD_HASH: argon2id hash of the old shared password,
    # now only needed once: it unlocks POST /session/setup (first admin) while the users table is empty
    cookie_secure: bool = True  # EARTHGREP_COOKIE_SECURE=false only for plain-http laptop runs
    session_max_age_s: int = 7 * 24 * 3600
    jobs_per_user_hour: int = Field(30, ge=1)
    jobs_per_day: int = Field(300, ge=1)  # all sessions together
    login_attempts: int = Field(10, ge=1)  # per IP per login_window_s
    login_window_s: int = Field(600, ge=1)
    require_search: bool = True  # POST /jobs answers 503 search_unavailable while search is not up
    frontend_dist: Path = Path("/app/frontend/dist")  # the built SPA (src/frontend), served if index.html exists
