"""arq worker: takes `run_job(job_id)` from the Redis queue `earthgrep:jobs` and runs the harness, AGENT_WORKER_JOBS
(default 4) jobs at a time. One process per App VM (compose service `agents`); more VMs = more workers.

    python -m earthgrep_agents            # run the worker
    python -m earthgrep_agents --check    # exit 0 if this worker's health key in Redis is fresh (compose healthcheck)
"""

import asyncio
import contextlib
import os
import uuid
from typing import Any

from arq import Retry, cron
from arq.connections import RedisSettings

from earthgrep import jobs as store
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import AnthropicLLM, EarthgrepTools, HttpSearch
from earthgrep_agents.harness import Harness
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.sweeper import fill_costs, sweep_stale_jobs
from earthgrep_agents.v2.meter import AnthropicMeter, Ledger, MeteredLLM

log = get_logger("agents")
SETTINGS = AgentSettings()


HEARTBEAT_S = 15
RESTART_ERROR = {
    "code": "internal",
    "message": "worker stopped: the server restarted while this message ran; send it again",
    "retry_after_s": None,
    "details": {},
}


async def _heartbeat(redis: Any, worker_id: str) -> None:
    while True:
        with contextlib.suppress(Exception):  # Redis blips: the next beat retries; 3 misses mark this worker gone
            await store.worker_heartbeat(redis, worker_id)
        await asyncio.sleep(HEARTBEAT_S)


async def startup(ctx: dict[str, Any]) -> None:
    s = SETTINGS
    redis = ctx["redis"]
    # One id per worker process: a restarted container gets a new one, so jobs the old process claimed are orphaned
    # once its heartbeat expires (or at once after a clean shutdown) and the sweep fails them (sweeper.py).
    ctx["worker_id"] = f"{s.worker_name}-{uuid.uuid4().hex[:8]}"
    await store.worker_heartbeat(redis, ctx["worker_id"])
    ctx["heartbeat"] = asyncio.create_task(_heartbeat(redis, ctx["worker_id"]))
    ctx["ledger"] = Ledger(s.database_url, s.ledger_spool_dir)  # llm_calls rows (P14)
    ctx["meter"] = None
    if s.agent_harness == "v2":
        from earthgrep_agents.v2.job import startup_v2

        return await startup_v2(ctx, s)
    if s.fakes:
        from earthgrep_agents.fakes import FakeSearch, FakeTools, ScriptedLLM

        ctx["llm"], ctx["tools"], ctx["search"] = ScriptedLLM(s.vision_model), FakeTools(), FakeSearch()
        log.warning("agent worker running with FAKES (scripted LLM, fake tools, fake search)")
        return
    ctx["llm"] = (
        AnthropicLLM(redis, s.inflight_limit, fallbacks=s.agent_fallbacks == "default")
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY_FALLBACK")
        else None
    )
    if ctx["llm"] is not None:  # the only Anthropic client: every call books a ledger row
        ctx["meter"] = AnthropicMeter(ctx["llm"], ctx["ledger"], redis, s.message_budget_usd)
    try:
        ctx["tools"] = EarthgrepTools()
    except ImportError as e:
        log.error("earthgrep_tools not installed", extra={"error": repr(e)})
        ctx["tools"] = None
    ctx["search"] = HttpSearch(s.search_url, s.search_internal_token, s.layer)
    log.info(
        "agent worker ready",
        extra={
            "harness": "ms2",
            "model": s.agent_model,
            "vision": s.vision_model,
            "llm": ctx["llm"] is not None,
            "jobs": s.worker_jobs,
        },
    )


PREFER_IDLE_DEFER_S = 1.5


async def run_job(ctx: dict[str, Any], job_id: str) -> str:
    redis = ctx["redis"]
    meta = await store.get_meta(redis, job_id)
    if meta is None:
        return "expired"
    if meta["status"] != "queued":
        return f"skipped ({meta['status']})"  # never run a job twice
    if meta.get("cancel_requested"):  # Stop pressed while it waited in the queue
        await store.set_status(redis, job_id, "cancelled")
        await store.append_event(redis, job_id, "status", {"phase": "cancelled", "detail": None})
        if ctx.get("chats") is not None:
            from earthgrep.agent_schemas import FinalKind, MessageStatus
            from earthgrep_agents.v2.job import close_message

            await close_message(ctx["chats"], job_id, MessageStatus.cancelled, FinalKind.cancelled)
        log.info("job cancelled before start", extra={"job_id": job_id})
        return "cancelled"
    # Prefer an idle worker: every worker polls the same queue and the first to poll takes every job it sees, so
    # jobs sent together all landed on one VM. A busy worker hands a job back once (arq Retry), so an idle worker on
    # another VM gets it; if none takes it, the busy worker runs it on the next try. (Each VM also has its own
    # imagery rate limit, which is per IP.)
    if ctx.get("running", 0) > 0 and ctx.get("job_try", 1) == 1:
        raise Retry(defer=PREFER_IDLE_DEFER_S)
    ctx["running"] = ctx.get("running", 0) + 1
    if ctx.get("worker_id"):
        await store.claim_job(redis, job_id, ctx["worker_id"])
    try:
        return await _run(ctx, job_id, meta)
    except asyncio.CancelledError:  # shutdown after the drain wait (or arq's job timeout): fail it, don't orphan it
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(fail_unfinished(redis, job_id)), 10)
        raise
    finally:
        ctx["running"] -= 1


