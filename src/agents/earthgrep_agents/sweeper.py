"""Fail jobs whose worker died: `running` and claimed by a worker whose Redis heartbeat expired (a restart or a crash:
caught within about a minute), or `running` with no new event for STALE_AFTER_S (10 min; jobs claimed by older code).

A job runs at most once (worker.run_job), so when its worker process or VM dies mid-job nothing ever finishes it and
the browser keeps polling a job that says "running". A running job writes an event every few seconds and arq kills
it after timeout_s + 90 s (510 s with the default AGENT_TIMEOUT_S = 420), so 10 minutes of silence means nobody is
working on it. The sweep runs as an arq cron job on every worker, once a minute (arq's `unique` cron: one worker per
minute); the claim itself is a compare-and-set in Redis (earthgrep.jobs.fail_if_unchanged), so two sweeps can never
fail the same job twice.

A swept job gets the events a failed job always ends with (`error` with code `internal`, message "worker stopped",
then `status: failed`) and a `query_runs` row with what Redis still knows (text, ids, events); its v2 chat message
(if any) is marked failed. Each sweep also fills the cost of finished chat messages from the llm_calls ledger
(`fill_costs`), since ledger rows may arrive after the message finished."""

import contextlib
from typing import Any

from redis.asyncio import Redis

from earthgrep import jobs as store
from earthgrep.runlog import get_logger

log = get_logger("agents")
STALE_AFTER_S = 600.0
ERROR = {"code": "internal", "message": "worker stopped", "retry_after_s": None, "details": {}}


async def sweep_stale_jobs(
    r: Redis, database_url: str | None, version: str = "dev", stale_after_s: float = STALE_AFTER_S
) -> list[str]:
    """Fail every stale running job; returns their ids."""
    failed = []
    found = dict(await store.stale_running_jobs(r, stale_after_s))
    found.update(await store.orphaned_running_jobs(r))
    for job_id, updated_at in found.items():
        if not await store.fail_if_unchanged(r, job_id, updated_at):
            continue  # it moved on, or another sweep got it
        await store.append_event(r, job_id, "error", ERROR)
        await store.append_event(r, job_id, "status", {"phase": "failed", "detail": "worker stopped"})
        failed.append(job_id)
        log.warning("stale job failed", extra={"job_id": job_id, "last_update": updated_at})
        if database_url:
            try:
                from earthgrep.db import insert_query_run

                await insert_query_run(database_url, await _row(r, job_id, version))
            except Exception as e:  # the job is failed either way; the log row is best effort
                log.error("query_runs insert failed", extra={"job_id": job_id, "error": repr(e)[:300]})
            try:
                from earthgrep.db import fail_job_message

                await fail_job_message(database_url, job_id)
            except Exception as e:
                log.error("chat message not failed", extra={"job_id": job_id, "error": repr(e)[:300]})
    return failed


async def fill_costs(database_url: str | None) -> int:
    """Cost of finished chat messages from the ledger (best effort); returns how many messages changed."""
    if not database_url:
        return 0
    try:
        from earthgrep.db import fill_message_costs

        n = await fill_message_costs(database_url)
    except Exception as e:
        log.error("message costs not filled", extra={"error": repr(e)[:300]})
        return 0
    if n:
        log.info("message costs filled from ledger", extra={"messages": n})
    return n


async def _row(r: Redis, job_id: str, version: str) -> dict[str, Any]:
    job = await store.get_job(r, job_id) or {}
    events = job.get("events", [])
    plan = None
    with contextlib.suppress(StopIteration):
        plan = next(e["data"] for e in events if e.get("type") == "plan")
    return {
        "job_id": job_id,
        "session_id": job.get("session_id") or "",
        "user_id": job.get("user_id") or None,
        "conversation_id": job.get("conversation_id"),
        "client_msg_id": job.get("client_msg_id"),
        "text": job.get("text") or "",
        "status": "failed",
        "error": ERROR,
        "plan": plan,
        "events": events,
        "timings": {"worker": None, "swept": True},
        "code_version": version,  # the sweeping worker's, not the dead one's
        "created_at": job.get("created_at") or store.now_iso(),
    }
