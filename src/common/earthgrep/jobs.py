"""Job store and job events in Redis (docs/ms2/agent-contracts.md "Queue and job store"; events: frontend contract 4.4).

Keys (all expire 24 h after the last write):
- `job:{id}` hash: status, session_id, user_id, conversation_id, client_msg_id, text, options (JSON), created_at,
  updated_at, last_seq;
- `job:{id}:events` list of JSON events `{seq, type, at, data}`, seq from 1, append-only;
  cancel_requested (set by `request_cancel`: the user pressed Stop; the worker checks it between steps);
- `idem:{session_id}:{client_msg_id}` -> job id (idempotent create);
- `chip:{chip_id}` -> PNG bytes of an imagery chip the agent looked at (served by GET /api/v1/chips/{chip_id}).

The API writes the job and its first event, the agent worker appends the rest with `append_event()`. Every function
takes a `redis.asyncio.Redis` created with `decode_responses=False` (the mode arq needs), so values come back as bytes.
"""

import json
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

QUEUE_NAME = "earthgrep:jobs"  # arq queue; the API enqueues run_job(job_id)
JOB_TTL_S = 24 * 3600
INFLIGHT_KEY = "claude:inflight"  # shared count of Anthropic calls in flight (all workers)
TERMINAL = frozenset({"done", "failed", "cancelled"})


