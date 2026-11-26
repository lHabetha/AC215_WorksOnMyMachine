"""The Meter (P14): the only Anthropic client of the agents, and the cost ledger behind it.

Every call carries a CallContext (user, job, chat, message, search, step, purpose), so 20 parallel Haiku checks of
user A are never booked to user B. Per call:
1. reserve: an estimate goes onto the message's counter in Redis, atomically (Lua). An `agent` call that would take
   the message past AGENT_MESSAGE_BUDGET_USD raises BudgetExceeded (G7); checks are never refused (a running check
   always finishes).
2. the API call, through `messages` (AnthropicLLM in production: key failover, inflight gate; a scripted client in
   tests and `make up`). Anything shaped like `AsyncAnthropic().beta.messages` works: `create(**params)` and
   `stream(**params)` (async context manager over SDK stream events with `get_final_message()`).
3. settle: the estimate is swapped for the real cost (pricing.py, PRICE_VERSION) and one llm_calls row is written,
   keyed on the response id (a retried insert never books twice). If Postgres is down the row goes to a spool file
   (JSON lines) that `Ledger.drain()` re-inserts from the worker's cron.

Without Redis (unit tests) the counters live in memory. The ledger is never deleted (migration 0006).
"""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from redis.asyncio import Redis

from earthgrep.agent_schemas import LlmCall, LlmPurpose
from earthgrep.runlog import get_logger
from earthgrep_agents.pricing import PRICE_VERSION, cost_usd, rates, usage_tokens
from earthgrep_agents.v2.api import BudgetExceeded, CallContext, Reservation

log = get_logger("agents")
MICRO = 1_000_000  # Redis counters hold micro-dollars (integers: INCRBY is exact and atomic)
COUNTER_TTL_S = 48 * 3600
CHARS_PER_TOKEN = 3.5  # [calc] rough, for the estimate only


def _key(message_id: UUID | None, user_id: str) -> str:
    return f"meter:msg:{message_id}" if message_id else f"meter:user:{user_id}:nomsg"


# KEYS[1] counter hash; ARGV: estimate, limit (-1 = none), ttl. Returns 1 when reserved, 0 when over the limit.
_RESERVE = """
local spent = tonumber(redis.call('HGET', KEYS[1], 'spent') or '0')
local held = tonumber(redis.call('HGET', KEYS[1], 'held') or '0')
local est = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
if limit >= 0 and spent + held + est > limit then return 0 end
redis.call('HINCRBY', KEYS[1], 'held', est)
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""
# KEYS[1] counter hash; ARGV: estimate to release, actual cost, ttl.
_SETTLE = """
redis.call('HINCRBY', KEYS[1], 'held', -tonumber(ARGV[1]))
redis.call('HINCRBY', KEYS[1], 'spent', tonumber(ARGV[2]))
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""


class Messages(Protocol):
    async def create(self, **params: Any) -> Any: ...
    def stream(self, **params: Any) -> Any: ...


# ---- ledger --------------------------------------------------------------------------------------------------------

_COLS = (
    "anthropic_id", "job_id", "user_id", "chat_id", "message_id", "search_id", "step_id", "purpose", "model",
    "input_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens", "cache_read_tokens", "output_tokens",
    "web_search_requests", "web_fetch_requests", "price_version", "usd", "ms", "fallback", "created_at",
)  # fmt: skip
INSERT_SQL = (
    f"INSERT INTO llm_calls ({', '.join(_COLS)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(_COLS)))}) "
    "ON CONFLICT (anthropic_id) DO NOTHING"
)


