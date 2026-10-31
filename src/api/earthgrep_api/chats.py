"""v2 chats in the API (P12, P13): the chat store behind /chats, POST /jobs and the history of old jobs.

Ownership: every read goes through the caller's user id; another user's (or a deleted) chat is a 404, never a 403.
POST /jobs writes the chat (id = conversation_id, created on its first message) and both messages: the user's (id =
client_msg_id, so a retry never writes it twice) and the agent's (status queued, job_id), which the worker finishes.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from redis.asyncio import Redis

from earthgrep import jobs as job_store
from earthgrep.agent_schemas import (
    MAX_SHOWN,
    SHOW_TIERS,
    Chat,
    CheckLabel,
    FinalKind,
    Label,
    LabelSource,
    Message,
    MessageStatus,
    Search,
    ShowData,
    ShowFilter,
    new_id,
    tier_of,
)
from earthgrep.chats import ChatStore, InMemoryChatStore, StoreError, latest_labels, utcnow
from earthgrep.runlog import get_logger
from earthgrep_api.errors import ApiError
from earthgrep_api.models import ChatDetail, ChatSummary, PlaceMark, SearchDetail

log = get_logger("api")
TITLE_CHARS = 60
OPEN = (MessageStatus.queued, MessageStatus.running)


def not_found(what: str = "This chat") -> ApiError:
    return ApiError(404, "not_found", f"{what} does not exist or was deleted.")


async def open_store(database_url: str | None) -> ChatStore:
    """Postgres at DATABASE_URL (the pool connects on first use, so a DB outage fails chat calls, not start-up);
    without one an in-memory store (laptop runs without Postgres; lost on restart)."""
    if not database_url:
        log.warning("no DATABASE_URL: chats are kept in memory")
        return InMemoryChatStore()
    from earthgrep.chats_pg import PostgresChatStore

    return await PostgresChatStore.connect(database_url, min_size=0)


def summary(c: Chat) -> ChatSummary:
    return ChatSummary.model_validate(
        c.model_dump(include={"id", "title", "active_search_id", "created_at", "updated_at"})
    )


def chat_title(text: str) -> str:
    t = " ".join(text.split())
    return t if len(t) <= TITLE_CHARS else t[: TITLE_CHARS - 1].rstrip() + "…"


async def start_turn(
    store: ChatStore, user_id: str, chat_id: UUID, client_msg_id: UUID, job_id: str, text: str, search_id: UUID | None
) -> Message:
    """Write (or reuse) the chat and add the user's and the agent's message of a new job. 404 for another user's or a
    deleted chat, or a search_id outside this chat. Returns the agent message."""
    try:
        chat = await store.create_chat(user_id, chat_id=chat_id, title=chat_title(text))
    except StoreError as e:
        raise not_found() from e
    if chat.deleted_at is not None:
        raise not_found()
    if search_id is not None:
        s = await store.get_search(search_id)
        if s is None or s.chat_id != chat.id:
            raise not_found("This search")
    now = utcnow()
    user = Message(id=client_msg_id, chat_id=chat.id, role="user", text=text, job_id=job_id, search_id=search_id,
                   created_at=now)  # fmt: skip
    agent = Message(id=new_id(), chat_id=chat.id, role="agent", job_id=job_id, search_id=search_id,
                    status=MessageStatus.queued, created_at=now + timedelta(microseconds=1))  # fmt: skip
    await store.add_message(user)
    await store.add_message(agent)
    log.info("chat turn written", extra={"job_id": job_id, "chat_id": str(chat.id), "message_id": str(agent.id)})
    return agent


async def open_jobs(store: ChatStore, chat_id: UUID) -> list[str]:
    """Job ids of the chat's agent messages that are still queued or running."""
    return [m.job_id for m in await store.list_messages(chat_id) if m.role == "agent" and m.status in OPEN and m.job_id]


async def shown(store: ChatStore, s: Search, detail: SearchDetail) -> ShowData | None:
    """The last `show` of the search, rebuilt from its step (filter and round) and the labels: places of that round
    whose tier the filter keeps, in rank order, at most MAX_SHOWN."""
    shows = [x for x in await store.steps_for_search(s.id) if x.name == "show" and x.status in (None, "ok")]
    if not shows or detail.latest_round is None:
        return None
    filt = ShowFilter(shows[-1].input.get("filter") or ShowFilter.default)
    rounds = {r.n: r for r in await store.list_rounds(s.id)}
    rnd = rounds.get(shows[-1].input.get("round") or detail.latest_round.n, detail.latest_round)
    results = detail.results if rnd.id == detail.latest_round.id else await store.results_for_round(rnd.id)
    best = latest_labels(detail.labels)
    keep = SHOW_TIERS[filt]
    ids = [r.place_id for r in results if tier_of(best[r.place_id].label if r.place_id in best else None) in keep]
    line = " · ".join(
        x for x in (detail.scope.label if detail.scope else None, str(rnd.year), f"{rnd.resolution_m} m") if x
    )
    note = f"{MAX_SHOWN} of {len(ids)} shown; the export has all" if len(ids) > MAX_SHOWN else None
    return ShowData(search_id=s.id, round_id=rnd.id, filter=filt, place_ids=ids[:MAX_SHOWN], total=len(results),
                    note=note, scope_line=line)  # fmt: skip


