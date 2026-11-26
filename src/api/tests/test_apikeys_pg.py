"""PgApiKeys against a real Postgres (MemoryApiKeys fakes it for the API tests). Needs an empty scratch database:
EARTHGREP_TEST_PG_DSN=postgresql://postgres@127.0.0.1:5439/egtest uv run pytest -m postgres"""

import os

import pytest

from earthgrep import db
from earthgrep_api import accounts as acc
from earthgrep_api import apikeys as ak

DSN = os.environ.get("EARTHGREP_TEST_PG_DSN")
pytestmark = [pytest.mark.postgres, pytest.mark.skipif(not DSN, reason="EARTHGREP_TEST_PG_DSN not set")]


@pytest.fixture
async def stores():
    import asyncpg

    assert DSN
    conn = await asyncpg.connect(DSN)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await conn.close()
    assert "0013_api_keys.sql" in await db.migrate(DSN)
    users = acc.PgAccounts(DSN)
    await users.open()
    yield users, ak.PgApiKeys(users.pool)
    await users.close()


async def ledger(users, user_id, job_id, usd, n):
    await users.pool.execute(
        "INSERT INTO llm_calls (anthropic_id, job_id, user_id, purpose, model, price_version, usd) "
        "VALUES ($1, $2, $3, 'agent', 'm', 'p', $4)",
        f"msg_{job_id}_{n}",
        job_id,
        user_id,
        usd,
    )


async def test_key_store(stores):
    users, keys = stores
    u = await users.create_user(email="a@x.io", name="A", password_hash="h", role="member")
    assert await keys.get(u.id) is None
    assert await keys.spent_usd(u.id) == 0.0
    k = await keys.put(u.id, "h1", "eg_aaaaaaa", 2.0)
    assert (k.prefix, k.limit_usd, k.active, k.last_used_at) == ("eg_aaaaaaa", 2.0, True, None)
    assert (await keys.by_hash("h1")).user_id == u.id
    await keys.touch(u.id)
    assert (await keys.get(u.id)).last_used_at is not None

    await keys.add_job(u.id, "j1", "default")
    await keys.add_job(u.id, "j1", "default")  # twice is fine
    assert await keys.job_agent(u.id, "j1") == "default"
    assert await keys.job_agent("someone else", "j1") is None
    await ledger(users, u.id, "j1", 0.25, 1)
    await ledger(users, u.id, "j1", 0.5, 2)
    await ledger(users, u.id, "app-job", 9.0, 1)  # an app message: not the key's spend
    assert await keys.spent_usd(u.id) == pytest.approx(0.75)

    await users.pool.execute("UPDATE api_keys SET limit_usd = 5 WHERE user_id = $1", u.id)  # an admin raised it
    k2 = await keys.put(u.id, "h2", "eg_bbbbbbb", 2.0)  # regenerate: new hash, same limit and spend
    assert (k2.prefix, k2.limit_usd, k2.last_used_at) == ("eg_bbbbbbb", 5.0, None)
    assert await keys.by_hash("h1") is None
    assert await keys.spent_usd(u.id) == pytest.approx(0.75)
    assert await keys.revoke(u.id)
    assert not await keys.revoke(u.id)
    assert await keys.by_hash("h2") is None
    assert (await keys.get(u.id)).active is False
