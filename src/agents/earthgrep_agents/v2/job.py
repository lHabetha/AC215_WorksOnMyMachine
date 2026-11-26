"""Job lifecycle of a v2 agent message (P15): from the queued job to the finished chat message.

The API wrote the chat turn (earthgrep_api.chats.start_turn): the user's message and the agent's (queued, job_id).
Here: mark both job and message running, build the ToolContext, run the loop (agent 2's `run_message`) with a
StepRecorder that turns Stop (earthgrep.jobs.cancel_requested) into ctx.cancel, then finish the agent message with
its text, kind, reason, search, cost (the Meter's total for the message) and finished_at, and end the job:
done, cancelled (Stop pressed) or failed (the loop raised; an `error` event says so).
"""

import os
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis

from earthgrep import jobs
from earthgrep.agent_schemas import EventData, EventType, FinalData, FinalKind, Message, MessageStatus
from earthgrep.chats import ChatStore, utcnow
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import SearchV2
from earthgrep_agents.backends import LLMUnavailable
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.agents import agent_of
from earthgrep_agents.v2.api import Checker, Meter, PlaceImages, ToolContext
from earthgrep_agents.v2.loop import run_message
from earthgrep_agents.v2.replay import replay_of, run_replay
from earthgrep_agents.v2.steps import StepRecorder

log = get_logger("agents")
RunMessage = Callable[[ToolContext, StepRecorder, str, list[Message]], Awaitable[FinalData]]
ERROR = {"code": "internal", "message": "The agent stopped with an error.", "retry_after_s": None, "details": {}}


class RedisSink:
    """EventSink on the job's Redis event list (earthgrep.jobs.append_event)."""

    def __init__(self, r: Redis, job_id: str) -> None:
        self.r, self.job_id = r, job_id

    async def emit(self, type: EventType, data: EventData) -> int:
        return await jobs.append_event(self.r, self.job_id, type.value, data.model_dump(mode="json"))


async def _end_job(r: Redis, job_id: str, status: str, detail: str | None = None) -> None:
    await jobs.set_status(r, job_id, status)
    await jobs.append_event(r, job_id, "status", {"phase": status, "detail": detail})


async def fail_job(r: Redis, job_id: str, code: str, message: str) -> str:
    await jobs.set_status(r, job_id, "running")
    await jobs.append_event(r, job_id, "error", ERROR | {"code": code, "message": message})
    await _end_job(r, job_id, "failed")
    return f"failed: {code}"


async def run_v2_job(
    r: Redis, job_id: str, meta: dict[str, Any], *, store: ChatStore, search: SearchV2, checker: Checker, meter: Meter,
    settings: AgentSettings, run_message: RunMessage, images: PlaceImages | None = None,
) -> str:  # fmt: skip
    agent = await store.message_for_job(job_id)
    msgs = await store.list_messages(agent.chat_id) if agent else []
    user = next((m for m in msgs if m.role == "user" and m.job_id == job_id), None)
    if agent is None or user is None:
        log.error("v2 job without its chat messages", extra={"job_id": job_id, "run_id": job_id})
        return await fail_job(r, job_id, "internal", "This message was not saved. Please send it again.")
    cap = api_budget(meta)  # an API key's message: its money left is a hard cap (earthgrep_api.agent_api)
    if cap is not None:
        settings = settings.model_copy(update={"message_budget_usd": min(settings.message_budget_usd, cap)})
    ctx = ToolContext(
        job_id=job_id, user_id=meta.get("user_id") or "", chat_id=agent.chat_id, message_id=agent.id, store=store,
        search=search, checker=checker, meter=meter, events=RedisSink(r, job_id), settings=settings, run_id=job_id,
        search_id=user.search_id, handles={s.handle: s.id for s in await store.list_searches(agent.chat_id)},
        images=images, agent=agent_of(meta.get("agent")),
    )  # fmt: skip
    if not meta.get("agent"):  # a job queued before agents existed, or by another route: the chat's own agent
        chat = await store.get_chat(agent.chat_id, ctx.user_id)
        ctx.agent = chat.agent if chat else ctx.agent
    steps = StepRecorder(ctx, cancel_check=lambda: jobs.cancel_requested(r, job_id))
    await jobs.set_status(r, job_id, "running")
    await jobs.append_event(r, job_id, "status", {"phase": "running", "detail": None})
    await store.update_message(agent.id, status=MessageStatus.running)
    log.info("v2 job started", extra={"job_id": job_id, "run_id": job_id, "message_id": str(agent.id)})
    final: FinalData | None = None
    error = ERROR
    capping = getattr(meter, "cap_message", None)
    if cap is not None and capping is not None:
        capping(agent.id, cap)
    try:
        final = await run_message(ctx, steps, user.text, [m for m in msgs if m.created_at < user.created_at])
    except Exception as e:
        if isinstance(e, LLMUnavailable):
            error = ERROR | {"code": "llm_unavailable", "message": "The AI service is not reachable. Try again later."}
        log.exception("v2 loop failed", extra={"job_id": job_id, "run_id": job_id, "error": repr(e)[:300]})
    if cap is not None and capping is not None:
        capping(agent.id, None)
    cancelled = await steps.poll_cancel()
    status = MessageStatus.failed if final is None else MessageStatus.cancelled if cancelled else MessageStatus.done
    fields: dict[str, Any] = {"status": status, "finished_at": utcnow(), "cost_usd": await meter.message_usd(agent.id)}
    if final is None:
        fields |= {"kind": FinalKind.error, "text": "Something went wrong. Please try again."}
    else:
        fields |= {"kind": FinalKind.cancelled if cancelled else final.kind, "text": final.text,
                   "reason_code": final.reason_code, "search_id": final.search_id or ctx.search_id}  # fmt: skip
    await store.update_message(agent.id, **fields)
    if final is None:
        await jobs.append_event(r, job_id, "error", error)
    await _end_job(r, job_id, status.value)
    log.info("v2 job ended", extra={"job_id": job_id, "run_id": job_id, "status": status.value,
                                    "usd": fields["cost_usd"], "steps": steps.seq})  # fmt: skip
    return f"{status.value} ${fields['cost_usd']:.3f} {steps.seq} steps"