class Ledger:
    """Writes llm_calls rows. dsn None: rows only stay in `rows` (tests, a stack without Postgres). A failed insert
    appends the row to `spool_dir/<pid>.jsonl`; `drain()` inserts spooled rows and removes the files it finished."""

    def __init__(self, dsn: str | None, spool_dir: Path | str = Path("data/ledger-spool"), keep: int = 1000) -> None:
        self.dsn = dsn
        self.spool_dir = Path(spool_dir)
        self.rows: list[LlmCall] = []  # the last `keep` rows written by this process (tests, debugging)
        self.keep = keep
        self._pool: Any = None
        self._lock = asyncio.Lock()

    async def _get_pool(self) -> Any:
        async with self._lock:
            if self._pool is None:
                import asyncpg

                self._pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=4, timeout=5)
            return self._pool

    async def _insert(self, rows: list[LlmCall]) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await conn.executemany(INSERT_SQL, [tuple(getattr(r, c) for c in _COLS) for r in rows])

    async def write(self, row: LlmCall) -> None:
        self.rows = [*self.rows[-(self.keep - 1) :], row]
        if not self.dsn:
            return
        try:
            await self._insert([row])
        except Exception as e:
            log.error("ledger insert failed, row spooled", extra={"anthropic_id": row.anthropic_id, "error": repr(e)})
            self._spool(row)

    def _spool(self, row: LlmCall) -> None:
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        with (self.spool_dir / f"spool-{id(self)}.jsonl").open("a") as f:
            f.write(row.model_dump_json() + "\n")

    async def drain(self) -> int:
        """Insert every spooled row (duplicates are ignored by the unique anthropic_id); returns rows inserted.
        A file is removed only after all its rows are in."""
        if not self.dsn or not self.spool_dir.exists():
            return 0
        n = 0
        for f in sorted(self.spool_dir.glob("spool-*.jsonl")):
            done = f.with_suffix(".draining")
            f.rename(done)  # new spooled rows go to a fresh file meanwhile
            rows = [LlmCall.model_validate_json(line) for line in done.read_text().splitlines() if line.strip()]
            try:
                await self._insert(rows)
            except Exception as e:
                done.rename(f)
                log.error("ledger spool drain failed", extra={"file": f.name, "error": repr(e)})
                return n
            done.unlink()
            n += len(rows)
        if n:
            log.info("ledger spool drained", extra={"rows": n})
        return n

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()


