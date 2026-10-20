"""arq worker: takes `run_job(job_id)` from the Redis queue `earthgrep:jobs` and runs the harness, AGENT_WORKER_JOBS
(default 4) jobs at a time. One process per App VM (compose service `agents`); more VMs = more workers.

    python -m earthgrep_agents            # run the worker
    python -m earthgrep_agents --check    # exit 0 if this worker's health key in Redis is fresh (compose healthcheck)
"""

import os
from typing import Any

from arq.connections import RedisSettings

from earthgrep import jobs as store
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import AnthropicLLM, EarthgrepTools, HttpSearch
from earthgrep_agents.harness import Harness
from earthgrep_agents.settings import AgentSettings

log = get_logger("agents")
SETTINGS = AgentSettings()


async def startup(ctx: dict[str, Any]) -> None:
    s = SETTINGS
    redis = ctx["redis"]
    if s.fakes:
        from earthgrep_agents.fakes import FakeSearch, FakeTools, ScriptedLLM

        ctx["llm"], ctx["tools"], ctx["search"] = ScriptedLLM(s.vision_model), FakeTools(), FakeSearch()
        log.warning("agent worker running with FAKES (scripted LLM, fake tools, fake search)")
        return
    ctx["llm"] = (
        AnthropicLLM(redis, s.inflight_limit, fallbacks=s.agent_fallbacks == "default")
        if os.environ.get("ANTHROPIC_API_KEY")
        else None
    )
    try:
        ctx["tools"] = EarthgrepTools()
    except ImportError as e:
        log.error("earthgrep_tools not installed", extra={"error": repr(e)})
        ctx["tools"] = None
    ctx["search"] = HttpSearch(s.search_url, s.search_internal_token, s.layer)
    log.info(
        "agent worker ready",
        extra={"model": s.agent_model, "vision": s.vision_model, "llm": ctx["llm"] is not None, "jobs": s.worker_jobs},
    )


async def run_job(ctx: dict[str, Any], job_id: str) -> str:
    redis = ctx["redis"]
    meta = await store.get_meta(redis, job_id)
    if meta is None:
        return "expired"
    if meta["status"] != "queued":
        return f"skipped ({meta['status']})"  # never run a job twice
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
    h = Harness(job_id, meta, llm=ctx["llm"], tools=ctx["tools"], search=ctx["search"], redis=redis, settings=SETTINGS)
    row = await h.run()
    return f"{row['status']} ${row['cost_usd']:.3f} {row['timings']['total_ms']} ms"


class WorkerSettings:
    functions = [run_job]  # noqa: RUF012 (arq reads class attributes)
    queue_name = store.QUEUE_NAME
    redis_settings = RedisSettings.from_dsn(SETTINGS.redis_url)
    max_jobs = SETTINGS.worker_jobs
    # Take one job per poll (every 0.5 s), so jobs queued together spread over the App VMs instead of all landing on
    # the worker that polled first (each VM also has its own imagery rate limit, which is per IP).
    queue_read_limit = 1
    job_timeout = int(SETTINGS.timeout_s + 90)  # the harness stops itself at timeout_s; this is the hard backstop
    max_tries = 1  # a job costs money: never retry it automatically
    keep_result = 3600
    health_check_interval = 20
    on_startup = startup
