"""API settings: the shared earthgrep Settings plus login and rate limits (frontend contract 4.2, 4.7)."""

from pathlib import Path
from typing import Literal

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
    signup_open: bool = True  # EARTHGREP_SIGNUP_OPEN=false: only invite links make accounts
    signups_per_ip_hour: int = Field(10, ge=1)
    resets_per_ip_hour: int = Field(10, ge=1)
    resets_per_email_hour: int = Field(3, ge=1)
    email_verification: bool = True  # EARTHGREP_EMAIL_VERIFICATION=false: sign-ups count as verified (laptop, no SES)
    verify_mails_per_hour: int = Field(3, ge=1)  # per account: "Send the link again" (the sign-up mail counts)
    public_url: str = "https://app.earthgrep.com"  # EARTHGREP_PUBLIC_URL: origin of mailed links, never the Host header
    mail_from: str = "Earthgrep <noreply@earthgrep.com>"
    ses_region: str = "us-west-2"
    api_key_limit_usd: float = Field(2.0, gt=0)  # EARTHGREP_API_KEY_LIMIT_USD: a new key's hard cap (apikeys.py)
    # GET /api/v1/ops/status (ops_status.py): runner state for cloud threads; unset bucket = the endpoint does not exist
    ops_status_bucket: str | None = None  # EARTHGREP_OPS_STATUS_BUCKET: the ops bucket (status/ops/*.json)
    ops_token_sha256: str | None = None  # EARTHGREP_OPS_TOKEN_SHA256: hex SHA-256 of the X-Ops-Token (not the token)
    # Assessor mode (earthgrep_api.assessor, docs/assessor/CONTRACT.md): the release comes from a local folder or S3;
    # neither set = the /assessor endpoints answer 503 assessor_unavailable
    assessor_dir: Path | None = None  # EARTHGREP_ASSESSOR_DIR: folder with manifest.json, assessor.sqlite, packs
    assessor_s3: str | None = None  # EARTHGREP_ASSESSOR_S3: s3://bucket/prefix/ of one release
    assessor_s3_region: str = "us-west-2"
    assessor_cache_dir: Path | None = None  # where the S3 copy of assessor.sqlite is kept (default: system temp)
    assessor_photo_cache_mb: int = Field(64, ge=0)  # in-process LRU of photo bytes
    assessor_model: str = "claude-haiku-5-5"  # GET /assessor/search reads the question with this model
    assessor_llm_timeout_s: float = Field(4.0, gt=0, le=30)
    assessor_check_model: str = "claude-opus-5-5"  # POST /assessor/properties/{id}/ai-check looks with this model
    assessor_check_timeout_s: float = Field(90.0, gt=0, le=300)
    require_search: bool = True  # POST /jobs answers 503 search_unavailable while search is not up
    frontend_dist: Path = Path("/app/frontend/dist")  # the built SPA (src/frontend), served if index.html exists
    # Feature flags for GET /session (SessionFeatures): the agent worker's env names (AgentSettings), same compose env
    agent_harness: Literal["ms2", "v2"] = Field("ms2", validation_alias="AGENT_HARNESS")
    show_cost: bool = Field(True, validation_alias="AGENT_SHOW_COST")
    process_detail: Literal["full", "summary"] = Field("full", validation_alias="AGENT_PROCESS_DETAIL")
    thinking_display: Literal["summarized", "omitted"] = Field("summarized", validation_alias="AGENT_THINKING_DISPLAY")
    polygons: bool = Field(False, validation_alias="AGENT_POLYGONS")
    lr: bool = Field(True, validation_alias="AGENT_LR")
