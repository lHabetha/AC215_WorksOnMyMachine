import asyncio
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fakeredis import aioredis

from earthgrep.agent_schemas import LlmPurpose
from earthgrep.testing import fresh_database, postgres_server
from earthgrep_agents.pricing import PRICE_VERSION, cost_usd, usage_tokens
from earthgrep_agents.v2.api import BudgetExceeded, CallContext
from earthgrep_agents.v2.meter import AnthropicMeter, Ledger, MeteredLLM, estimate_usd

USAGE = {
    "input_tokens": 1000,
    "cache_creation_input_tokens": 3000,
    "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 2000},
    "cache_read_input_tokens": 10_000,
    "output_tokens": 500,
    "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 1},
}


def test_pricing_splits_1h_cache_writes() -> None:
    t = usage_tokens(USAGE)
    assert t["cache_write"] == 3000
    assert t["cache_write_1h"] == 2000
    assert t["web_fetch"] == 1
    # sonnet: 1000*2 + 1000*2.5 + 2000*4 + 10000*0.1 + 500*10 = 18,500 per 1e6, plus 2 searches
    assert cost_usd("claude-sonnet-5-5", t) == pytest.approx(0.0185 + 0.02)
    old = usage_tokens({"input_tokens": 10, "cache_creation_input_tokens": 100})  # no split: all 5-minute
    assert cost_usd("claude-haiku-5-5", old) == pytest.approx((10 * 0.10 + 100 * 0.125) / 1e6)


class ScriptedMessages:
    """create/stream like AsyncAnthropic().beta.messages, answering dicts."""

    def __init__(self, model: str | None = None, fail: bool = False) -> None:
        self.model, self.fail, self.n = model, fail, 0

    def _resp(self, params: dict[str, Any]) -> dict[str, Any]:
        self.n += 1
        return {"id": f"msg_{uuid.uuid4().hex}", "model": self.model or params["model"], "usage": USAGE}

    async def create(self, **params: Any) -> dict[str, Any]:
        await asyncio.sleep(0)
        if self.fail:
            raise RuntimeError("boom")
        return self._resp(params)

    @asynccontextmanager
    async def stream(self, **params: Any) -> Any:
        resp = self._resp(params)

        class S:
            async def get_final_message(self) -> dict[str, Any]:
                return resp

        yield S()


def call(msg: uuid.UUID | None, purpose: LlmPurpose = LlmPurpose.agent, user: str = "u1") -> CallContext:
    return CallContext(user_id=user, purpose=purpose, job_id="j1", message_id=msg, chat_id=uuid.uuid4())


PARAMS = {"model": "claude-sonnet-5-5", "max_tokens": 1000, "messages": [{"role": "user", "content": "hi"}]}
ONE = cost_usd("claude-sonnet-5-5", usage_tokens(USAGE))


@pytest.mark.parametrize("use_redis", [False, True])
async def test_create_books_rows_and_counts_per_message(use_redis: bool) -> None:
    redis = aioredis.FakeRedis() if use_redis else None
    ledger = Ledger(None)
    m = AnthropicMeter(ScriptedMessages(), ledger, redis, message_budget_usd=2.0)
    a, b = uuid.uuid4(), uuid.uuid4()
    await asyncio.gather(*(m.create(call(a), **PARAMS) for _ in range(5)), m.create(call(b, user="u2"), **PARAMS))
    assert len(ledger.rows) == 6
    assert len({r.anthropic_id for r in ledger.rows}) == 6
    assert {r.user_id for r in ledger.rows if r.message_id == b} == {"u2"}
    row = ledger.rows[0]
    assert row.cache_write_1h_tokens == 2000
    assert row.cache_write_5m_tokens == 1000
    assert row.web_search_requests == 2
    assert row.price_version == PRICE_VERSION
    assert not row.fallback
    assert await m.message_usd(a) == pytest.approx(5 * ONE, abs=1e-5)
    assert await m.message_usd(b) == pytest.approx(ONE, abs=1e-5)


@pytest.mark.parametrize("use_redis", [False, True])
async def test_budget_refuses_agent_calls_but_never_checks(use_redis: bool) -> None:
    redis = aioredis.FakeRedis() if use_redis else None
    m = AnthropicMeter(ScriptedMessages(), Ledger(None), redis, message_budget_usd=ONE * 1.01)  # 2nd estimate won't fit
    msg = uuid.uuid4()
    await m.create(call(msg), **PARAMS)
    with pytest.raises(BudgetExceeded):
        await m.create(call(msg), **PARAMS)
    await m.create(call(msg, LlmPurpose.check), **PARAMS)  # a running check always finishes
    assert await m.message_usd(msg) == pytest.approx(2 * ONE, abs=1e-5)


