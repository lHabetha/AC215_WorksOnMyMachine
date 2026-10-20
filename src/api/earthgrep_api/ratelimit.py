"""Fixed-window rate limits in Redis (frontend contract 4.7): 30 jobs per session per hour, 300 jobs per day in
total, 10 password attempts per IP per 10 minutes."""

from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis


async def hit(r: Redis, key: str, limit: int, window_s: int) -> int | None:
    """Count one hit. Returns None if within the limit, else the seconds until the window resets (the hit is not
    counted then, so a blocked client does not extend its own window)."""
    async with r.pipeline(transaction=True) as p:
        p.incr(key)
        p.expire(key, window_s, nx=True)
        n, _ = await p.execute()
    if n <= limit:
        return None
    await r.decr(key)
    ttl = await r.ttl(key)
    return max(int(ttl), 1)


async def undo(r: Redis, key: str) -> None:
    await r.decr(key)


def day_key_and_window() -> tuple[str, int]:
    """Key for today's (UTC) global job count and the seconds until midnight UTC."""
    now = datetime.now(UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return f"rl:jobs:day:{now:%Y%m%d}", max(int((midnight - now).total_seconds()), 1)
