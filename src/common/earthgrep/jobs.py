"""Job store and job events in Redis (docs/ms2/agent-contracts.md "Queue and job store"; events: frontend contract 4.4).

Keys (all expire 24 h after the last write):
- `job:{id}` hash: status, session_id, conversation_id, client_msg_id, text, options (JSON), created_at, updated_at,
  last_seq;
- `job:{id}:events` list of JSON events `{seq, type, at, data}`, seq from 1, append-only;
- `idem:{session_id}:{client_msg_id}` -> job id (idempotent create);
- `chip:{chip_id}` -> PNG bytes of an imagery chip the agent looked at (served by GET /api/v1/chips/{chip_id}).

The API writes the job and its first event, the agent worker appends the rest with `append_event()`. Every function
takes a `redis.asyncio.Redis` created with `decode_responses=False` (the mode arq needs), so values come back as bytes.
"""

import json
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis

QUEUE_NAME = "earthgrep:jobs"  # arq queue; the API enqueues run_job(job_id)
JOB_TTL_S = 24 * 3600
INFLIGHT_KEY = "claude:inflight"  # shared count of Anthropic calls in flight (all workers)
TERMINAL = frozenset({"done", "failed"})


def job_key(job_id: str) -> str:
    return f"job:{job_id}"


def events_key(job_id: str) -> str:
    return f"job:{job_id}:events"


def idem_key(session_id: str, client_msg_id: str) -> str:
    return f"idem:{session_id}:{client_msg_id}"


def chip_key(chip_id: str) -> str:
    return f"chip:{chip_id}"


def now_iso() -> str:
    """UTC time as in the API contract: 2026-10-20T14:03:11Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Atomic append: seq = HINCRBY last_seq, so seq order = list order even with several writers (the API's first event,
# parallel vision checks in the worker). The event JSON is built in Python without its seq; Lua prepends it.
# Returns 0 when the job hash no longer exists (expired), so a late write never resurrects a job.
_APPEND = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
local seq = redis.call('HINCRBY', KEYS[1], 'last_seq', 1)
redis.call('RPUSH', KEYS[2], '{"seq":' .. seq .. ',' .. string.sub(ARGV[1], 2))
redis.call('HSET', KEYS[1], 'updated_at', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('EXPIRE', KEYS[2], ARGV[3])
return seq
"""


async def append_event(r: Redis, job_id: str, type: str, data: dict[str, Any]) -> int:
    """Append one event; returns its seq (0 if the job has expired). Events are never changed after this."""
    at = now_iso()
    body = json.dumps({"type": type, "at": at, "data": data}, separators=(",", ":"), default=str)
    seq = await r.eval(_APPEND, 2, job_key(job_id), events_key(job_id), body, at, str(JOB_TTL_S))  # ty: ignore[invalid-await]
    return int(seq)


async def create_job(
    r: Redis,
    *,
    job_id: str,
    session_id: str,
    conversation_id: str,
    client_msg_id: str,
    text: str,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write the job hash (status queued) and its first `status` event. Idempotency is the caller's job."""
    now = now_iso()
    fields = {
        "status": "queued",
        "session_id": session_id,
        "conversation_id": conversation_id,
        "client_msg_id": client_msg_id,
        "text": text,
        "options": json.dumps(options or {}),
        "created_at": now,
        "updated_at": now,
        "last_seq": 0,
    }
    async with r.pipeline(transaction=True) as p:
        p.hset(job_key(job_id), mapping=fields)
        p.expire(job_key(job_id), JOB_TTL_S)
        await p.execute()
    await append_event(r, job_id, "status", {"phase": "queued", "detail": None})
    return {k: v for k, v in fields.items() if k != "options"} | {"job_id": job_id}


async def set_status(r: Redis, job_id: str, status: str) -> None:
    """queued -> running -> done | failed. Writes the hash only; the worker emits the matching status event."""
    if await r.exists(job_key(job_id)):
        await r.hset(job_key(job_id), mapping={"status": status, "updated_at": now_iso()})  # ty: ignore[invalid-await]


def _s(v: bytes | str | None) -> str | None:
    return v.decode() if isinstance(v, bytes) else v


async def get_meta(r: Redis, job_id: str) -> dict[str, Any] | None:
    """The job hash as str values (options decoded), or None if it does not exist or has expired."""
    raw = await r.hgetall(job_key(job_id))  # ty: ignore[invalid-await]
    if not raw:
        return None
    meta: dict[str, Any] = {str(_s(k)): _s(v) for k, v in raw.items()}
    meta["options"] = json.loads(meta.get("options") or "{}")
    meta["last_seq"] = int(meta.get("last_seq") or 0)
    meta["job_id"] = job_id
    return meta


async def get_events(r: Redis, job_id: str, after: int = 0) -> list[dict[str, Any]]:
    """Events with seq > after. List index i holds seq i + 1."""
    raw = await r.lrange(events_key(job_id), max(after, 0), -1)  # ty: ignore[invalid-await]
    return [json.loads(e) for e in raw]


async def get_job(r: Redis, job_id: str, after: int = 0) -> dict[str, Any] | None:
    """The job as GET /api/v1/jobs/{id} returns it (plus session_id, which the API strips), or None."""
    meta = await get_meta(r, job_id)
    if meta is None:
        return None
    events = await get_events(r, job_id, after)
    last_seq = max([meta["last_seq"], *(e["seq"] for e in events)])
    return meta | {"last_seq": last_seq, "events": events}


async def store_chip(r: Redis, chip_id: str, png: bytes, ttl_s: int = JOB_TTL_S) -> None:
    await r.set(chip_key(chip_id), png, ex=ttl_s)


async def get_chip(r: Redis, chip_id: str) -> bytes | None:
    return await r.get(chip_key(chip_id))
