"""The agent API (docs/api-keys.md): the account's API key (GET/POST/DELETE /api-key, logged in) and the agent behind
it (POST /agent/messages, GET /agent/messages/{id}, with `Authorization: Bearer eg_...`).

An API message is an ordinary job of the key's account: it goes on the same queue, writes the same chat (so it shows
in the app's chat list, map and images) and counts toward the same hourly and daily limits. Two things differ:
- its job options carry `budget_usd`, the key's money left, and the worker stops every model call of the message at
  that budget (checks too), so the account's API spend never passes its limit_usd ($2);
- a key runs one message at a time (Redis lock `apikey:open:{user_id}` holding the job id), so two parallel messages
  can't each spend the rest.

The answer waits up to wait_s (at most 60 s: Cloudflare cuts a request at 100 s) and is 202 while the agent still
works; GET /agent/messages/{id} answers the same shape, with the final text and the results as JSON when done."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from earthgrep import jobs as store
from earthgrep.agent_schemas import MAX_SHOWN, AgentName, Tier
from earthgrep.chats import ChatStore
from earthgrep.results_export import ATTRIBUTION, export_rows, shown_example_rows
from earthgrep.runlog import get_logger
from earthgrep_api import apikeys as ak
from earthgrep_api import chats as ch
from earthgrep_api import ratelimit
from earthgrep_api.errors import ApiError
from earthgrep_api.models import (
    AgentKeySpend,
    AgentMessageCreate,
    AgentReply,
    AgentResults,
    ApiKeyCreated,
    ApiKeyInfo,
    ErrorResponse,
    JobStatus,
    SearchDetail,
)
from earthgrep_api.session import Caller, require_session
from earthgrep_api.settings import ApiSettings

log = get_logger("api")
ERR = {"model": ErrorResponse, "description": "Error"}
LOCK_TTL_S = 2 * 3600  # longer than any message (20 min wall); a lock of a job that died just runs out
POLL_S = 1.0
BEARER = [{"apiKey": []}]
TIER_ORDER = {t.value: i for i, t in enumerate(Tier)}  # sure_yes, likely_yes, unsure, unchecked, likely_no, sure_no
LoggedIn = Annotated[Caller, Depends(require_session)]
ClientHeader = Annotated[str, Header(alias="X-Earthgrep-Client", examples=["web/1"])]

# KEYS[1] the key's lock; ARGV: new job id, the value it must still hold ('' = none), ttl. 1 = taken.
_TAKE = """
local cur = redis.call('GET', KEYS[1])
if (cur == false and ARGV[2] == '') or cur == ARGV[2] then
  redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[3])
  return 1