@pytest.mark.parametrize("use_redis", [False, True])
async def test_api_cap_stops_checks_too_and_lifts(use_redis: bool) -> None:
    redis = aioredis.FakeRedis() if use_redis else None
    m = AnthropicMeter(ScriptedMessages(), Ledger(None), redis, message_budget_usd=2.0)
    msg, other = uuid.uuid4(), uuid.uuid4()
    m.cap_message(msg, ONE * 1.01)  # an API key with about one call's money left
    await m.create(call(msg), **PARAMS)
    with pytest.raises(BudgetExceeded):
        await m.create(call(msg, LlmPurpose.check), **PARAMS)  # unlike the message budget: checks stop too
    with pytest.raises(BudgetExceeded):
        await m.create(call(msg), **PARAMS)
    await m.create(call(other, LlmPurpose.check), **PARAMS)  # other messages keep their own rules
    assert await m.message_usd(msg) == pytest.approx(ONE, abs=1e-5)
    m.cap_message(msg, None)
    await m.create(call(msg, LlmPurpose.check), **PARAMS)


async def test_failed_call_releases_reservation() -> None:
    m = AnthropicMeter(ScriptedMessages(fail=True), Ledger(None), None, message_budget_usd=1.0)
    msg = uuid.uuid4()
    with pytest.raises(RuntimeError):
        await m.create(call(msg), **PARAMS)
    assert await m.message_usd(msg) == 0
    assert m._mem[f"meter:msg:{msg}"] == {"spent": 0, "held": 0}


async def test_stream_settles_from_final_message_and_flags_fallback() -> None:
    ledger = Ledger(None)
    m = AnthropicMeter(ScriptedMessages(model="claude-opus-5-5"), ledger, aioredis.FakeRedis())
    msg = uuid.uuid4()
    async with m.stream(call(msg), **PARAMS) as s:
        assert s is not None
    assert ledger.rows[-1].fallback
    assert ledger.rows[-1].model == "claude-opus-5-5"
    assert await m.message_usd(msg) == pytest.approx(cost_usd("claude-opus-5-5", usage_tokens(USAGE)), abs=1e-5)


async def test_metered_llm_books_ms2_calls() -> None:
    ledger = Ledger(None)
    llm = MeteredLLM(AnthropicMeter(ScriptedMessages(), ledger), "job9", "", ("claude-haiku-5-5",))
    await llm.create(**PARAMS)
    await llm.create(**(PARAMS | {"model": "claude-haiku-5-5"}))
    assert [(r.purpose, r.job_id, r.user_id) for r in ledger.rows] == [
        (LlmPurpose.agent, "job9", "unknown"),
        (LlmPurpose.check, "job9", "unknown"),
    ]


def test_estimate_counts_images_and_output() -> None:
    img = {"role": "user", "content": [{"type": "image", "source": {"data": "x"}}]}
    small = estimate_usd(PARAMS)
    assert estimate_usd(PARAMS | {"messages": [img]}) > small > 0
    assert estimate_usd(PARAMS | {"max_tokens": 16000}) > small


def test_estimate_ignores_base64_image_data() -> None:
    """Four look images (~130 kB base64 each) inside a tool result cost ~4 x 1500 tokens, not their characters."""

    def look_result(data: str) -> dict:
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [img] * 4}]}

    big, tiny = (
        estimate_usd(PARAMS | {"messages": [look_result("A" * 130_000)]}),
        estimate_usd(PARAMS | {"messages": [look_result("A")]}),
    )
    assert big == pytest.approx(tiny)
    assert big < 0.2  # sonnet: 6000 image tokens + 250 output tokens


@pytest.fixture(scope="module")
def pg() -> Any:
    with postgres_server() as dsn:
        if dsn is None:
            pytest.skip("no postgres: set EARTHGREP_TEST_PG_DSN or start docker")
        yield dsn


async def test_ledger_spools_when_postgres_is_down_and_drains(pg: str, tmp_path: Path) -> None:
    import asyncpg

    from earthgrep.db import migrate

    dsn = await fresh_database(pg)
    down = Ledger("postgresql://nobody@127.0.0.1:1/none", tmp_path)
    m = AnthropicMeter(ScriptedMessages(), down, None)
    msg = uuid.uuid4()
    await m.create(call(msg), **PARAMS)
    await m.create(call(msg), **PARAMS)
    assert len(list(tmp_path.glob("spool-*.jsonl"))) == 1

    await migrate(dsn)
    up = Ledger(dsn, tmp_path)
    assert await up.drain() == 2
    assert await up.drain() == 0
    assert not list(tmp_path.iterdir())
    await up.write(down.rows[0])  # a retried row never books twice
    conn = await asyncpg.connect(dsn)
    try:
        n, usd = await conn.fetchrow("SELECT count(*), sum(usd) FROM llm_calls WHERE message_id = $1", msg)
    finally:
        await conn.close()
    await up.close()
    assert n == 2
    assert float(usd) == pytest.approx(2 * ONE, abs=1e-5)