# ---- meter ---------------------------------------------------------------------------------------------------------


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _no_image_data(obj: Any) -> Any:
    """`obj` with the base64 payload of every image source emptied (look puts images into the conversation)."""
    if isinstance(obj, dict):
        if obj.get("type") == "base64" and "data" in obj:
            return {**obj, "data": ""}
        return {k: _no_image_data(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_no_image_data(v) for v in obj]
    return obj


def estimate_usd(params: dict[str, Any]) -> float:
    """A rough upper estimate of one call: the prompt's characters at the input rate (a cache read is cheaper, so
    this overestimates) plus a quarter of max_tokens at the output rate. An image counts 1500 tokens, never its base64
    characters: four look images as text came to ~$1 and stopped the turn at the message budget."""
    r = rates(str(params.get("model", "")))
    messages = json.dumps(_no_image_data(params.get("messages", [])), default=str)
    chars = len(messages) + len(json.dumps(params.get("system", "")))
    chars += sum(len(json.dumps(t, default=str)) for t in params.get("tools", []))
    images = messages.count('"type": "image"')
    tokens_in = chars / CHARS_PER_TOKEN + 1500 * images  # images are billed by pixels, not by base64 characters
    return (tokens_in * r["input"] + 0.25 * int(params.get("max_tokens", 4096)) * r["output"]) / 1e6


class AnthropicMeter:
    """Implements earthgrep_agents.v2.api.Meter. One instance per worker process; shared by all its jobs."""

    def __init__(
        self,
        messages: Messages,
        ledger: Ledger,
        redis: Redis | None = None,
        message_budget_usd: float | None = None,
    ) -> None:
        self.messages = messages
        self.ledger = ledger
        self.redis = redis
        self.budget = message_budget_usd
        self._mem: dict[str, dict[str, int]] = {}  # without Redis
        self._caps: dict[UUID, float] = {}  # message id -> hard cap in $ (API messages; this process runs them)
        self._lock = asyncio.Lock()

    # -- counters --

    def _limit(self, call: CallContext) -> int:
        cap = self._caps.get(call.message_id) if call.message_id is not None else None
        if cap is not None:  # an API key's money left: a hard stop for every call of the message, checks too
            return int(min(cap, self.budget if self.budget is not None else cap) * MICRO)
        enforce = self.budget is not None and call.message_id is not None and call.purpose is LlmPurpose.agent
        return int(self.budget * MICRO) if enforce and self.budget is not None else -1

    def cap_message(self, message_id: UUID, usd: float | None) -> None:
        """Hard-stop every model call of this message at `usd` (an API message: the key's money left, see
        earthgrep_api.agent_api); None lifts it when the message ends. Checks are refused too: a check past the cap
        leaves its places unchecked instead of passing the key's limit."""
        if usd is None:
            self._caps.pop(message_id, None)
        else:
            self._caps[message_id] = max(0.0, usd)

    async def reserve(self, call: CallContext, estimate_usd: float) -> Reservation:
        est = max(0, int(estimate_usd * MICRO))
        key, limit = _key(call.message_id, call.user_id), self._limit(call)
        if self.redis is not None:
            ok = await self.redis.eval(_RESERVE, 1, key, str(est), str(limit), str(COUNTER_TTL_S))  # ty: ignore[invalid-await]
        else:
            async with self._lock:
                c = self._mem.setdefault(key, {"spent": 0, "held": 0})
                ok = int(limit < 0 or c["spent"] + c["held"] + est <= limit)
                if ok:
                    c["held"] += est
        if not int(ok):
            raise BudgetExceeded(f"message budget ${limit / MICRO:.2f} reached")
        return Reservation(id=key, usd=est / MICRO)

    async def _settle_counter(self, res: Reservation, usd: float) -> None:
        est, actual = int(res.usd * MICRO), round(usd * MICRO)
        if self.redis is not None:
            await self.redis.eval(_SETTLE, 1, res.id, str(est), str(actual), str(COUNTER_TTL_S))  # ty: ignore[invalid-await]
            return
        async with self._lock:
            c = self._mem.setdefault(res.id, {"spent": 0, "held": 0})
            c["held"] -= est
            c["spent"] += actual

    async def release(self, res: Reservation) -> None:
        """A call that failed before any response: nothing is booked."""
        await self._settle_counter(res, 0.0)

    async def settle(self, res: Reservation, call: CallContext, response: Any, ms: int) -> LlmCall:
        return await self._settle(res, call, response, ms, None)

    async def _settle(
        self, res: Reservation, call: CallContext, response: Any, ms: int, requested: str | None
    ) -> LlmCall:
        model = str(_get(response, "model") or requested or "unknown")
        t = usage_tokens(_get(response, "usage") or {})
        usd = round(cost_usd(model, t), 6)
        fallback = requested is not None and not model.startswith(requested)  # a fallback model answered
        row = LlmCall(
            anthropic_id=str(_get(response, "id") or f"noid_{uuid.uuid4().hex}"), job_id=call.job_id,
            user_id=call.user_id, chat_id=call.chat_id, message_id=call.message_id, search_id=call.search_id,
            step_id=call.step_id, purpose=call.purpose, model=model, input_tokens=t["input"],
            cache_write_5m_tokens=t["cache_write"] - min(t["cache_write_1h"], t["cache_write"]),
            cache_write_1h_tokens=min(t["cache_write_1h"], t["cache_write"]), cache_read_tokens=t["cache_read"],
            output_tokens=t["output"], web_search_requests=t["web_search"], web_fetch_requests=t["web_fetch"],
            price_version=PRICE_VERSION, usd=usd, ms=ms, fallback=fallback,
            created_at=datetime.now(UTC),
        )  # fmt: skip
        await self._settle_counter(res, usd)
        await self.ledger.write(row)
        log.info(
            "llm call",
            extra={"job_id": call.job_id, "purpose": call.purpose.value, "model": model, "usd": usd, "ms": ms,
                   "anthropic_id": row.anthropic_id},
        )  # fmt: skip
        return row

    # -- calls --

    async def create(self, call: CallContext, **params: Any) -> Any:
        res = await self.reserve(call, estimate_usd(params))
        t0 = time.monotonic()
        try:
            resp = await self.messages.create(**params)
        except BaseException:
            await self.release(res)
            raise
        await self._settle(res, call, resp, int((time.monotonic() - t0) * 1000), params.get("model"))
        return resp

    @asynccontextmanager
    async def stream(self, call: CallContext, **params: Any) -> AsyncGenerator[Any]:
        """The SDK stream; settled from `get_final_message()` when the block ends (also when it ends early)."""
        res = await self.reserve(call, estimate_usd(params))
        t0 = time.monotonic()
        settled = False
        try:
            async with self.messages.stream(**params) as s:
                yield s
                final = await s.get_final_message()
                settled = True
                await self._settle(res, call, final, int((time.monotonic() - t0) * 1000), params.get("model"))
        finally:
            if not settled:
                await self.release(res)

    async def message_usd(self, message_id: UUID) -> float:
        key = _key(message_id, "")
        if self.redis is not None:
            v = await self.redis.hget(key, "spent")  # ty: ignore[invalid-await]
            return int(v or 0) / MICRO
        c = self._mem.get(key)
        return c["spent"] / MICRO if c else 0.0


class MeteredLLM:
    """backends.LLM for the MS2 harness: every call goes through the meter and books a ledger row to the job's user
    (purpose `check` for the vision model, else `agent`). MS2 jobs have no message id, so the v2 $ stop never applies;
    the harness keeps its own budgets."""

    def __init__(self, meter: AnthropicMeter, job_id: str, user_id: str, vision_models: tuple[str, ...]) -> None:
        self.meter, self.job_id, self.user_id, self.vision_models = meter, job_id, user_id or "unknown", vision_models

    async def create(self, **params: Any) -> Any:
        model = str(params.get("model", ""))
        purpose = LlmPurpose.check if model in self.vision_models else LlmPurpose.agent
        return await self.meter.create(CallContext(user_id=self.user_id, purpose=purpose, job_id=self.job_id), **params)
