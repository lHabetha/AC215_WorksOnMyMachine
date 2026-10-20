"""Shared-password session (frontend contract 4.2): argon2id hash check, and an HttpOnly cookie `eg_session` that holds
a random session id signed with EARTHGREP_SESSION_SECRET (itsdangerous, timestamped). Any App VM accepts any cookie,
because they share the secret. No user accounts; the session id is what jobs and rate limits hang on."""

import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from earthgrep_api.errors import ApiError
from earthgrep_api.settings import ApiSettings

COOKIE = "eg_session"
_hasher = PasswordHasher()


class SessionCodec:
    def __init__(self, settings: ApiSettings) -> None:
        # Without a secret (laptop, tests) cookies are signed with a random per-process key: they die on restart.
        secret = settings.session_secret or secrets.token_hex(32)
        self._s = URLSafeTimedSerializer(secret, salt="eg-session-v1")
        self.max_age = settings.session_max_age_s
        self.secure = settings.cookie_secure

    def issue(self, response: Response) -> str:
        sid = secrets.token_urlsafe(18)
        response.set_cookie(
            COOKIE,
            self._s.dumps({"sid": sid}),
            max_age=self.max_age,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path="/",
        )
        return sid

    def clear(self, response: Response) -> None:
        response.delete_cookie(COOKIE, path="/", httponly=True, secure=self.secure, samesite="lax")

    def read(self, request: Request) -> tuple[str, datetime] | None:
        """(session id, expiry) of a valid cookie, else None."""
        raw = request.cookies.get(COOKIE)
        if not raw:
            return None
        try:
            data, signed_at = self._s.loads(raw, max_age=self.max_age, return_timestamp=True)
        except SignatureExpired, BadSignature:
            return None
        sid = data.get("sid") if isinstance(data, dict) else None
        if not isinstance(sid, str):
            return None
        return sid, signed_at.astimezone(UTC) + timedelta(seconds=self.max_age)


def password_ok(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False  # no password set yet: nobody gets in
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError, InvalidHashError:
        return False


def require_session(request: Request) -> str:
    """FastAPI dependency: the caller's session id, or 401 unauthenticated."""
    s = request.app.state.sessions.read(request)
    if s is None:
        raise ApiError(401, "unauthenticated", "Please log in again.")
    return s[0]


def client_ip(request: Request) -> str:
    """The browser's IP. The only way in is the Cloudflare tunnel (api listens on 127.0.0.1 / the compose network), so
    CF-Connecting-IP is set by Cloudflare and trustworthy; X-Forwarded-For covers the laptop nginx proxy."""
    ip = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return ip or (request.client.host if request.client else "unknown")
