"""User accounts in Postgres (migration 0003_users.sql): users and invite/reset links, plus a short in-process cache
so the login check on every request does not hit the database.

Anyone can make an account with an email and a password (POST /session/signup). It is mailed a verify link, and until
the link is opened (POST /session/verify) the account can sign in but not use the app (session.require_session).
Accounts made any other way count as verified. An admin can also make a link (POST /invites) and send it themselves;
the person sets their password on it. A reset link is the same thing for an existing account, and POST
/session/forgot mails one. The first admin is created on an empty users table
with the old shared password (POST /session/setup). The user id is on every job and query_runs row, so cost can be
added up per user."""

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from asyncpg.exceptions import InterfaceError, PostgresConnectionError

# A pooled connection that died under us (e.g. ConnectionDoesNotExistError): worth one retry on a fresh one.
DB_CONNECTION_ERRORS: tuple[type[Exception], ...] = (PostgresConnectionError, InterfaceError)
INVITE_TTL = timedelta(days=7)
RESET_TTL = timedelta(hours=2)  # a mailed reset link (mail.py says the same)
VERIFY_TTL = timedelta(days=7)  # a mailed verify link (mail.py says the same)
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("not a password")  # verified against when the email is unknown: same time either way


@dataclass(frozen=True)
class User:
    id: str
    email: str
    name: str
    role: str  # admin | member
    status: str  # active | disabled
    session_version: int
    created_at: datetime
    last_login_at: datetime | None = None
    email_verified_at: datetime | None = None  # None: signed up, verify link not opened yet (migration 0014)
    password_hash: str = field(default="", repr=False)

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


@dataclass(frozen=True)
class Invite:
    kind: str  # invite | reset
    email: str
    role: str
    user_id: str | None
    expires_at: datetime
    used_at: datetime | None = None

    def usable(self) -> bool:
        return self.used_at is None and self.expires_at > datetime.now(UTC)