end
return 0
"""


def lock_key(user_id: str) -> str:
    return f"apikey:open:{user_id}"


def install(
    v1: FastAPI,
    *,
    settings: ApiSettings,
    redis: Redis,
    enqueue: Callable[[str], Awaitable[Any]],
    keys: Callable[[], ak.ApiKeyStore],
    chats: Callable[[], ChatStore],
) -> None:
    r = redis

    # ---- the key (logged in, from the app's settings) -------------------------------------------------------------
    async def info(user_id: str) -> ApiKeyInfo:
        k = await keys().get(user_id)
        spent = await keys().spent_usd(user_id)
        limit = k.limit_usd if k else settings.api_key_limit_usd
        active = k is not None and k.active
        return ApiKeyInfo(
            exists=active, prefix=k.prefix if active and k else None, created_at=k.created_at if active and k else None,
            last_used_at=k.last_used_at if active and k else None, limit_usd=limit, spent_usd=round(spent, 4),
            left_usd=round(max(0.0, limit - spent), 4),
        )  # fmt: skip

    @v1.get("/api-key", operation_id="getApiKey", responses={401: ERR, 503: ERR})
    async def get_api_key(caller: LoggedIn) -> ApiKeyInfo:
        """The account's API key (its first characters only) and what API messages cost so far."""
        return await info(caller.user_id)

    @v1.post("/api-key", operation_id="createApiKey", status_code=201, responses={401: ERR, 422: ERR, 503: ERR})
    async def create_api_key(caller: LoggedIn, x_earthgrep_client: ClientHeader) -> ApiKeyCreated:
        """Make the account's API key, or replace it: the old key stops at once. The spend stays with the account."""
        key, h, prefix = ak.new_key()
        await keys().put(caller.user_id, h, prefix, settings.api_key_limit_usd)
        log.info("api key made", extra={"user_id": caller.user_id})
        return ApiKeyCreated(key=key, **(await info(caller.user_id)).model_dump())

    @v1.delete(
        "/api-key", operation_id="deleteApiKey", status_code=204,
        responses={204: {"description": "The key no longer works"}, 401: ERR, 422: ERR, 503: ERR},
    )  # fmt: skip
    async def delete_api_key(caller: LoggedIn, x_earthgrep_client: ClientHeader) -> Response:
        if await keys().revoke(caller.user_id):
            log.info("api key deleted", extra={"user_id": caller.user_id})
        return Response(status_code=204)

    # ---- the agent (API key) ---------------------------------------------------------------------------------------
    async def key_caller(request: Request) -> tuple[ak.ApiKey, str]:
        raw = ak.bearer(request)
        k = await keys().by_hash(ak.key_hash(raw)) if raw else None
        users = request.app.state.users
        user = await users.get(k.user_id) if k is not None and users is not None else None
        if k is None or user is None or user.status != "active":
            raise ak.unauthorized()
        if not user.email_verified:  # same rule as the app (session.require_session)
            raise ApiError(403, "email_unverified", "Please confirm your email first. Open the link we mailed you.")
        return k, user.id

    async def spend(k: ak.ApiKey) -> AgentKeySpend:
        spent = await keys().spent_usd(k.user_id)
        return AgentKeySpend(spent_usd=round(spent, 4), limit_usd=k.limit_usd,
                             left_usd=round(max(0.0, k.limit_usd - spent), 4))  # fmt: skip

    async def status_of(job_id: str) -> tuple[JobStatus, dict[str, Any] | None]:
        meta = await store.get_meta(r, job_id)
        if meta is not None:
            return JobStatus(meta["status"]), meta
        m = await chats().message_for_job(job_id)  # Redis forgot the job (24 h): the chat still knows
        return (JobStatus(m.status.value) if m else JobStatus.failed), None

    async def result_rows(search_id: uuid.UUID, which: str) -> AgentResults | None:
        """The results of the search's latest round. `shown`: the places the agent's last `show` put on the map, in
        tier order (sure_yes first), then rank, then the unsure examples shown with them; nothing shown: all rows.
        `all`: every row of the round by rank."""
        st = chats()
        rows = await export_rows(st, search_id)
        if not rows:
            return None
        selection, total = "all", len(rows)
        s = await st.get_search(search_id)
        rounds = await st.list_rounds(search_id)
        if which == "shown" and s is not None and rounds:
            detail = SearchDetail(search=s, labels=await st.labels_for_search(search_id))
            detail.latest_round = rounds[-1]
            detail.results = await st.results_for_round(rounds[-1].id)
            show = await ch.shown(st, s, detail)
            if show is not None:
                rnd = next(r for r in rounds if r.id == show.round_id)
                rank = {r.place_id: r.rank for r in await st.results_for_round(rnd.id)}
                keep = {rank[p] for p in show.place_ids if p in rank}
                every = await export_rows(st, search_id, rnd.n)
                rows = sorted(
                    (r for r in every if r["rank"] in keep), key=lambda r: (TIER_ORDER.get(r["tier"], 9), r["rank"])
                )
                # The map also shows the search's unsure examples after the round's places (show tool), and the
                # agent's text counts them: list them too, so the answer has the same places as the map.
                extra = await shown_example_rows(st, search_id, rnd.n)
                rows = rows[: MAX_SHOWN - len(extra)] + extra
                selection, total = "shown", len(every)
        return AgentResults.model_validate({"attribution": ATTRIBUTION, "selection": selection, "count": len(rows),
                                            "total": total, "results": rows})  # fmt: skip

    async def reply(k: ak.ApiKey, job_id: str, agent: str, wait_s: float, which: str = "shown") -> JSONResponse:
        loop = asyncio.get_running_loop()
        until = loop.time() + wait_s
        status, _ = await status_of(job_id)
        while status.value not in store.TERMINAL and loop.time() < until:
            await asyncio.sleep(min(POLL_S, max(0.0, until - loop.time())))
            status, _ = await status_of(job_id)
        m = await chats().message_for_job(job_id)
        if m is None:
            raise ApiError(404, "not_found", "This message does not exist or was deleted.")
        body: dict[str, Any] = {
            "message_id": job_id, "chat_id": m.chat_id, "agent": agent, "status": status, "created_at": m.created_at,
            "app_url": f"{settings.public_url.rstrip('/')}/app/c/{m.chat_id}", "key": await spend(k),
        }  # fmt: skip
        done = status.value in store.TERMINAL
        if done:
            body |= {"text": m.text or None, "kind": m.kind.value if m.kind else None,
                     "reason_code": m.reason_code.value if m.reason_code else None, "cost_usd": m.cost_usd,
                     "search_id": m.search_id}  # fmt: skip
            body["results"] = await result_rows(m.search_id, which) if m.search_id else None
        out = AgentReply.model_validate(body)
        return JSONResponse(out.model_dump(mode="json"), status_code=200 if done else 202)

    agent_responses: dict[int | str, dict[str, Any]] = {
        200: {"model": AgentReply, "description": "The agent finished within wait_s: its answer and results"},
        202: {"model": AgentReply, "description": "Still working: poll GET /agent/messages/{message_id}"},
        401: ERR,
        402: ERR,
        403: ERR,
        404: ERR,
        409: ERR,
        422: ERR,
        429: ERR,
        503: ERR,
    }

    @v1.post(
        "/agent/messages", operation_id="createAgentMessage", response_model=AgentReply, responses=agent_responses,
        openapi_extra={"security": BEARER},
    )  # fmt: skip
    async def create_agent_message(body: AgentMessageCreate, request: Request) -> JSONResponse:
        """Ask the agent (API key). Waits up to wait_s for the answer; 202 if it is still working then."""
        k, uid = await key_caller(request)
        s = settings
        if s.agent_harness != "v2":  # the ms2 harness has no per-message budget, so the cap would not hold
            raise ApiError(503, "agent_unavailable", "The agent API is not available on this server.")
        if s.require_search and (await v1.state.probe.get())["search"] != "up":
            raise ApiError(503, "search_unavailable", "Search is starting up, try again in a few minutes.",
                           retry_after_s=60)  # fmt: skip
        left = k.limit_usd - await keys().spent_usd(uid)
        if left < ak.MIN_LEFT_USD:
            raise ApiError(402, "spend_limit_reached",
                           f"This API key has used its ${k.limit_usd:.2f}. Ask us for more.")  # fmt: skip
        job_id = uuid.uuid4().hex
        lk = lock_key(uid)
        cur = await r.get(lk)
        if cur is not None:
            status, meta = await status_of(cur.decode())
            if meta is not None and status.value not in store.TERMINAL:
                raise ApiError(409, "busy", "This key has a message running. Wait for its answer, then send the next.",
                               details={"message_id": cur.decode()})  # fmt: skip
        took = await r.eval(_TAKE, 1, lk, job_id, cur.decode() if cur else "", str(LOCK_TTL_S))  # ty: ignore[invalid-await]
        if not int(took):
            raise ApiError(409, "busy", "This key has a message running. Wait for its answer, then send the next.")

        async def give_back(*rate_keys: str) -> None:
            for key in rate_keys:
                await ratelimit.undo(r, key)
            if (await r.get(lk) or b"").decode() == job_id:
                await r.delete(lk)

        user_key = f"rl:jobs:u:{uid}"
        wait = await ratelimit.hit(r, user_key, s.jobs_per_user_hour, 3600)
        if wait is not None:
            await give_back()
            raise ApiError(429, "rate_limited", f"That is a lot of questions. Try again in {wait} s.",
                           retry_after_s=wait)  # fmt: skip
        day_key, day_window = ratelimit.day_key_and_window()
        wait = await ratelimit.hit(r, day_key, s.jobs_per_day, day_window)
        if wait is not None:
            await give_back(user_key)
            raise ApiError(429, "rate_limited", "Earthgrep has reached today's limit. Try again tomorrow.",
                           retry_after_s=wait)  # fmt: skip
        chat_id, cmid = body.chat_id or uuid.uuid4(), uuid.uuid4()
        try:
            wanted = AgentName(body.agent.value)
            chat = await ch.start_turn(chats(), uid, chat_id, cmid, job_id, body.text, None, wanted)
        except ApiError:
            await give_back(user_key, day_key)
            raise
        agent = body.agent.value
        await keys().add_job(uid, job_id, agent)  # before the first model call, so the spend counts it from the start
        await keys().touch(uid)
        options = {"agent": agent, "budget_usd": round(left, 4), "via": "api_key"}
        await store.create_job(r, job_id=job_id, session_id=f"apikey:{uid}", user_id=uid,
                               conversation_id=str(chat_id), client_msg_id=str(cmid), text=body.text,
                               options=options, agent=chat.agent.value)  # fmt: skip
        await enqueue(job_id)
        log.info("api message queued", extra={"job_id": job_id, "user_id": uid, "agent": agent, "left_usd": left})
        return await reply(k, job_id, agent, body.wait_s, body.results)

    @v1.get(
        "/agent/messages/{message_id}", operation_id="getAgentMessage", response_model=AgentReply,
        responses={k: v for k, v in agent_responses.items() if k in (200, 202, 401, 403, 404)},
        openapi_extra={"security": BEARER},
    )  # fmt: skip
    async def get_agent_message(
        message_id: str,
        request: Request,
        wait_s: Annotated[int, Query(ge=0, le=60)] = 0,
        results: Annotated[Literal["shown", "all"], Query()] = "shown",
    ) -> JSONResponse:
        """An API message: 202 while the agent works, 200 with its answer and results when it is done."""
        k, uid = await key_caller(request)
        agent = await keys().job_agent(uid, message_id)
        if agent is None:
            raise ApiError(404, "not_found", "This message does not exist or was sent with another account.")
        return await reply(k, message_id, agent, wait_s, results)
