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


async def test_cache_survives_a_reset_pooled_connection():
    """21 Oct 2026: an idle pooled connection to eg-core came back "Connection reset by peer"; the cache fell back to
    memory for REDIS_RETRY_S and every chip the API served in that window was a 404. Now it reconnects and retries."""
    import socket
    import struct

    conns = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        conns.append(writer)
        first = len(conns) == 1
        while line := await reader.readline():  # RESP arrays: *<n>, then $<len> + value per argument
            if not line.startswith(b"*"):
                continue
            args = []
            for _ in range(int(line[1:])):
                await reader.readline()
                args.append((await reader.readline()).strip())
            if args[0].upper() == b"GET" and first:  # the stale connection: reset on the first real command
                sock = writer.get_extra_info("socket")
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                writer.transport.abort()
                return
            replies = {b"GET": b"$3\r\npng\r\n", b"PING": b"+PONG\r\n"}
            writer.write(replies.get(args[0].upper(), b"+OK\r\n"))
            await writer.drain()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    c = Cache(f"redis://127.0.0.1:{port}/0")
    try:
        got = await asyncio.wait_for(c.get("chip", "abc"), 10)
    finally:
        await c._redis.aclose()
        for w in conns:
            w.close()
        server.close()
    assert got == b"png"
    assert c.backend == "redis"
    assert len(conns) == 2