class EmailTaken(Exception):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """argon2 check (~50 ms CPU: call it in a thread). No hash means no match, but costs the same time."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and bool(password_hash)
    except VerificationError, InvalidHashError:
        return False


def new_token() -> tuple[str, str]:
    """(token for the link, sha256 hex to store)."""
    token = secrets.token_urlsafe(24)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AccountStore(Protocol):
    async def count_users(self) -> int: ...
    async def by_id(self, user_id: str) -> User | None: ...
    async def by_email(self, email: str) -> User | None: ...
    async def list_users(self) -> list[User]: ...
    async def create_user(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
        role: str,
        only_if_empty: bool = False,
        verified: bool = True,
    ) -> User | None:
        """None when only_if_empty and a user exists already; EmailTaken when the email has an account.
        verified=False only for open sign-up: the account waits for its verify link."""
        ...

    async def update_user(
        self,
        user_id: str,
        *,
        role: str | None = None,
        status: str | None = None,
        password_hash: str | None = None,
        email_verified: bool | None = None,
    ) -> User | None:
        """Changing status or password bumps session_version, which signs the user out everywhere. email_verified=True
        keeps an earlier verification time; False makes the account wait for a verify link again."""
        ...

    async def touch_login(self, user_id: str) -> None: ...
    async def create_invite(self, token_hash: str, invite: Invite, created_by: str | None) -> None: ...
    async def get_invite(self, token_hash: str) -> Invite | None: ...
    async def claim_invite(self, token_hash: str) -> bool:
        """Mark the invite used if it still is usable. True for exactly one caller."""
        ...


_USER_COLS = (
    "id, email, name, role, status, session_version, created_at, last_login_at, email_verified_at, password_hash"
)


def _user(row: Any) -> User | None:
    return None if row is None else User(**dict(row))


class PgAccounts:
    """AccountStore on asyncpg with a small pool (opened in the API's lifespan)."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._pool: Any = None

    async def open(self) -> None:
        import asyncpg

        # command_timeout: a pooled connection that died without a reset (4 Nov 2026 on dev) otherwise hangs a query
        # ~15 min until TCP gives up. max_inactive_connection_lifetime: close idle connections before they go stale.
        self._pool = await asyncpg.create_pool(
            self.dsn, min_size=1, max_size=5, timeout=10, command_timeout=10, max_inactive_connection_lifetime=60
        )

    @property
    def pool(self) -> Any:
        """The asyncpg pool (open() made it); the API key store shares it."""
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    async def count_users(self) -> int:
        return await self._pool.fetchval("SELECT count(*) FROM users")

    async def by_id(self, user_id: str) -> User | None:
        return _user(await self._pool.fetchrow(f"SELECT {_USER_COLS} FROM users WHERE id = $1", user_id))

    async def by_email(self, email: str) -> User | None:
        e = normalize_email(email)
        return _user(await self._pool.fetchrow(f"SELECT {_USER_COLS} FROM users WHERE email = $1", e))

    async def list_users(self) -> list[User]:
        rows = await self._pool.fetch(f"SELECT {_USER_COLS} FROM users ORDER BY created_at")
        return [u for u in map(_user, rows) if u is not None]

    async def create_user(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
        role: str,
        only_if_empty: bool = False,
        verified: bool = True,
    ) -> User | None:
        import asyncpg

        guard = "WHERE NOT EXISTS (SELECT 1 FROM users)" if only_if_empty else ""
        verified_at = "now()" if verified else "NULL"
        sql = (
            "INSERT INTO users (id, email, name, password_hash, role, email_verified_at) "
            f"SELECT $1, $2, $3, $4, $5, {verified_at} {guard} RETURNING {_USER_COLS}"
        )
        async with self._pool.acquire() as conn, conn.transaction():
            if only_if_empty:  # two first-admin setups at once: the second waits, then sees the first user
                await conn.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
            try:
                row = await conn.fetchrow(sql, uuid.uuid4().hex, normalize_email(email), name, password_hash, role)
            except asyncpg.UniqueViolationError as e:
                raise EmailTaken(email) from e
        return _user(row)

    async def update_user(
        self,
        user_id: str,
        *,
        role: str | None = None,
        status: str | None = None,
        password_hash: str | None = None,
        email_verified: bool | None = None,
    ) -> User | None:
        bump = 1 if status is not None or password_hash is not None else 0
        row = await self._pool.fetchrow(
            "UPDATE users SET role = coalesce($2, role), status = coalesce($3, status), "
            "password_hash = coalesce($4, password_hash), session_version = session_version + $5, "
            "email_verified_at = CASE WHEN $6::boolean IS NULL THEN email_verified_at "
            "WHEN $6::boolean THEN coalesce(email_verified_at, now()) ELSE NULL END "
            f"WHERE id = $1 RETURNING {_USER_COLS}",
            user_id,
            role,
            status,
            password_hash,
            bump,
            email_verified,
        )
        return _user(row)

    async def touch_login(self, user_id: str) -> None:
        await self._pool.execute("UPDATE users SET last_login_at = now() WHERE id = $1", user_id)

    async def create_invite(self, token_hash: str, invite: Invite, created_by: str | None) -> None:
        await self._pool.execute(
            "INSERT INTO invites (token_hash, kind, email, role, user_id, created_by, expires_at) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)",
            token_hash,
            invite.kind,
            normalize_email(invite.email),
            invite.role,
            invite.user_id,
            created_by,
            invite.expires_at,
        )

    async def get_invite(self, token_hash: str) -> Invite | None:
        row = await self._pool.fetchrow(
            "SELECT kind, email, role, user_id, expires_at, used_at FROM invites WHERE token_hash = $1", token_hash
        )
        return None if row is None else Invite(**dict(row))

    async def claim_invite(self, token_hash: str) -> bool:
        done = await self._pool.execute(
            "UPDATE invites SET used_at = now() WHERE token_hash = $1 AND used_at IS NULL AND expires_at > now()",
            token_hash,
        )
        return done == "UPDATE 1"


class UserCache:
    """by_id with a TTL, per process. A disabled user or a password change reaches the other App VMs within ttl_s."""

    def __init__(self, store: AccountStore, ttl_s: float = 30.0) -> None:
        self.store, self.ttl_s = store, ttl_s
        self._d: dict[str, tuple[float, User | None]] = {}

    async def get(self, user_id: str) -> User | None:
        hit = self._d.get(user_id)
        # Not verified yet: always ask the database, so the link opened on another App VM (or the phone) lets the
        # waiting browser in at once. Only those few accounts pay the read.
        if hit and time.monotonic() - hit[0] < self.ttl_s and (hit[1] is None or hit[1].email_verified):
            return hit[1]
        u = await self.store.by_id(user_id)
        if len(self._d) > 10_000:
            self._d.clear()
        self._d[user_id] = (time.monotonic(), u)
        return u

    def put(self, u: User) -> None:
        self._d[u.id] = (time.monotonic(), u)
