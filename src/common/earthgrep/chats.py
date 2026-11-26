"""Chat store of the search agent v2 (contract P04, docs/agent/CONTRACTS.md): chats, messages, searches, scopes,
places, rounds, results, labels, agent steps and the files make_file wrote, as earthgrep.agent_schemas records.

`ChatStore` is the interface; `InMemoryChatStore` backs tests, fakes and `make up`; the Postgres store (P11,
migrations 0004-0009) passes the same test suite (src/common/tests/test_chats.py, fixture `store`).

Rules every implementation keeps:
- Ownership: chat reads take the caller's user_id; another user's or a deleted chat reads as None (the API's 404).
- No label sharing: the only label read is `labels_for_search(search_id)`, and `add_labels` refuses a label whose
  place belongs to another search.
- Handles: `open_search` gives the chat's next handle (s1, s2, ...) and makes the search active.
- Records are returned as copies; change them through the store's methods.
- Files: `get_file` takes the caller's user id like a chat read; another user's file, or one of a deleted chat, is None.
The cost ledger (llm_calls) is written by the Meter (earthgrep_agents.v2.api.Meter), not through this store; `usage`
only reads it.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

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


class StoreError(ValueError):
    """A write that breaks a store rule (unknown parent, label crossing searches, duplicate rank)."""


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class UsageRow:
    at: datetime  # when the query's first paid call was made
    usd: float
    text: str | None  # what the user asked; None once its chat is deleted (the cost stays)


@dataclass(frozen=True)
class Usage:
    total_usd: float
    last_7_days_usd: float
    rows: list[UsageRow]  # newest first


class ChatStore(Protocol):
    # chats (owned by user_id; soft delete)
    async def create_chat(
        self, user_id: str, chat_id: UUID | None = None, title: str = "", agent: AgentName = AgentName.default
    ) -> Chat: ...
    async def get_chat(self, chat_id: UUID, user_id: str) -> Chat | None: ...
    async def list_chats(self, user_id: str, limit: int = 50, before: datetime | None = None) -> list[Chat]: ...
    async def rename_chat(self, chat_id: UUID, user_id: str, title: str) -> Chat | None: ...
    async def delete_chat(self, chat_id: UUID, user_id: str) -> bool: ...
    async def set_active_search(self, chat_id: UUID, search_id: UUID | None) -> None: ...

    # messages
    async def add_message(self, message: Message) -> Message: ...
    async def update_message(self, message_id: UUID, **fields: Any) -> Message: ...
    async def list_messages(self, chat_id: UUID) -> list[Message]: ...
    async def message_for_job(self, job_id: str) -> Message | None: ...  # the agent message of a job
    async def usage(self, user_id: str, limit: int = 100, before: datetime | None = None) -> Usage:
        """What the user spent, query by query. Totals cover all of it, `rows` the page older than `before`."""
        ...

    # searches and scopes
    async def open_search(self, chat_id: UUID, title: str, concept_card: ConceptCard | None = None) -> Search: ...
    async def get_search(self, search_id: UUID) -> Search | None: ...
    async def list_searches(self, chat_id: UUID) -> list[Search]: ...
    async def update_search(self, search_id: UUID, **fields: Any) -> Search: ...
    async def add_scope(self, scope: Scope) -> Scope: ...
    async def get_scope(self, scope_id: UUID) -> Scope | None: ...

    # places, rounds, results
    async def add_places(self, places: list[Place]) -> None: ...
    async def update_place(self, place_id: UUID, **fields: Any) -> Place: ...
    async def get_places(self, search_id: UUID, ids: list[UUID] | None = None) -> list[Place]: ...
    async def add_round(self, round: Round, results: list[Result]) -> Round: ...
    async def update_round(self, round_id: UUID, **fields: Any) -> Round: ...
    async def list_rounds(self, search_id: UUID) -> list[Round]: ...
    async def results_for_round(self, round_id: UUID) -> list[Result]: ...

    # labels: the only read is by search
    async def add_labels(self, labels: list[Label]) -> None: ...
    async def labels_for_search(self, search_id: UUID) -> list[Label]: ...

    # agent steps
    async def add_step(self, step: Step) -> None: ...
    async def update_step(self, step_id: UUID, **fields: Any) -> Step: ...
    async def get_step(self, step_id: UUID) -> Step | None: ...
    async def steps_for_search(self, search_id: UUID) -> list[Step]: ...
    async def steps_for_message(self, message_id: UUID) -> list[Step]: ...

    # files make_file wrote (metadata + bytes); reads by the owner only
    async def add_file(self, file: ChatFile, content: bytes) -> ChatFile: ...
    async def get_file(self, file_id: UUID, user_id: str) -> tuple[ChatFile, bytes] | None: ...
    async def files_for_message(self, message_id: UUID) -> list[ChatFile]: ...


SOURCE_RANK = {"haiku": 0, "agent": 1, "user": 2}  # which label counts: user over the agent's own look over Haiku


def latest_labels(labels: list[Label]) -> dict[UUID, Label]:
    """The label that counts per place: a user's mark beats the agent's (it looked at the image itself, tool `look`),
    which beats Haiku's; then the newest wins."""
    best: dict[UUID, Label] = {}
    for lab in sorted(labels, key=lambda x: (SOURCE_RANK.get(x.source, 0), x.created_at)):
        best[lab.place_id] = lab
    return best