def connection_options() -> dict[str, Any]:
    """Options for every Redis client on the App VMs (pass to `from_url`). Pooled connections to eg-core that sat idle
    for hours come back as "Connection reset by peer" on first use (21 Oct 2026: every result thumbnail 404'd after a
    quiet morning). PING a connection before reusing it after 30 s idle, and on a connection error reconnect and retry
    the command (twice) instead of failing the request. Under uvloop a connection whose socket was closed raises a
    plain RuntimeError ("the handler is closed", 4 Nov 2026: /health 500s on dev) instead of a ConnectionError, so
    that counts as a connection error too."""
    return {
        "health_check_interval": 30,
        "socket_keepalive": True,
        "retry": Retry(ExponentialBackoff(cap=0.5, base=0.05), 2),
        "retry_on_error": [RedisConnectionError, RedisTimeoutError, RuntimeError],
    }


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
    user_id: str = "",
    agent: str = "default",
) -> dict[str, Any]:
    """Write the job hash (status queued) and its first `status` event. Idempotency is the caller's job.
    `agent`: the chat's agent (earthgrep.agent_schemas.AgentName), which the worker runs."""
    now = now_iso()
    fields = {
        "status": "queued",
        "session_id": session_id,
        "user_id": user_id,
        "conversation_id": conversation_id,
        "client_msg_id": client_msg_id,
        "text": text,
        "agent": agent,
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
    """The job as GET /api/v1/jobs/{id} returns it (plus session_id and user_id, which the API strips), or None."""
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


# ---- cancel (POST /api/v1/jobs/{id}/cancel; the v2 worker polls cancel_requested between steps) ------------------

# Ask once: only a job that exists and has not ended; the first request's time is kept. Never touches updated_at, so
# a cancel request does not make a dead job look alive to the sweeper.
_REQUEST_CANCEL = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
local status = redis.call('HGET', KEYS[1], 'status')
if status == 'done' or status == 'failed' or status == 'cancelled' then return 0 end
redis.call('HSETNX', KEYS[1], 'cancel_requested', ARGV[1])
return 1
"""


async def request_cancel(r: Redis, job_id: str) -> bool:
    """Flag a queued or running job for cancelling; False if it does not exist (or expired) or has already ended."""
    return bool(await r.eval(_REQUEST_CANCEL, 1, job_key(job_id), now_iso()))  # ty: ignore[invalid-await]


async def cancel_requested(r: Redis, job_id: str) -> bool:
    """True once request_cancel flagged the job (cheap: one HEXISTS, fine to call between every step)."""
    return bool(await r.hexists(job_key(job_id), "cancel_requested"))  # ty: ignore[invalid-await]


# ---- stale jobs (a worker that died mid-job leaves it "running" forever; earthgrep_agents.sweeper fails it) ---------

# Claim a stale job: only if it is still running and nothing was written since the sweeper looked (updated_at is
# rewritten by every append_event and set_status), so a job that just moved on is never touched.
_FAIL_IF_UNCHANGED = """
if redis.call('HGET', KEYS[1], 'status') ~= 'running' then return 0 end
if redis.call('HGET', KEYS[1], 'updated_at') ~= ARGV[1] then return 0 end
redis.call('HSET', KEYS[1], 'status', 'failed', 'updated_at', ARGV[2])
return 1
"""


async def stale_running_jobs(r: Redis, older_than_s: float, now: datetime | None = None) -> list[tuple[str, str]]:
    """(job_id, updated_at) of every job that is `running` with no event or status change for older_than_s."""
    now = now or datetime.now(UTC)
    out = []
    async for key in r.scan_iter(match="job:*", count=500):
        k = _s(key) or ""
        if k.count(":") != 1:  # job:{id}:events
            continue
        status, updated = (_s(v) for v in await r.hmget(k, ["status", "updated_at"]))  # ty: ignore[invalid-await]
        if status != "running" or not updated:
            continue
        age = (now - datetime.fromisoformat(updated.replace("Z", "+00:00"))).total_seconds()
        if age > older_than_s:
            out.append((k.split(":", 1)[1], updated))
    return out


async def fail_if_unchanged(r: Redis, job_id: str, updated_at: str) -> bool:
    """Set status failed if the job is still running and unchanged since `updated_at`; True if this call did it."""
    return bool(await r.eval(_FAIL_IF_UNCHANGED, 1, job_key(job_id), updated_at, now_iso()))  # ty: ignore[invalid-await]


# ---- worker heartbeats (a job claimed by a worker whose heartbeat expired is orphaned: failed at once) -------------

WORKER_ALIVE_TTL_S = 45  # a worker refreshes its key every 15 s; three missed beats = dead (or restarted)


def worker_key(worker_id: str) -> str:
    return f"worker:{worker_id}:alive"


async def worker_heartbeat(r: Redis, worker_id: str, ttl_s: int = WORKER_ALIVE_TTL_S) -> None:
    await r.set(worker_key(worker_id), now_iso(), ex=ttl_s)


async def worker_gone(r: Redis, worker_id: str) -> None:
    """A worker that shuts down cleanly drops its key, so its unfinished jobs count as orphaned at once."""
    await r.delete(worker_key(worker_id))


async def claim_job(r: Redis, job_id: str, worker_id: str) -> None:
    """Record which worker runs the job (never touches updated_at)."""
    await r.hset(job_key(job_id), "worker", worker_id)  # ty: ignore[invalid-await]


async def job_orphaned(r: Redis, job_id: str) -> bool:
    """True if the job is queued/running but the worker that claimed it is gone (heartbeat expired). A job without a
    worker field (still queued, or claimed by older code) is never orphaned: the stale sweep handles those."""
    status, worker = (_s(v) for v in await r.hmget(job_key(job_id), ["status", "worker"]))  # ty: ignore[invalid-await]
    if status not in ("queued", "running") or not worker:
        return False
    return not await r.exists(worker_key(worker))


async def orphaned_running_jobs(r: Redis) -> list[tuple[str, str]]:
    """(job_id, updated_at) of every running job whose worker is gone."""
    out = []
    async for key in r.scan_iter(match="job:*", count=500):
        k = _s(key) or ""
        if k.count(":") != 1:
            continue
        job_id = k.split(":", 1)[1]
        if await job_orphaned(r, job_id):
            updated = _s(await r.hget(k, "updated_at")) or ""  # ty: ignore[invalid-await]
            out.append((job_id, updated))
    return out
