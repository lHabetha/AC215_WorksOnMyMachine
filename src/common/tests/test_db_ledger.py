"""Ledger cost fill and swept-job messages (earthgrep.db, P13) on a real postgres:16."""

import uuid

import asyncpg
import pytest

from earthgrep import agent_schemas as a
from earthgrep.chats import utcnow
from earthgrep.chats_pg import PostgresChatStore
from earthgrep.db import fail_job_message, fill_message_costs, migrate


async def ledger(conn: asyncpg.Connection, message_id: uuid.UUID | None, usd: float) -> None:
    await conn.execute(
        "INSERT INTO llm_calls (anthropic_id, user_id, message_id, purpose, model, price_version, usd) "
        "VALUES ($1, 'u1', $2, 'agent', 'm', 'p1', $3)",
        uuid.uuid4().hex,
        message_id,
        usd,
    )


@pytest.mark.postgres
async def test_fill_costs_and_fail_swept_message(pg_dsn: str) -> None:
    await migrate(pg_dsn)
    store = await PostgresChatStore.connect(pg_dsn)
    conn = await asyncpg.connect(pg_dsn)
    try:
        chat = await store.create_chat("u1")
        now = utcnow()
        done = a.Message(id=a.new_id(), chat_id=chat.id, role="agent", job_id="j1", created_at=now, finished_at=now)
        running = a.Message(
            id=a.new_id(), chat_id=chat.id, role="agent", job_id="j2", status=a.MessageStatus.running, created_at=now
        )
        await store.add_message(done)
        await store.add_message(running)
        await ledger(conn, done.id, 0.25)
        await ledger(conn, done.id, 0.125)
        await ledger(conn, running.id, 1.0)  # still running: not filled yet
        await ledger(conn, None, 9.0)  # not tied to a message
        assert await fill_message_costs(pg_dsn) == 1
        assert await fill_message_costs(pg_dsn) == 0  # unchanged rows are not rewritten
        assert (await store.message_for_job("j1")).cost_usd == pytest.approx(0.375)
        await ledger(conn, done.id, 0.125)  # a late ledger row (spool)
        assert await fill_message_costs(pg_dsn) == 1
        assert (await store.message_for_job("j1")).cost_usd == pytest.approx(0.5)

        assert await fail_job_message(pg_dsn, "j2") is True
        assert await fail_job_message(pg_dsn, "j2") is False  # already finished
        assert await fail_job_message(pg_dsn, "j1") is False  # done stays done
        m = await store.message_for_job("j2")
        assert (m.status, m.kind) == (a.MessageStatus.failed, a.FinalKind.error)
        assert m.finished_at is not None
        assert await fill_message_costs(pg_dsn) == 1  # the failed message now gets its cost
        assert (await store.message_for_job("j2")).cost_usd == pytest.approx(1.0)
    finally:
        await conn.close()
        await store.close()
