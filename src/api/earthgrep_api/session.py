"""Login session (frontend contract 4.2): an HttpOnly cookie `eg_session` holding {sid, uid, v}, signed with
EARTHGREP_SESSION_SECRET (itsdangerous, timestamped). Any App VM accepts any cookie, because they share the secret.
`uid` is the account (earthgrep_api.accounts), `v` its session_version: disabling a user or changing their password
bumps the version and so ends every session of that user. `sid` is per login (job idempotency keys hang on it).
The mailed verify link (accounts.VERIFY_TTL) is signed with the same secret: {uid, e} under its own salt."""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from earthgrep_api.accounts import VERIFY_TTL, User
from earthgrep_api.errors import ApiError
from earthgrep_api.settings import ApiSettings

COOKIE = "eg_session"


@dataclass(frozen=True)
class Caller:
    """The logged-in user of a request."""

    user: User
    session_id: str
    expires_at: datetime

    @property
    def user_id(self) -> str:
        return self.user.id


class SessionCodec:
    def __init__(self, settings: ApiSettings) -> None:
        # Without a secret (laptop, tests) cookies are signed with a random per-process key: they die on restart.
        secret = settings.session_secret or secrets.token_hex(32)
        self._s = URLSafeTimedSerializer(secret, salt="eg-session-v2")  # v1 cookies (shared password) are invalid
        self._verify = URLSafeTimedSerializer(secret, salt="eg-verify-email")
        self.max_age = settings.session_max_age_s
        self.secure = settings.cookie_secure

    def issue(self, response: Response, user: User) -> str:
        sid = secrets.token_urlsafe(18)
        response.set_cookie(
            COOKIE,
            self._s.dumps({"sid": sid, "uid": user.id, "v": user.session_version}),
            max_age=self.max_age,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path="/",
        )
        return sid

    def verify_token(self, user: User) -> str:
        """The token of a verify link for the user's email (no database row: opening it twice does no harm)."""
        return self._verify.dumps({"uid": user.id, "e": user.email})

    def read_verify_token(self, token: str) -> tuple[str, str] | None:
        """(user id, email) of a validly signed verify token not older than VERIFY_TTL, else None."""
        try:
            data = self._verify.loads(token, max_age=int(VERIFY_TTL.total_seconds()))
        except SignatureExpired, BadSignature:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("uid"), str) or not isinstance(data.get("e"), str):
            return None
        return data["uid"], data["e"]

    def clear(self, response: Response) -> None:
        response.delete_cookie(COOKIE, path="/", httponly=True, secure=self.secure, samesite="lax")

    def read(self, request: Request) -> tuple[str, str, int, datetime] | None:
        """(session id, user id, session version, expiry) of a validly signed cookie, else None."""
        raw = request.cookies.get(COOKIE)
        if not raw:
            return None
        try:
            data, signed_at = self._s.loads(raw, max_age=self.max_age, return_timestamp=True)
        except SignatureExpired, BadSignature:
            return None
        if not isinstance(data, dict):
            return None
        sid, uid, v = data.get("sid"), data.get("uid"), data.get("v")
        if not (isinstance(sid, str) and isinstance(uid, str) and isinstance(v, int)):
            return None
        return sid, uid, v, signed_at.astimezone(UTC) + timedelta(seconds=self.max_age)


async def current_caller(request: Request) -> Caller | None:
    """The request's logged-in, active user, or None. The email may not be verified yet: require_session checks."""
    s = request.app.state.sessions.read(request)
    users = request.app.state.users
    if s is None or users is None:
        return None
    sid, uid, v, expires_at = s
    user = await users.get(uid)
    if user is None or user.status != "active" or user.session_version != v:
        return None
    return Caller(user=user, session_id=sid, expires_at=expires_at)


async def require_login(request: Request) -> Caller:
    """FastAPI dependency: the logged-in user, verified or not, or 401 unauthenticated. Only for asking for a new
    verify link; everything else uses require_session."""
    caller = await current_caller(request)
    if caller is None:
        raise ApiError(401, "unauthenticated", "Please log in again.")
    return caller


async def require_session(request: Request) -> Caller:
    """FastAPI dependency: the logged-in user with a verified email, or 401 unauthenticated / 403 email_unverified."""
    caller = await require_login(request)
    if not caller.user.email_verified:
        raise ApiError(403, "email_unverified", "Please confirm your email first. Open the link we mailed you.")
    return caller


async def require_admin(request: Request) -> Caller:
    caller = await require_session(request)
    if caller.user.role != "admin":
        raise ApiError(403, "forbidden", "Only admins can do this.")
    return caller


def client_ip(request: Request) -> str:
    """The browser's IP. The only way in is the Cloudflare tunnel (api listens on 127.0.0.1 / the compose network), so
    CF-Connecting-IP is set by Cloudflare and trustworthy; X-Forwarded-For covers the laptop nginx proxy."""
    ip = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return ip or (request.client.host if request.client else "unknown")
