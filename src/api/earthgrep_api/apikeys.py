"""API keys (migration 0013_api_keys.sql, docs/api-keys.md): one key per account, for POST /agent/messages.

The key is `eg_` + 43 random URL-safe characters (256 bits). Only its sha256 is stored, so a lookup by hash is enough
(no slow hash needed for a random key). The full key is shown once, when it is made. Regenerating replaces the key in
place: the old one stops at once, and the spend stays with the account, so a new key never means a new $2.

Spend = the cost ledger (llm_calls) of the jobs that came in through the key (api_key_jobs). The cap is hard: each
API message gets the key's remaining dollars as its budget, and the worker's meter stops every model call of that
message (checks too) at that budget (earthgrep_agents.v2.meter). A key runs one message at a time, so two parallel
messages can never each spend the rest."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from fastapi import Request

from earthgrep_api.errors import ApiError

KEY_PREFIX = "eg_"
SHOWN_CHARS = 10  # "eg_" + 7: enough to tell two keys apart in the settings
MIN_LEFT_USD = 0.05  # below this a key can't start a message (402): a message needs a few model calls


@dataclass(frozen=True)
class ApiKey:
    user_id: str
    prefix: str
    limit_usd: float
    created_at: datetime
    last_used_at: datetime | None = None
    active: bool = True  # False once revoked (the row stays: it holds the limit)


def new_key() -> tuple[str, str, str]:
    """(full key for the user, sha256 hex to store, prefix to show)."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key_hash(key), key[:SHOWN_CHARS]


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def bearer(request: Request) -> str | None:
    """The key of `Authorization: Bearer eg_...`, else None."""
    h = request.headers.get("authorization", "")
    scheme, _, value = h.partition(" ")
    value = value.strip()
    return value if scheme.lower() == "bearer" and value.startswith(KEY_PREFIX) else None


class ApiKeyStore(Protocol):
    async def get(self, user_id: str) -> ApiKey | None: ...
    async def by_hash(self, key_hash: str) -> ApiKey | None:
        """The active key with this hash, else None."""
        ...

    async def put(self, user_id: str, key_hash: str, prefix: str, limit_usd: float) -> ApiKey:
        """Make the account's key or replace it (limit_usd applies only to a new row; a replaced key keeps its)."""
        ...

    async def revoke(self, user_id: str) -> bool: ...
    async def touch(self, user_id: str) -> None: ...
    async def add_job(self, user_id: str, job_id: str, agent: str) -> None: ...
    async def job_agent(self, user_id: str, job_id: str) -> str | None:
        """The agent of an API job of this account, else None."""
        ...

    async def spent_usd(self, user_id: str) -> float: ...


_COLS = "user_id, prefix, limit_usd, created_at, last_used_at, key_hash IS NOT NULL AS active"


def _key(row: Any) -> ApiKey | None:
    if row is None:
        return None
    return ApiKey(
        user_id=row["user_id"], prefix=row["prefix"], limit_usd=float(row["limit_usd"]), created_at=row["created_at"],
        last_used_at=row["last_used_at"], active=row["active"],
    )  # fmt: skip


