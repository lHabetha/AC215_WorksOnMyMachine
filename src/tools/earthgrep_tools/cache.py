"""Cache and rate-limit slots: Redis when REDIS_URL is set and reachable, otherwise process memory.

Redis keys (all under ToolSettings.cache_prefix, default "tools:"): `<prefix><kind>:<hash>` for cached responses
and chips, `<prefix>rl:<service>` for rate-limit slots. Every value expires after cache_ttl_s (24 h). When Redis
fails, the call falls back to memory and Redis is retried after REDIS_RETRY_S, so a Redis outage slows the agents
down (no shared cache, per-process rate limits) but never breaks them.
"""

import asyncio
import contextlib
import hashlib
import json
import time
from collections import OrderedDict
from typing import Any

from earthgrep.runlog import get_logger

log = get_logger("tools")
REDIS_RETRY_S = 30.0


def key_hash(*parts: object) -> str:
    """Stable short hash of the parts (JSON with sorted keys), used in cache keys and chip ids."""
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


class MemoryCache:
    """LRU of bytes with per-entry expiry, bounded by total size (chips are ~0.3-0.7 MB each)."""

    def __init__(self, max_bytes: int = 256 * 2**20) -> None:
        self.max_bytes = max_bytes
        self._data: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._size = 0
        self._slots: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, key: str) -> bytes | None:
        hit = self._data.get(key)
        if hit is None:
            return None
        if hit[0] < time.monotonic():
            self._drop(key)
            return None
        self._data.move_to_end(key)
        return hit[1]

    async def set(self, key: str, value: bytes, ttl_s: float) -> None:
        if key in self._data:
            self._drop(key)
        if len(value) > self.max_bytes:
            return
        self._data[key] = (time.monotonic() + ttl_s, value)
        self._size += len(value)
        while self._size > self.max_bytes:
            self._drop(next(iter(self._data)))

    def _drop(self, key: str) -> None:
        self._size -= len(self._data.pop(key)[1])

    async def slot(self, name: str, interval_s: float) -> None:
        """Wait until at least interval_s has passed since the previous slot of `name` in this process."""
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:
            wait = self._slots.get(name, 0.0) + interval_s - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._slots[name] = time.monotonic()


class Cache:
    """Redis-backed cache with the memory cache as fallback. `slot()` is a rate limit shared by every worker that
    uses the same Redis (Nominatim's 1 request/s is per site, not per process)."""

    def __init__(self, redis_url: str | None, prefix: str = "tools:", ttl_s: float = 24 * 3600) -> None:
        self.prefix = prefix
        self.ttl_s = ttl_s
        self.memory = MemoryCache()
        self._redis: Any = None
        self._down_until = 0.0
        if redis_url:
            import redis.asyncio as redis

            from earthgrep.jobs import connection_options

            # A stale pooled connection is retried on a fresh one, so one reset no longer sends every chip to memory
            # for REDIS_RETRY_S (where the API, a different process, cannot find it).
            self._redis = redis.Redis.from_url(
                redis_url, socket_timeout=2, socket_connect_timeout=2, **connection_options()
            )

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None and time.monotonic() >= self._down_until else "memory"

    def _failed(self, op: str, err: Exception) -> None:
        self._down_until = time.monotonic() + REDIS_RETRY_S
        log.warning("redis unavailable, using memory", extra={"op": op, "error": str(err)[:200]})

    async def get(self, kind: str, key: str) -> bytes | None:
        k = f"{self.prefix}{kind}:{key}"
        if self.backend == "redis":
            try:
                return await self._redis.get(k)
            except Exception as e:  # any Redis failure means: fall back to memory
                self._failed("get", e)
        return await self.memory.get(k)

    async def set(self, kind: str, key: str, value: bytes, ttl_s: float | None = None) -> None:
        k = f"{self.prefix}{kind}:{key}"
        ttl = self.ttl_s if ttl_s is None else ttl_s
        if ttl <= 0:
            return
        if self.backend == "redis":
            try:
                await self._redis.set(k, value, ex=max(1, int(ttl)))
                return
            except Exception as e:
                self._failed("set", e)
        await self.memory.set(k, value, ttl)

    async def get_json(self, kind: str, key: str) -> Any:
        raw = await self.get(kind, key)
        return None if raw is None else json.loads(raw)

    async def set_json(self, kind: str, key: str, value: Any, ttl_s: float | None = None) -> None:
        await self.set(kind, key, json.dumps(value, separators=(",", ":")).encode(), ttl_s)

    async def slot(self, name: str, interval_s: float) -> None:
        """Rate limit: return once this caller may send the next request to `name`."""
        if interval_s <= 0:
            return
        if self.backend == "redis":
            k = f"{self.prefix}rl:{name}"
            ms = max(1, int(interval_s * 1000))
            try:
                for _ in range(600):  # each loop waits for the current holder's slot to expire
                    if await self._redis.set(k, b"1", nx=True, px=ms):
                        return
                    left = await self._redis.pttl(k)
                    await asyncio.sleep(max(left, 5) / 1000)
                return
            except Exception as e:
                self._failed("slot", e)
        await self.memory.slot(name, interval_s)

    async def aclose(self) -> None:
        if self._redis is not None:
            with contextlib.suppress(Exception):  # closing a dead connection
                await self._redis.aclose()
