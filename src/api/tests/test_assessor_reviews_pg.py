"""PgReviews against a real Postgres (MemoryReviews stands in for it in the API tests). Needs an empty scratch
database: EARTHGREP_TEST_PG_DSN=postgresql://postgres@127.0.0.1:5439/egtest uv run pytest -m postgres"""

import os

import pytest

from earthgrep import db
from earthgrep_api import accounts as acc
from earthgrep_api.assessor_reviews import MemoryReviews, PgReviews

DSN = os.environ.get("EARTHGREP_TEST_PG_DSN")


async def check(store, user_id: str) -> None:
    assert await store.for_user(user_id) == {}
    r = await store.put(user_id, "Ada", "F_1_2", "follow_up", "visit")
    assert r is not None
    assert (r.status, r.note) == ("follow_up", "visit")
    r2 = await store.put(user_id, "Ada", "F_1_2", "confirmed", "")
    assert r2 is not None
    assert r2.status == "confirmed"
    assert r2.at >= r.at
    await store.put(user_id, "Ada", "F_3_4", "dismissed", "old shed")
    assert set(await store.for_user(user_id)) == {"F_1_2", "F_3_4"}
    assert await store.put(user_id, "Ada", "F_1_2", None, "") is None
    assert await store.get(user_id, "F_1_2") is None
    assert set(await store.for_user(user_id)) == {"F_3_4"}
    assert await store.for_user("someone-else") == {}


async def test_memory_reviews():
    await check(MemoryReviews(), "u1")


@pytest.mark.postgres
@pytest.mark.skipif(not DSN, reason="EARTHGREP_TEST_PG_DSN not set")
async def test_pg_reviews():
    import asyncpg

    assert DSN
    conn = await asyncpg.connect(DSN)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await conn.close()
    assert "0016_assessor_reviews.sql" in await db.migrate(DSN)
    users = acc.PgAccounts(DSN)
    await users.open()
    try:
        u = await users.create_user(email="ada@example.com", name="Ada", password_hash="x", role="admin")
        assert u is not None
        store = PgReviews(users.pool)
        await check(store, u.id)
        r = await store.get(u.id, "F_3_4")
        assert r is not None
        assert r.by == "Ada"
    finally:
        await users.close()


@pytest.mark.postgres
@pytest.mark.skipif(not DSN, reason="EARTHGREP_TEST_PG_DSN not set")
async def test_search_ledger_row():
    """GET /assessor/search books its Claude call in llm_calls (purpose 'other'), once per response id."""
    from types import SimpleNamespace

    import asyncpg

    from earthgrep_api.assessor_llm import ledger_writer

    assert DSN
    conn = await asyncpg.connect(DSN)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await conn.close()
    await db.migrate(DSN)
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2)
    try:
        book = ledger_writer(pool, "claude-haiku-5-5")
        resp = SimpleNamespace(id="msg_1", model="claude-haiku-5-5", usage={"input_tokens": 1000, "output_tokens": 50})
        await book(resp, "u1", 321)
        await book(resp, "u1", 321)  # a retried insert never books twice
        rows = await pool.fetch("SELECT purpose, model, input_tokens, output_tokens, usd, ms FROM llm_calls")
        assert len(rows) == 1
        r = rows[0]
        assert (r["purpose"], r["input_tokens"], r["output_tokens"], r["ms"]) == ("other", 1000, 50, 321)
        assert float(r["usd"]) == pytest.approx((1000 * 0.10 + 50 * 0.50) / 1e6)
    finally:
        await pool.close()