class PgApiKeys:
    """ApiKeyStore on the accounts' asyncpg pool (PgAccounts opens and closes it)."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def get(self, user_id: str) -> ApiKey | None:
        return _key(await self.pool.fetchrow(f"SELECT {_COLS} FROM api_keys WHERE user_id = $1", user_id))

    async def by_hash(self, key_hash: str) -> ApiKey | None:
        return _key(await self.pool.fetchrow(f"SELECT {_COLS} FROM api_keys WHERE key_hash = $1", key_hash))

    async def put(self, user_id: str, key_hash: str, prefix: str, limit_usd: float) -> ApiKey:
        row = await self.pool.fetchrow(
            "INSERT INTO api_keys (user_id, key_hash, prefix, limit_usd) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (user_id) DO UPDATE SET key_hash = EXCLUDED.key_hash, prefix = EXCLUDED.prefix, "
            f"created_at = now(), last_used_at = NULL RETURNING {_COLS}",
            user_id,
            key_hash,
            prefix,
            limit_usd,
        )
        k = _key(row)
        assert k is not None
        return k

    async def revoke(self, user_id: str) -> bool:
        done = await self.pool.execute(
            "UPDATE api_keys SET key_hash = NULL WHERE user_id = $1 AND key_hash IS NOT NULL", user_id
        )
        return done == "UPDATE 1"

    async def touch(self, user_id: str) -> None:
        await self.pool.execute("UPDATE api_keys SET last_used_at = now() WHERE user_id = $1", user_id)

    async def add_job(self, user_id: str, job_id: str, agent: str) -> None:
        await self.pool.execute(
            "INSERT INTO api_key_jobs (job_id, user_id, agent) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            job_id,
            user_id,
            agent,
        )

    async def job_agent(self, user_id: str, job_id: str) -> str | None:
        sql = "SELECT agent FROM api_key_jobs WHERE job_id = $1 AND user_id = $2"
        return await self.pool.fetchval(sql, job_id, user_id)

    async def spent_usd(self, user_id: str) -> float:
        # user_id on both sides: llm_calls is indexed on (user_id, created_at), not on job_id
        v = await self.pool.fetchval(
            "SELECT coalesce(sum(usd), 0) FROM llm_calls WHERE user_id = $1 "
            "AND job_id IN (SELECT job_id FROM api_key_jobs WHERE user_id = $1)",
            user_id,
        )
        return float(v)


class MemoryApiKeys:
    """ApiKeyStore in dicts: laptop runs without Postgres and the API tests. `costs` stands in for the ledger."""

    def __init__(self) -> None:
        self.keys: dict[str, tuple[str | None, ApiKey]] = {}
        self.jobs: dict[str, tuple[str, str]] = {}  # job_id -> (user_id, agent)
        self.costs: dict[str, float] = {}  # job_id -> usd

    async def get(self, user_id: str) -> ApiKey | None:
        hit = self.keys.get(user_id)
        return hit[1] if hit else None

    async def by_hash(self, key_hash: str) -> ApiKey | None:
        return next((k for h, k in self.keys.values() if h == key_hash), None)

    async def put(self, user_id: str, key_hash: str, prefix: str, limit_usd: float) -> ApiKey:
        old = await self.get(user_id)
        k = ApiKey(user_id=user_id, prefix=prefix, limit_usd=old.limit_usd if old else limit_usd,
                   created_at=datetime.now(UTC))  # fmt: skip
        self.keys[user_id] = (key_hash, k)
        return k

    async def revoke(self, user_id: str) -> bool:
        hit = self.keys.get(user_id)
        if hit is None or hit[0] is None:
            return False
        k = hit[1]
        self.keys[user_id] = (None, ApiKey(k.user_id, k.prefix, k.limit_usd, k.created_at, k.last_used_at, False))
        return True

    async def touch(self, user_id: str) -> None:
        h, k = self.keys[user_id]
        self.keys[user_id] = (h, ApiKey(k.user_id, k.prefix, k.limit_usd, k.created_at, datetime.now(UTC), k.active))

    async def add_job(self, user_id: str, job_id: str, agent: str) -> None:
        self.jobs.setdefault(job_id, (user_id, agent))

    async def job_agent(self, user_id: str, job_id: str) -> str | None:
        u, agent = self.jobs.get(job_id, ("", ""))
        return agent if u == user_id else None

    async def spent_usd(self, user_id: str) -> float:
        return sum(self.costs.get(j, 0.0) for j, (u, _) in self.jobs.items() if u == user_id)


def unauthorized() -> ApiError:
    return ApiError(401, "unauthenticated", "Send a valid API key: Authorization: Bearer eg_...")
