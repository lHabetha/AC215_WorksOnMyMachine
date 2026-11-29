"""Migrations 0001-0015 on a real postgres:16 (docker or $EARTHGREP_TEST_PG_DSN; skipped without either)."""

import uuid

import asyncpg
import pytest

from earthgrep.db import MIGRATIONS_DIR, migrate


def test_v2_migrations_present() -> None:
    names = sorted(f.name for f in MIGRATIONS_DIR.glob("*.sql"))
    assert names[3:11] == [
        "0004_chats.sql", "0005_agent_steps.sql", "0006_llm_calls.sql", "0007_scopes.sql",
        "0008_agent_labels.sql", "0009_chat_files.sql", "0010_results_examples.sql", "0011_years.sql",
    ]  # fmt: skip
    for name in names[3:11]:
        sql = (MIGRATIONS_DIR / name).read_text().lower()
        assert "concurrently" not in sql
        assert "create extension" not in sql  # plain postgres:16: no PostGIS, no pgvector


@pytest.mark.postgres
async def test_migrations_apply_on_postgres16(pg_dsn: str) -> None:
    applied = await migrate(pg_dsn)
    assert applied[:3] == ["0001_query_runs.sql", "0002_agent_traces.sql", "0003_users.sql"]
    assert applied[3:] == [
        "0004_chats.sql", "0005_agent_steps.sql", "0006_llm_calls.sql", "0007_scopes.sql",
        "0008_agent_labels.sql", "0009_chat_files.sql", "0010_results_examples.sql", "0011_years.sql",
        "0013_api_keys.sql", "0014_email_verified.sql", "0015_chat_agent.sql", "0016_assessor_reviews.sql",
    ]  # fmt: skip
    assert await migrate(pg_dsn) == []  # idempotent
    conn = await asyncpg.connect(pg_dsn)
    try:
        assert (await conn.fetchval("SHOW server_version")).startswith("16")
        chat, search = uuid.uuid4(), uuid.uuid4()
        await conn.execute("INSERT INTO chats (id, user_id) VALUES ($1, 'u1')", chat)
        await conn.execute(
            "INSERT INTO searches (id, chat_id, handle, title) VALUES ($1, $2, 's1', 'Golf')", search, chat
        )
        with pytest.raises(asyncpg.NotNullViolationError):  # no label without a search
            await conn.execute(
                "INSERT INTO labels (id, place_id, label, score, source, lon, lat) "
                "VALUES ($1, $2, 'sure_yes', 1, 'haiku', 0, 0)",
                uuid.uuid4(),
                uuid.uuid4(),
            )
        place = uuid.uuid4()
        await conn.execute(
            "INSERT INTO places (id, search_id, origin, source, lon, lat) VALUES ($1, $2, 'result', 'search', 0, 0)",
            place,
            search,
        )
        await conn.execute(  # 0010: an example copied from an earlier result
            "INSERT INTO places (id, search_id, origin, source, lon, lat) VALUES ($1, $2, 'example', 'results', 0, 0)",
            uuid.uuid4(),
            search,
        )
        agent_label = (
            "INSERT INTO labels (id, search_id, place_id, label, score, source, lon, lat) "
            "VALUES ($1, $2, $3, 'sure_yes', 1, $4, 0, 0)"
        )
        await conn.execute(agent_label, uuid.uuid4(), search, place, "agent")  # 0008: the agent's own label
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(agent_label, uuid.uuid4(), search, place, "robot")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO searches (id, chat_id, handle, title) VALUES ($1, $2, 'x', 't')", uuid.uuid4(), chat
            )
        await conn.execute(
            "INSERT INTO llm_calls (anthropic_id, user_id, purpose, model, price_version, usd) "
            "VALUES ('msg_1', 'u1', 'agent', 'm', 'p1', 0.01)"
        )
        with pytest.raises(asyncpg.UniqueViolationError):  # a retry never books twice
            await conn.execute(
                "INSERT INTO llm_calls (anthropic_id, user_id, purpose, model, price_version, usd) "
                "VALUES ('msg_1', 'u1', 'agent', 'm', 'p1', 0.01)"
            )
        with pytest.raises(asyncpg.RaiseError):  # the ledger is never deleted
            await conn.execute("DELETE FROM llm_calls")
        scope = uuid.uuid4()
        await conn.execute(
            "INSERT INTO scopes (id, search_id, kind, label, polygon, resolution_m, cells, coverage, search_possible) "
            "VALUES ($1, $2, 'polygon', 'Cape Cod', $3::jsonb, 40, 1000, 1, true)",
            scope,
            search,
            '{"type": "Polygon", "coordinates": [[[-70, 41.5], [-69.9, 41.5], [-69.9, 41.6], [-70, 41.5]]]}',
        )
        await conn.execute("DELETE FROM chats WHERE id = $1", chat)  # cascades to searches and scopes
        assert await conn.fetchval("SELECT count(*) FROM scopes") == 0
    finally:
        await conn.close()