async def fail_unfinished(redis: Any, job_id: str) -> bool:
    """Fail a job this worker could not finish: status failed, the error and failed-status events, and its v2 chat
    message failed. False if it had already ended."""
    meta = await store.get_meta(redis, job_id)
    if meta is None or meta["status"] in store.TERMINAL:
        return False
    await store.set_status(redis, job_id, "failed")
    await store.append_event(redis, job_id, "error", RESTART_ERROR)
    await store.append_event(redis, job_id, "status", {"phase": "failed", "detail": "worker stopped"})
    if SETTINGS.database_url:
        from earthgrep.db import fail_job_message

        await fail_job_message(SETTINGS.database_url, job_id)
    log.warning("job failed at worker shutdown", extra={"job_id": job_id})
    return True


async def shutdown(ctx: dict[str, Any]) -> None:
    """After the drain: stop the heartbeat and drop this worker's key, so anything left counts as orphaned at once."""
    task = ctx.get("heartbeat")
    if task is not None:
        task.cancel()
    if ctx.get("worker_id"):
        with contextlib.suppress(Exception):
            await store.worker_gone(ctx["redis"], ctx["worker_id"])


async def _run(ctx: dict[str, Any], job_id: str, meta: dict[str, Any]) -> str:
    redis = ctx["redis"]
    if SETTINGS.agent_harness == "v2":
        from earthgrep_agents.v2.job import run_job_v2

        return await run_job_v2(ctx, job_id, meta, SETTINGS)
    missing = [k for k in ("llm", "tools") if ctx.get(k) is None]
    if missing:
        await store.set_status(redis, job_id, "running")
        code = "llm_unavailable"
        msg = "The AI agent is not configured on this server yet." if "llm" in missing else "Agent tools missing."
        await store.append_event(
            redis, job_id, "error", {"code": code, "message": msg, "retry_after_s": None, "details": {}}
        )
        await store.append_event(redis, job_id, "status", {"phase": "failed", "detail": None})
        await store.set_status(redis, job_id, "failed")
        return "failed: " + ", ".join(missing)
    llm = ctx["llm"]
    if ctx.get("meter") is not None:
        vision = (SETTINGS.vision_model, SETTINGS.vision_fallback_model)
        llm = MeteredLLM(ctx["meter"], job_id, meta.get("user_id") or "", vision)
    h = Harness(job_id, meta, llm=llm, tools=ctx["tools"], search=ctx["search"], redis=redis, settings=SETTINGS)
    row = await h.run()
    return f"{row['status']} ${row['cost_usd']:.3f} {row['timings']['total_ms']} ms"


async def sweep(ctx: dict[str, Any]) -> str:
    """Cron, every minute: fail jobs a dead worker left `running`; message costs from the ledger (sweeper.py)."""
    failed = await sweep_stale_jobs(ctx["redis"], SETTINGS.database_url, SETTINGS.version)
    spooled = await ctx["ledger"].drain() if ctx.get("ledger") is not None else 0  # rows Postgres missed
    costs = await fill_costs(SETTINGS.database_url)
    return f"swept {len(failed)}, ledger spool {spooled}, costs {costs}"


class WorkerSettings:
    functions = [run_job]  # noqa: RUF012 (arq reads class attributes)
    cron_jobs = [cron(sweep, second=0, unique=True, timeout=50)]  # noqa: RUF012
    queue_name = store.QUEUE_NAME
    redis_settings = RedisSettings.from_dsn(SETTINGS.redis_url)
    max_jobs = SETTINGS.worker_jobs
    # the harness stops itself at timeout_s (v2: message_wall_s, 20 min); this is the hard backstop
    job_timeout = int((SETTINGS.message_wall_s if SETTINGS.agent_harness == "v2" else SETTINGS.timeout_s) + 90)
    # A job runs at most once (run_job skips anything not "queued"); the extra tries only serve prefer_idle_worker.
    max_tries = 3
    keep_result = 3600
    health_check_interval = 20
    on_startup = startup
    on_shutdown = shutdown
    # SIGTERM (compose stop on deploy): take no new job, wait up to drain_s for running ones, then cancel them
    # (run_job fails them cleanly). compose's stop_grace_period for `agents` is longer (infra/compose/aws-app.yml).
    job_completion_wait = SETTINGS.drain_s
