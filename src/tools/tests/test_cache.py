import asyncio
import time

from earthgrep_tools import cache as cache_mod
from earthgrep_tools.cache import Cache, MemoryCache, key_hash


def test_key_hash_is_stable_and_order_free_for_dicts():
    assert key_hash("a", {"x": 1, "y": 2}) == key_hash("a", {"y": 2, "x": 1})
    assert key_hash("a", 1) != key_hash("a", 2)
    assert len(key_hash("x")) == 24


def test_memory_cache_expiry_and_size_bound(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cache_mod.time, "monotonic", lambda: now[0])
    m = MemoryCache(max_bytes=10)

    async def go():
        await m.set("a", b"12345", ttl_s=5)
        await m.set("b", b"67890", ttl_s=50)
        assert await m.get("a") == b"12345"
        await m.set("c", b"xx", ttl_s=50)  # over 10 bytes: the least recently used ("b") goes
        assert await m.get("b") is None
        now[0] += 10
        assert await m.get("a") is None  # expired
        assert await m.get("c") == b"xx"
        await m.set("huge", b"x" * 11, ttl_s=5)  # larger than the cache: not stored
        assert await m.get("huge") is None

    asyncio.run(go())


def test_cache_without_redis_uses_memory_and_json():
    async def go():
        c = Cache(None)
        assert c.backend == "memory"
        await c.set_json("k", "1", {"a": [1, 2]})
        assert await c.get_json("k", "1") == {"a": [1, 2]}
        assert await c.get_json("k", "2") is None
        await c.set("k", "zero", b"x", ttl_s=0)  # ttl 0 = do not cache
        assert await c.get("k", "zero") is None
        await c.aclose()

    asyncio.run(go())


def test_unreachable_redis_falls_back_to_memory():
    async def go():
        c = Cache("redis://127.0.0.1:1/0")  # nothing listens on port 1
        assert c.backend == "redis"
        await c.set("k", "1", b"v")
        assert c.backend == "memory"  # marked down for REDIS_RETRY_S
        assert await c.get("k", "1") == b"v"
        await c.slot("svc", 0.01)
        await c.aclose()

    asyncio.run(go())


def test_memory_slot_spaces_calls():
    async def go():
        m = MemoryCache()
        t0 = time.monotonic()
        for _ in range(3):
            await m.slot("svc", 0.05)
        return time.monotonic() - t0

    assert asyncio.run(go()) >= 0.09