def api_budget(meta: dict[str, Any]) -> float | None:
    """The `budget_usd` an API message's job carries (the key's money left), else None."""
    v = (meta.get("options") or {}).get("budget_usd")
    try:
        return None if v is None else max(0.0, float(v))
    except TypeError, ValueError:
        return None


# ---- worker wiring (earthgrep_agents.worker, AGENT_HARNESS=v2) ----------------------------------------------------


async def startup_v2(ctx: dict[str, Any], s: AgentSettings) -> None:
    """Chat store (Postgres at DATABASE_URL, else in memory), search, checker, meter and the loop for v2 jobs.
    EARTHGREP_FAKES=1: FakeSearch, FakeChecker and the scripted model behind the real Meter (set_polygon picks its
    fake OSM by itself). Otherwise the Meter on AnthropicLLM (both keys) and the Haiku checker."""
    if s.database_url:
        from earthgrep.chats_pg import PostgresChatStore

        ctx["chats"] = await PostgresChatStore.connect(s.database_url, min_size=0)
    else:
        from earthgrep.chats import InMemoryChatStore

        log.warning("no DATABASE_URL: v2 chats in memory (the API must share this process to see them)")
        ctx["chats"] = InMemoryChatStore()
    from earthgrep_agents.v2.meter import AnthropicMeter, Ledger

    ledger = ctx.get("ledger") or Ledger(s.database_url)
    budget = getattr(s, "message_budget_usd", None)
    if s.fakes:  # scripted model behind the real Meter: llm_calls rows reach Postgres offline too
        from earthgrep_agents.v2.fakes import FakeChecker, FakeChipSource, FakeSearch
        from earthgrep_agents.v2.scripted import ScriptedAnthropic

        r = ctx["redis"]

        async def store_chip(chip_id: str, data: bytes) -> None:  # GET /api/v1/chips/{id} serves them (/app2)
            await jobs.store_chip(r, chip_id, data)

        ctx["v2_search"], ctx["v2_checker"] = FakeSearch(), FakeChecker(chip_store=store_chip)
        ctx["v2_chips"] = FakeChipSource()
        ctx["v2_images"] = ctx["v2_checker"]
        ctx["v2_meter"] = AnthropicMeter(ScriptedAnthropic().messages, ledger, ctx["redis"], budget)
    else:
        from earthgrep_agents.backends import AnthropicLLM
        from earthgrep_agents.v2.checker import HaikuChecker, ToolsChipSource
        from earthgrep_agents.v2.search_client import HttpSearchV2

        ctx["v2_search"] = HttpSearchV2(s.search_url, s.search_internal_token, lr_timeout_s=s.lr_timeout_s)
        ctx["v2_meter"] = ctx["v2_checker"] = None
        ctx["v2_chips"] = ToolsChipSource()  # replays fetch images again without a model key
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY_FALLBACK"):
            llm = AnthropicLLM(ctx["redis"], s.inflight_limit, fallbacks=False)
            ctx["v2_meter"] = meter = AnthropicMeter(llm, ledger, ctx["redis"], budget)
            ctx["v2_checker"] = ctx["v2_images"] = HaikuChecker(meter, ToolsChipSource(), s)
    ctx["v2_loop"] = run_message
    ready = {k: ctx[f"v2_{k}"] is not None for k in ("checker", "meter")}
    log.info("agent worker ready", extra={"harness": "v2", "fakes": s.fakes, "jobs": s.worker_jobs, **ready})


async def run_job_v2(ctx: dict[str, Any], job_id: str, meta: dict[str, Any], s: AgentSettings) -> str:
    if of_job := replay_of(meta):  # "Show results again": no model, only the store and the images
        return await run_replay(ctx["redis"], job_id, of_job, store=ctx["chats"], chips=ctx.get("v2_chips"), settings=s)
    missing = [k for k in ("v2_loop", "v2_checker", "v2_meter") if ctx.get(k) is None]
    if missing:
        log.error("v2 agent incomplete", extra={"job_id": job_id, "run_id": job_id, "missing": missing})
        out = await fail_job(ctx["redis"], job_id, "llm_unavailable", "The new agent is not ready on this server yet.")
        await close_message(ctx["chats"], job_id, MessageStatus.failed, FinalKind.error)
        return out
    return await run_v2_job(
        ctx["redis"], job_id, meta, store=ctx["chats"], search=ctx["v2_search"], checker=ctx["v2_checker"],
        meter=ctx["v2_meter"], settings=s, run_message=ctx["v2_loop"], images=ctx.get("v2_images"),
    )  # fmt: skip


async def close_message(store: ChatStore, job_id: str, status: MessageStatus, kind: FinalKind) -> None:
    """The chat side of a job that ends without running (cancelled in the queue, agent not ready)."""
    if (agent := await store.message_for_job(job_id)) is not None:
        await store.update_message(agent.id, status=status, kind=kind, finished_at=utcnow())
