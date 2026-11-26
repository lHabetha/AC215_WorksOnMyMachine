"""Postgres ChatStore (P11): the earthgrep.chats.ChatStore protocol on migrations 0004-0009 (asyncpg pool).

It passes the same suite as InMemoryChatStore (src/common/tests/test_chats.py) and keeps the same rules: chat reads
take the caller's user id, the only label read is by search, a label must belong to its place's search, handles are
s1, s2, ... per chat. Rule breaks (unknown parent, duplicate round/step/rank, label crossing searches) raise
earthgrep.chats.StoreError, whether Python or a database constraint catches them.

Use: `store = await PostgresChatStore.connect(dsn)` (migrations applied by earthgrep.db), `await store.close()`.
Timestamps come from the records (and earthgrep.chats.utcnow for updated_at), as in the in-memory store.
"""

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import BaseModel

from earthgrep.agent_schemas import (
    AgentName,
    Chat,
    ChatFile,
    ConceptCard,
    Label,
    Message,
    Place,
    Result,
    Round,
    Scope,
    Search,
    Step,
    new_id,
    search_handle,
)
from earthgrep.chats import StoreError, Usage, UsageRow, utcnow

log = logging.getLogger(__name__)

# table -> (record type, jsonb columns, real columns rounded on read: float4 round-trips are not exact)
_TABLES: dict[str, tuple[type[BaseModel], frozenset[str], frozenset[str]]] = {
    "chats": (Chat, frozenset(), frozenset()),
    "messages": (Message, frozenset(), frozenset()),
    "searches": (Search, frozenset({"concept_card"}), frozenset()),
    "scopes": (Scope, frozenset({"polygon", "recipe"}), frozenset({"coverage"})),
    "places": (Place, frozenset({"geometry", "best_cells"}), frozenset()),
    "rounds": (Round, frozenset({"lr", "change"}), frozenset({"ms_search"})),
    "results": (Result, frozenset(), frozenset()),
    "labels": (Label, frozenset(), frozenset({"score"})),
    "agent_steps": (Step, frozenset({"input", "output"}), frozenset()),
    "chat_files": (ChatFile, frozenset(), frozenset()),  # + content bytea, written and read by the file methods only
}
_RECORD_TABLE: dict[type[BaseModel], str] = {t[0]: name for name, t in _TABLES.items()}
_CONSTRAINT_ERRORS = (
    asyncpg.ForeignKeyViolationError,
    asyncpg.UniqueViolationError,
    asyncpg.CheckViolationError,
    asyncpg.NotNullViolationError,
)


def _columns(table: str) -> list[str]:
    return list(_TABLES[table][0].model_fields)


def _row_values(rec: BaseModel, cols: list[str]) -> list[Any]:
    """Column values of a record: plain Python values, JSON-ready dicts/lists for jsonb columns."""
    jsonb = _TABLES[_RECORD_TABLE[type(rec)]][1]
    py, js = rec.model_dump(mode="python"), rec.model_dump(mode="json")
    return [js[c] if c in jsonb else py[c] for c in cols]