def _set(rec: Any, fields: dict[str, Any]) -> Any:
    return type(rec).model_validate(rec.model_dump() | fields)


class InMemoryChatStore:
    """Dict-backed ChatStore (tests, fakes, `make up` without Postgres). Not shared between processes."""

    def __init__(self) -> None:
        self.chats: dict[UUID, Chat] = {}
        self.messages: dict[UUID, Message] = {}
        self.searches: dict[UUID, Search] = {}
        self.scopes: dict[UUID, Scope] = {}
        self.places: dict[UUID, Place] = {}
        self.rounds: dict[UUID, Round] = {}
        self.results: dict[UUID, list[Result]] = {}
        self.labels: list[Label] = []
        self.steps: dict[UUID, Step] = {}
        self.files: dict[UUID, tuple[ChatFile, bytes]] = {}

    @staticmethod
    def _copy[T: Any](rec: T) -> T:
        return rec.model_copy(deep=True)

    def _need(self, table: dict[UUID, Any], key: UUID, what: str) -> Any:
        if key not in table:
            raise StoreError(f"unknown {what} {key}")
        return table[key]

    # chats
    async def create_chat(
        self, user_id: str, chat_id: UUID | None = None, title: str = "", agent: AgentName = AgentName.default
    ) -> Chat:
        cid = chat_id or new_id()
        if cid in self.chats:
            existing = self.chats[cid]
            if existing.user_id != user_id:
                raise StoreError(f"chat {cid} belongs to another user")
            return self._copy(existing)
        now = utcnow()
        self.chats[cid] = Chat(id=cid, user_id=user_id, title=title, agent=agent, created_at=now, updated_at=now)
        return self._copy(self.chats[cid])

    def _own(self, chat_id: UUID, user_id: str) -> Chat | None:
        c = self.chats.get(chat_id)
        return c if c is not None and c.user_id == user_id and c.deleted_at is None else None

    async def get_chat(self, chat_id: UUID, user_id: str) -> Chat | None:
        c = self._own(chat_id, user_id)
        return self._copy(c) if c else None

    async def list_chats(self, user_id: str, limit: int = 50, before: datetime | None = None) -> list[Chat]:
        mine = [c for c in self.chats.values() if c.user_id == user_id and c.deleted_at is None]
        mine = [c for c in mine if before is None or c.updated_at < before]
        mine.sort(key=lambda c: c.updated_at, reverse=True)
        return [self._copy(c) for c in mine[:limit]]

    async def rename_chat(self, chat_id: UUID, user_id: str, title: str) -> Chat | None:
        c = self._own(chat_id, user_id)
        if c is None:
            return None
        self.chats[chat_id] = _set(c, {"title": title, "updated_at": utcnow()})
        return self._copy(self.chats[chat_id])

    async def delete_chat(self, chat_id: UUID, user_id: str) -> bool:
        c = self._own(chat_id, user_id)
        if c is None:
            return False
        self.chats[chat_id] = _set(c, {"deleted_at": utcnow()})
        return True

    async def set_active_search(self, chat_id: UUID, search_id: UUID | None) -> None:
        c = self._need(self.chats, chat_id, "chat")
        if search_id is not None and self._need(self.searches, search_id, "search").chat_id != chat_id:
            raise StoreError("search belongs to another chat")
        self.chats[chat_id] = _set(c, {"active_search_id": search_id, "updated_at": utcnow()})

    # messages
    async def add_message(self, message: Message) -> Message:
        c = self._need(self.chats, message.chat_id, "chat")
        self.messages[message.id] = self._copy(message)
        self.chats[c.id] = _set(c, {"updated_at": utcnow()})
        return self._copy(message)

    async def update_message(self, message_id: UUID, **fields: Any) -> Message:
        m = _set(self._need(self.messages, message_id, "message"), fields)
        self.messages[message_id] = m
        return self._copy(m)

    async def list_messages(self, chat_id: UUID) -> list[Message]:
        ms = sorted((m for m in self.messages.values() if m.chat_id == chat_id), key=lambda m: m.created_at)
        return [self._copy(m) for m in ms]

    async def message_for_job(self, job_id: str) -> Message | None:
        hit = [m for m in self.messages.values() if m.job_id == job_id and m.role == "agent"]
        return self._copy(hit[0]) if hit else None

    async def usage(self, user_id: str, limit: int = 100, before: datetime | None = None) -> Usage:
        """Without a ledger here: the agent messages' cost."""
        week = utcnow() - timedelta(days=7)
        all_rows = []
        for m in self.messages.values():
            chat = self.chats[m.chat_id]
            if m.role != "agent" or not m.cost_usd or chat.user_id != user_id:
                continue
            asked = [u for u in self.messages.values() if u.job_id == m.job_id and u.role == "user"]
            text = asked[0].text if asked and chat.deleted_at is None else None
            all_rows.append(UsageRow(at=m.created_at, usd=float(m.cost_usd), text=text))
        all_rows.sort(key=lambda u: u.at, reverse=True)
        page = [u for u in all_rows if before is None or u.at < before][:limit]
        return Usage(sum(u.usd for u in all_rows), sum(u.usd for u in all_rows if u.at > week), page)

    # searches and scopes
    async def open_search(self, chat_id: UUID, title: str, concept_card: ConceptCard | None = None) -> Search:
        self._need(self.chats, chat_id, "chat")
        n = 1 + sum(s.chat_id == chat_id for s in self.searches.values())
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
        self.searches[s.id] = s
        await self.set_active_search(chat_id, s.id)
        return self._copy(s)

    async def get_search(self, search_id: UUID) -> Search | None:
        s = self.searches.get(search_id)
        return self._copy(s) if s else None

    async def list_searches(self, chat_id: UUID) -> list[Search]:
        ss = sorted((s for s in self.searches.values() if s.chat_id == chat_id), key=lambda s: int(s.handle[1:]))
        return [self._copy(s) for s in ss]

    async def update_search(self, search_id: UUID, **fields: Any) -> Search:
        s = _set(self._need(self.searches, search_id, "search"), fields | {"updated_at": utcnow()})
        self.searches[search_id] = s
        return self._copy(s)

    async def add_scope(self, scope: Scope) -> Scope:
        self._need(self.searches, scope.search_id, "search")
        self.scopes[scope.id] = self._copy(scope)
        return self._copy(scope)

    async def get_scope(self, scope_id: UUID) -> Scope | None:
        s = self.scopes.get(scope_id)
        return self._copy(s) if s else None

    # places, rounds, results
    async def add_places(self, places: list[Place]) -> None:
        for p in places:
            self._need(self.searches, p.search_id, "search")
        for p in places:
            self.places[p.id] = self._copy(p)

    async def update_place(self, place_id: UUID, **fields: Any) -> Place:
        p = _set(self._need(self.places, place_id, "place"), fields)
        self.places[place_id] = p
        return self._copy(p)

    async def get_places(self, search_id: UUID, ids: list[UUID] | None = None) -> list[Place]:
        want = set(ids) if ids is not None else None
        ps = [p for p in self.places.values() if p.search_id == search_id and (want is None or p.id in want)]
        return [self._copy(p) for p in sorted(ps, key=lambda p: p.created_at)]

    async def add_round(self, round: Round, results: list[Result]) -> Round:
        self._need(self.searches, round.search_id, "search")
        self._need(self.scopes, round.scope_id, "scope")
        if any(r.search_id == round.search_id and r.n == round.n for r in self.rounds.values()):
            raise StoreError(f"round {round.n} exists")
        ranks = [r.rank for r in results]
        if len(set(ranks)) != len(ranks) or len({r.place_id for r in results}) != len(results):
            raise StoreError("duplicate rank or place in results")
        for r in results:
            if r.round_id != round.id or self._need(self.places, r.place_id, "place").search_id != round.search_id:
                raise StoreError("result of another round or search")
        self.rounds[round.id] = self._copy(round)
        self.results[round.id] = sorted((self._copy(r) for r in results), key=lambda r: r.rank)
        return self._copy(round)

    async def update_round(self, round_id: UUID, **fields: Any) -> Round:
        r = _set(self._need(self.rounds, round_id, "round"), fields)
        self.rounds[round_id] = r
        return self._copy(r)

    async def list_rounds(self, search_id: UUID) -> list[Round]:
        rs = sorted((r for r in self.rounds.values() if r.search_id == search_id), key=lambda r: r.n)
        return [self._copy(r) for r in rs]

    async def results_for_round(self, round_id: UUID) -> list[Result]:
        return [self._copy(r) for r in self.results.get(round_id, [])]

    # labels
    async def add_labels(self, labels: list[Label]) -> None:
        for lab in labels:
            if self._need(self.places, lab.place_id, "place").search_id != lab.search_id:
                raise StoreError("a label must belong to the search of its place (no label sharing)")
        self.labels += [self._copy(lab) for lab in labels]

    async def labels_for_search(self, search_id: UUID) -> list[Label]:
        return [self._copy(lab) for lab in self.labels if lab.search_id == search_id]

    # agent steps
    async def add_step(self, step: Step) -> None:
        if any(s.job_id == step.job_id and s.seq == step.seq for s in self.steps.values()):
            raise StoreError(f"step {step.seq} of job {step.job_id} exists")
        self.steps[step.id] = self._copy(step)

    async def update_step(self, step_id: UUID, **fields: Any) -> Step:
        s = _set(self._need(self.steps, step_id, "step"), fields)
        self.steps[step_id] = s
        return self._copy(s)

    async def get_step(self, step_id: UUID) -> Step | None:
        s = self.steps.get(step_id)
        return self._copy(s) if s else None

    async def steps_for_search(self, search_id: UUID) -> list[Step]:
        ss = sorted((s for s in self.steps.values() if s.search_id == search_id), key=lambda s: s.started_at)
        return [self._copy(s) for s in ss]

    async def steps_for_message(self, message_id: UUID) -> list[Step]:
        ss = sorted((s for s in self.steps.values() if s.message_id == message_id), key=lambda s: s.seq)
        return [self._copy(s) for s in ss]

    # files
    async def add_file(self, file: ChatFile, content: bytes) -> ChatFile:
        self._need(self.chats, file.chat_id, "chat")
        if file.size != len(content):
            raise StoreError(f"file {file.id}: size {file.size} != {len(content)} bytes")
        if file.id in self.files:
            raise StoreError(f"file {file.id} exists")
        self.files[file.id] = (self._copy(file), bytes(content))
        return self._copy(file)

    async def get_file(self, file_id: UUID, user_id: str) -> tuple[ChatFile, bytes] | None:
        found = self.files.get(file_id)
        if found is None or self._own(found[0].chat_id, user_id) is None:
            return None
        return self._copy(found[0]), found[1]

    async def files_for_message(self, message_id: UUID) -> list[ChatFile]:
        fs = sorted((f for f, _ in self.files.values() if f.message_id == message_id), key=lambda f: f.created_at)
        return [self._copy(f) for f in fs]
