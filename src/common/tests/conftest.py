"""Shared fixtures for earthgrep (common) tests.

- `pg_server`: DSN of a postgres:16 ($EARTHGREP_TEST_PG_DSN, else a docker container for the session); skips without.
- `pg_dsn`: a fresh, empty database on it (migrations not applied).
- `store`: every ChatStore implementation in STORE_FACTORIES; the chat store suite (test_chats.py) runs once per
  entry. The Postgres store (P11) registers itself here: STORE_FACTORIES["postgres"] = async factory(request).
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import pytest

from earthgrep.chats import ChatStore, InMemoryChatStore
from earthgrep.testing import fresh_database, postgres_server


async def _memory(request: pytest.FixtureRequest) -> ChatStore:
    return InMemoryChatStore()


async def _postgres(request: pytest.FixtureRequest) -> ChatStore:
    """PostgresChatStore (P11) on a fresh, migrated database; skips without postgres (see pg_server)."""
    from earthgrep.chats_pg import PostgresChatStore
    from earthgrep.db import migrate

    dsn = await fresh_database(request.getfixturevalue("pg_server"))  # set up by store_kind, outside the loop
    await migrate(dsn)
    return await PostgresChatStore.connect(dsn)


STORE_FACTORIES: dict[str, Callable[[pytest.FixtureRequest], Awaitable[Any]]] = {
    "memory": _memory,
    "postgres": _postgres,
}


@pytest.fixture(scope="session")
def pg_server() -> Iterator[str]:
    with postgres_server() as dsn:
        if dsn is None:
            pytest.skip("no postgres: set EARTHGREP_TEST_PG_DSN or start docker")
        yield dsn


@pytest.fixture
async def pg_dsn(pg_server: str) -> str:
    return await fresh_database(pg_server)


@pytest.fixture(params=sorted(STORE_FACTORIES))
def store_kind(request: pytest.FixtureRequest) -> str:
    """Which store; a sync fixture so the session postgres starts outside the event loop (or the test skips)."""
    if request.param == "postgres":
        request.getfixturevalue("pg_server")
    return request.param


@pytest.fixture
async def store(request: pytest.FixtureRequest, store_kind: str) -> AsyncIterator[Any]:
    s = await STORE_FACTORIES[store_kind](request)
    yield s
    close = getattr(s, "close", None)
    if close is not None:
        await close()