def _record(table: str, row: asyncpg.Record) -> Any:
    model, _, real = _TABLES[table]
    # Columns a later migration added are left out, so this code still reads the tables after a rollback.
    data = {k: v for k, v in dict(row).items() if k in model.model_fields}
    for c in real:
        if data.get(c) is not None:
            data[c] = round(float(data[c]), 6)
    return model.model_validate(data)


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class PostgresChatStore:
    """ChatStore on Postgres (migrations 0004-0007). Build with `await PostgresChatStore.connect(dsn)`."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    @classmethod
    async def connect(cls, dsn: str, min_size: int = 1, max_size: int = 5) -> PostgresChatStore:
        pool = await asyncpg.create_pool(dsn, min_size=min_size, max_size=max_size, init=_init_connection, timeout=10)
        return cls(pool)

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def _tx(self) -> AsyncGenerator[asyncpg.Connection]:
        """A transaction whose constraint violations surface as StoreError."""
        async with self.pool.acquire() as conn:
            try:
                async with conn.transaction():
                    yield conn
            except _CONSTRAINT_ERRORS as e:
                raise StoreError(f"{type(e).__name__}: {e}") from e

    # ---- generic helpers ---------------------------------------------------------------------------------------------

    async def _insert(self, conn: asyncpg.Connection, recs: list[Any]) -> None:
        if not recs:
            return
        table = _RECORD_TABLE[type(recs[0])]
        cols = _columns(table)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(cols)))})"
        await conn.executemany(sql, [_row_values(r, cols) for r in recs])

    async def _one(self, table: str, key: UUID, conn: asyncpg.Connection | None = None) -> Any:
        sql = f"SELECT * FROM {table} WHERE id = $1"
        row = await (conn.fetchrow(sql, key) if conn else self.pool.fetchrow(sql, key))
        return None if row is None else _record(table, row)

    async def _many(self, table: str, where_order: str, *args: Any) -> list[Any]:
        rows = await self.pool.fetch(f"SELECT * FROM {table} WHERE {where_order}", *args)
        return [_record(table, r) for r in rows]

    async def _update(self, table: str, key: UUID, fields: dict[str, Any]) -> Any:
        """Validate fields against the record (as the in-memory store does), then write the changed columns."""
        async with self._tx() as conn:
            row = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1 FOR UPDATE", key)
            if row is None:
                raise StoreError(f"unknown {table.rstrip('s')} {key}")
            cur = _record(table, row)
            new = type(cur).model_validate(cur.model_dump() | fields)
            cols = [c for c in fields if c != "id"]
            if cols:
                sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))
                await conn.execute(f"UPDATE {table} SET {sets} WHERE id = $1", key, *_row_values(new, cols))
        return new

    # ---- chats -------------------------------------------------------------------------------------------------------

    async def create_chat(
        self, user_id: str, chat_id: UUID | None = None, title: str = "", agent: AgentName = AgentName.default
    ) -> Chat:
        cid = chat_id or new_id()
        now = utcnow()
        chat = Chat(id=cid, user_id=user_id, title=title, agent=agent, created_at=now, updated_at=now)
        async with self._tx() as conn:
            cols = _columns("chats")
            await conn.execute(
                f"INSERT INTO chats ({', '.join(cols)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(cols)))}) "
                "ON CONFLICT (id) DO NOTHING",
                *_row_values(chat, cols),
            )
            existing: Chat | None = await self._one("chats", cid, conn)
        if existing is None or existing.user_id != user_id:
            raise StoreError(f"chat {cid} belongs to another user")
        return existing

    async def get_chat(self, chat_id: UUID, user_id: str) -> Chat | None:
        row = await self.pool.fetchrow(
            "SELECT * FROM chats WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL", chat_id, user_id
        )
        return None if row is None else _record("chats", row)

    async def list_chats(self, user_id: str, limit: int = 50, before: datetime | None = None) -> list[Chat]:
        return await self._many(
            "chats",
            "user_id = $1 AND deleted_at IS NULL AND ($2::timestamptz IS NULL OR updated_at < $2) "
            "ORDER BY updated_at DESC, created_at DESC LIMIT $3",
            user_id,
            before,
            limit,
        )

    async def rename_chat(self, chat_id: UUID, user_id: str, title: str) -> Chat | None:
        row = await self.pool.fetchrow(
            "UPDATE chats SET title = $3, updated_at = $4 WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL "
            "RETURNING *",
            chat_id,
            user_id,
            title,
            utcnow(),
        )
        return None if row is None else _record("chats", row)

    async def delete_chat(self, chat_id: UUID, user_id: str) -> bool:
        done = await self.pool.execute(
            "UPDATE chats SET deleted_at = $3 WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL",
            chat_id,
            user_id,
            utcnow(),
        )
        return done == "UPDATE 1"

    async def set_active_search(self, chat_id: UUID, search_id: UUID | None) -> None:
        async with self._tx() as conn:
            await self._set_active(conn, chat_id, search_id)

    async def _set_active(self, conn: asyncpg.Connection, chat_id: UUID, search_id: UUID | None) -> None:
        if search_id is not None:
            owner = await conn.fetchval("SELECT chat_id FROM searches WHERE id = $1", search_id)
            if owner is None:
                raise StoreError(f"unknown search {search_id}")
            if owner != chat_id:
                raise StoreError("search belongs to another chat")
        done = await conn.execute(
            "UPDATE chats SET active_search_id = $2, updated_at = $3 WHERE id = $1", chat_id, search_id, utcnow()
        )
        if done != "UPDATE 1":
            raise StoreError(f"unknown chat {chat_id}")

    # ---- messages ----------------------------------------------------------------------------------------------------

    async def add_message(self, message: Message) -> Message:
        async with self._tx() as conn:
            await self._insert(conn, [message])  # FK: unknown chat -> StoreError
            await conn.execute("UPDATE chats SET updated_at = $2 WHERE id = $1", message.chat_id, utcnow())
        return message.model_copy(deep=True)

    async def update_message(self, message_id: UUID, **fields: Any) -> Message:
        return await self._update("messages", message_id, fields)

    async def list_messages(self, chat_id: UUID) -> list[Message]:
        return await self._many("messages", "chat_id = $1 ORDER BY created_at, role = 'agent'", chat_id)

    async def message_for_job(self, job_id: str) -> Message | None:
        hit: list[Message] = await self._many(
            "messages", "job_id = $1 AND role = 'agent' ORDER BY created_at LIMIT 1", job_id
        )
        return hit[0] if hit else None

    async def usage(self, user_id: str, limit: int = 100, before: datetime | None = None) -> Usage:
        """From the ledger, which outlives chats: one row per job, its text while the chat is not deleted."""
        totals = await self.pool.fetchrow(
            "SELECT coalesce(sum(usd), 0) AS total, "
            "coalesce(sum(usd) FILTER (WHERE created_at > now() - interval '7 days'), 0) AS week "
            "FROM llm_calls WHERE user_id = $1",
            user_id,
        )
        rows = await self.pool.fetch(
            "SELECT q.at, q.usd, t.text FROM ("
            "  SELECT min(job_id) AS job_id, min(created_at) AS at, sum(usd) AS usd FROM llm_calls WHERE user_id = $1 "
            "  GROUP BY coalesce(job_id, anthropic_id) HAVING $3::timestamptz IS NULL OR min(created_at) < $3 "
            "  ORDER BY at DESC LIMIT $2"
            ") q LEFT JOIN LATERAL ("
            "  SELECT m.text FROM messages m JOIN chats c ON c.id = m.chat_id "
            "  WHERE m.job_id = q.job_id AND m.role = 'user' AND c.deleted_at IS NULL LIMIT 1"
            ") t ON true ORDER BY q.at DESC",
            user_id,
            limit,
            before,
        )
        page = [UsageRow(at=r["at"], usd=float(r["usd"]), text=r["text"]) for r in rows]
        return Usage(float(totals["total"]), float(totals["week"]), page)

    # ---- searches and scopes -----------------------------------------------------------------------------------------

    async def open_search(self, chat_id: UUID, title: str, concept_card: ConceptCard | None = None) -> Search:
        async with self._tx() as conn:
            # lock the chat row so two searches opened at once get different handles
            if await conn.fetchval("SELECT 1 FROM chats WHERE id = $1 FOR UPDATE", chat_id) is None:
                raise StoreError(f"unknown chat {chat_id}")
            n = 1 + await conn.fetchval("SELECT count(*) FROM searches WHERE chat_id = $1", chat_id)
            now = utcnow()
            s = Search(
                id=new_id(),
                chat_id=chat_id,
                handle=search_handle(n),
                title=title,
                concept_card=concept_card,
                created_at=now,
                updated_at=now,
            )
            await self._insert(conn, [s])
            await self._set_active(conn, chat_id, s.id)
        log.info("search opened", extra={"chat_id": str(chat_id), "search_id": str(s.id), "handle": s.handle})
        return s

    async def get_search(self, search_id: UUID) -> Search | None:
        return await self._one("searches", search_id)

    async def list_searches(self, chat_id: UUID) -> list[Search]:
        return await self._many("searches", "chat_id = $1 ORDER BY substring(handle FROM 2)::int", chat_id)

    async def update_search(self, search_id: UUID, **fields: Any) -> Search:
        return await self._update("searches", search_id, fields | {"updated_at": utcnow()})

    async def add_scope(self, scope: Scope) -> Scope:
        async with self._tx() as conn:
            await self._insert(conn, [scope])
        return scope.model_copy(deep=True)

    async def get_scope(self, scope_id: UUID) -> Scope | None:
        return await self._one("scopes", scope_id)

    # ---- places, rounds, results -------------------------------------------------------------------------------------

    async def add_places(self, places: list[Place]) -> None:
        async with self._tx() as conn:
            await self._insert(conn, places)

    async def update_place(self, place_id: UUID, **fields: Any) -> Place:
        return await self._update("places", place_id, fields)

    async def get_places(self, search_id: UUID, ids: list[UUID] | None = None) -> list[Place]:
        return await self._many(
            "places",
            "search_id = $1 AND ($2::uuid[] IS NULL OR id = ANY($2)) ORDER BY created_at",
            search_id,
            ids,
        )

    async def add_round(self, round: Round, results: list[Result]) -> Round:
        ranks = [r.rank for r in results]
        if len(set(ranks)) != len(ranks) or len({r.place_id for r in results}) != len(results):
            raise StoreError("duplicate rank or place in results")
        if any(r.round_id != round.id for r in results):
            raise StoreError("result of another round or search")
        async with self._tx() as conn:
            if await conn.fetchval("SELECT 1 FROM rounds WHERE search_id = $1 AND n = $2", round.search_id, round.n):
                raise StoreError(f"round {round.n} exists")
            await self._insert(conn, [round])  # FKs: unknown search or scope -> StoreError
            pids = [r.place_id for r in results]
            mine = await conn.fetchval(
                "SELECT count(*) FROM places WHERE id = ANY($1) AND search_id = $2", pids, round.search_id
            )
            if mine != len(pids):
                raise StoreError("result of another round or search")
            await self._insert(conn, results)
        return round.model_copy(deep=True)

    async def update_round(self, round_id: UUID, **fields: Any) -> Round:
        return await self._update("rounds", round_id, fields)

    async def list_rounds(self, search_id: UUID) -> list[Round]:
        return await self._many("rounds", "search_id = $1 ORDER BY n", search_id)

    async def results_for_round(self, round_id: UUID) -> list[Result]:
        return await self._many("results", "round_id = $1 ORDER BY rank", round_id)

    # ---- labels: the only read is by search --------------------------------------------------------------------------

    async def add_labels(self, labels: list[Label]) -> None:
        if not labels:
            return
        async with self._tx() as conn:
            owner = {
                r["id"]: r["search_id"]
                for r in await conn.fetch(
                    "SELECT id, search_id FROM places WHERE id = ANY($1)", list({x.place_id for x in labels})
                )
            }
            for lab in labels:
                if lab.place_id not in owner:
                    raise StoreError(f"unknown place {lab.place_id}")
                if owner[lab.place_id] != lab.search_id:
                    raise StoreError("a label must belong to the search of its place (no label sharing)")
            await self._insert(conn, labels)

    async def labels_for_search(self, search_id: UUID) -> list[Label]:
        return await self._many("labels", "search_id = $1 ORDER BY created_at", search_id)

    # ---- agent steps -------------------------------------------------------------------------------------------------

    async def add_step(self, step: Step) -> None:
        async with self._tx() as conn:
            await self._insert(conn, [step])  # UNIQUE (job_id, seq) -> StoreError

    async def update_step(self, step_id: UUID, **fields: Any) -> Step:
        return await self._update("agent_steps", step_id, fields)

    async def get_step(self, step_id: UUID) -> Step | None:
        return await self._one("agent_steps", step_id)

    async def steps_for_search(self, search_id: UUID) -> list[Step]:
        return await self._many("agent_steps", "search_id = $1 ORDER BY started_at, seq", search_id)

    async def steps_for_message(self, message_id: UUID) -> list[Step]:
        return await self._many("agent_steps", "message_id = $1 ORDER BY seq", message_id)

    # ---- files -------------------------------------------------------------------------------------------------------

    async def add_file(self, file: ChatFile, content: bytes) -> ChatFile:
        if file.size != len(content):
            raise StoreError(f"file {file.id}: size {file.size} != {len(content)} bytes")
        cols = _columns("chat_files")
        sql = (
            f"INSERT INTO chat_files ({', '.join(cols)}, content) "
            f"VALUES ({', '.join(f'${i + 1}' for i in range(len(cols) + 1))})"
        )
        async with self._tx() as conn:  # FK: unknown chat -> StoreError
            await conn.execute(sql, *_row_values(file, cols), content)
        return file

    async def get_file(self, file_id: UUID, user_id: str) -> tuple[ChatFile, bytes] | None:
        row = await self.pool.fetchrow(
            "SELECT f.* FROM chat_files f JOIN chats c ON c.id = f.chat_id "
            "WHERE f.id = $1 AND c.user_id = $2 AND c.deleted_at IS NULL",
            file_id, user_id,
        )  # fmt: skip
        if row is None:
            return None
        data = dict(row)
        content = bytes(data.pop("content"))
        return ChatFile.model_validate(data), content

    async def files_for_message(self, message_id: UUID) -> list[ChatFile]:
        cols = ", ".join(_columns("chat_files"))
        rows = await self.pool.fetch(
            f"SELECT {cols} FROM chat_files WHERE message_id = $1 ORDER BY created_at", message_id
        )
        return [_record("chat_files", r) for r in rows]