async def chat_detail(store: ChatStore, chat: Chat) -> ChatDetail:
    searches = []
    for s in await store.list_searches(chat.id):
        d = SearchDetail(search=s, labels=await store.labels_for_search(s.id))
        d.scope = await store.get_scope(s.scope_id) if s.scope_id else None
        rounds = await store.list_rounds(s.id)
        if rounds:
            d.latest_round = rounds[-1]
            d.results = await store.results_for_round(rounds[-1].id)
        in_round = {r.place_id for r in d.results}
        d.places = [p for p in await store.get_places(s.id) if p.origin == "example" or p.id in in_round]
        d.shown = await shown(store, s, d)
        users = {x.place_id for x in d.labels if x.source is LabelSource.user}
        d.marks = [place_mark(s.id, pid, d.labels) for pid in users]
        searches.append(d)
    return ChatDetail(chat=summary(chat), messages=await store.list_messages(chat.id), searches=searches)


async def job_from_history(store: ChatStore, job_id: str, user_id: str) -> dict[str, Any] | None:
    """GET /jobs/{id} after Redis forgot the job (24 h): the job rebuilt from its two messages, with one `status` and
    one `final` event. None if there is no such job or it is not the caller's."""
    agent = await store.message_for_job(job_id)
    if agent is None or await store.get_chat(agent.chat_id, user_id) is None:
        return None
    msgs = await store.list_messages(agent.chat_id)
    user = next((m for m in msgs if m.role == "user" and m.job_id == job_id), None)
    if user is None:
        return None
    end = agent.finished_at or agent.created_at
    at = end.strftime("%Y-%m-%dT%H:%M:%SZ")
    events: list[dict[str, Any]] = [{"seq": 1, "type": "status", "at": at, "data": {"phase": agent.status.value}}]
    search = await store.get_search(agent.search_id) if agent.search_id else None
    scope = await store.get_scope(search.scope_id) if search and search.scope_id else None
    if search and scope:  # the map keeps the scope's outline
        data = {"search_id": str(search.id), "scope": scope.model_dump(mode="json")}
        events.append({"seq": len(events) + 1, "type": "scope", "at": at, "data": data})
    if agent.kind is not None:
        final = {"kind": agent.kind.value, "text": agent.text, "search_id": agent.search_id,
                 "reason_code": agent.reason_code, "cost_usd": agent.cost_usd}  # fmt: skip
        events.append({"seq": len(events) + 1, "type": "final", "at": at, "data": final})
    return {
        "job_id": job_id,
        "conversation_id": agent.chat_id,
        "client_msg_id": user.id,
        "text": user.text,
        "status": agent.status.value,
        "created_at": user.created_at,
        "updated_at": end,
        "last_seq": len(events),
        "events": events,
        "cost_usd": agent.cost_usd,
    }


# ---- the user's marks (PUT /searches/{id}/places/{id}/mark): Labels with source user, read like Haiku's -------------

MARKS = {"yes": CheckLabel.sure_yes, "no": CheckLabel.sure_no}


def place_mark(search_id: UUID, place_id: UUID, labels: list[Label]) -> PlaceMark:
    mine = [x for x in labels if x.place_id == place_id]
    haiku = latest_labels([x for x in mine if x.source is LabelSource.haiku]).get(place_id)
    user = latest_labels([x for x in mine if x.source is LabelSource.user]).get(place_id)
    best = user or haiku
    return PlaceMark(
        search_id=search_id, place_id=place_id,
        mark=None if user is None else "yes" if user.score > 0 else "no",
        haiku_tier=tier_of(haiku.label if haiku else None), haiku_score=haiku.score if haiku else None,
        tier=tier_of(best.label if best else None), score=best.score if best else None,
    )  # fmt: skip


async def set_mark(store: ChatStore, user_id: str, search_id: UUID, place_id: UUID, mark: str) -> PlaceMark:
    """The user marks a place of their own search yes or no (a sure label that beats Haiku's), or clears the mark.
    404 for another user's search or a place outside it."""
    s = await store.get_search(search_id)
    if s is None or await store.get_chat(s.chat_id, user_id) is None:
        raise not_found("This search")
    places = await store.get_places(search_id, [place_id])
    if not places:
        raise not_found("This place")
    p = places[0]
    await store.clear_user_marks(search_id, place_id)
    if mark in MARKS:
        lab = MARKS[mark]
        await store.add_labels([Label(
            id=new_id(), search_id=search_id, place_id=place_id, label=lab, score=lab.score,
            source=LabelSource.user, lon=p.lon, lat=p.lat, created_at=utcnow(),
        )])  # fmt: skip
    log.info("place marked", extra={"search_id": str(search_id), "place_id": str(place_id), "mark": mark})
    return place_mark(search_id, place_id, await store.labels_for_search(search_id))


async def cancel_orphaned(store: ChatStore | None, r: Redis, job_id: str) -> bool:
    """Stop on a job whose worker is gone (restart or crash): nobody will ever read cancel_requested, so end it here:
    job cancelled (status event) and its agent message cancelled. False if the job has a live worker or has ended."""
    if not await job_store.job_orphaned(r, job_id):
        return False
    await job_store.set_status(r, job_id, "cancelled")
    await job_store.append_event(r, job_id, "status", {"phase": "cancelled", "detail": "worker stopped"})
    if store is not None and (m := await store.message_for_job(job_id)) is not None and m.status in OPEN:
        await store.update_message(m.id, status=MessageStatus.cancelled, kind=FinalKind.cancelled, finished_at=utcnow())
    log.warning("orphaned job cancelled by the API", extra={"job_id": job_id})
    return True
