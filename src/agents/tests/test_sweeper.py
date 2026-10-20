from datetime import UTC, datetime, timedelta

import fakeredis

from earthgrep import jobs as store
from earthgrep_agents import sweeper
from earthgrep_agents.worker import WorkerSettings


async def job(r, job_id, status, minutes_ago):
    await store.create_job(
        r, job_id=job_id, session_id="s1", conversation_id="c1", client_msg_id=job_id, text=f"query {job_id}"
    )
    await store.append_event(r, job_id, "plan", {"concept": "golf_course"})
    at = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    await r.hset(store.job_key(job_id), mapping={"status": status, "updated_at": at})
    return at


async def test_sweep_fails_only_stale_running_jobs(monkeypatch):
    r = fakeredis.FakeAsyncRedis()
    await job(r, "dead", "running", 11)
    await job(r, "alive", "running", 2)
    await job(r, "old-but-done", "done", 60)
    await job(r, "queued", "queued", 60)
    rows = []

    async def insert(dsn, row):
        rows.append((dsn, row))

    monkeypatch.setattr("earthgrep.db.insert_query_run", insert)
    failed = await sweeper.sweep_stale_jobs(r, "postgresql://x", version="abc1234")
    assert failed == ["dead"]
    j = await store.get_job(r, "dead")
    assert j["status"] == "failed"
    assert [e["type"] for e in j["events"]][-2:] == ["error", "status"]
    assert j["events"][-2]["data"] == {
        "code": "internal",
        "message": "worker stopped",
        "retry_after_s": None,
        "details": {},
    }
    assert j["events"][-1]["data"]["phase"] == "failed"
    for other, status in (("alive", "running"), ("old-but-done", "done"), ("queued", "queued")):
        assert (await store.get_meta(r, other))["status"] == status
    ((dsn, row),) = rows
    assert dsn == "postgresql://x"
    assert row["job_id"] == "dead"
    assert row["status"] == "failed"
    assert row["error"]["code"] == "internal"
    assert row["text"] == "query dead"
    assert row["plan"] == {"concept": "golf_course"}
    assert row["code_version"] == "abc1234"
    assert len(row["events"]) == 4  # queued, plan, error, failed
    # a second sweep finds nothing
    assert await sweeper.sweep_stale_jobs(r, "postgresql://x") == []
    assert len(rows) == 1


async def test_claim_is_a_compare_and_set():
    r = fakeredis.FakeAsyncRedis()
    at = await job(r, "j", "running", 30)
    await store.append_event(r, "j", "status", {"phase": "verifying"})  # the worker woke up: updated_at moved
    assert not await store.fail_if_unchanged(r, "j", at)
    assert (await store.get_meta(r, "j"))["status"] == "running"
    now = (await store.get_meta(r, "j"))["updated_at"]
    assert await store.fail_if_unchanged(r, "j", now)
    assert not await store.fail_if_unchanged(r, "j", now)  # already failed: a second sweeper gets nothing


async def test_sweep_without_database_still_fails_the_job():
    r = fakeredis.FakeAsyncRedis()
    await job(r, "dead", "running", 15)
    assert await sweeper.sweep_stale_jobs(r, None) == ["dead"]


def test_sweep_is_a_worker_cron_job():
    (c,) = WorkerSettings.cron_jobs
    assert c.name.endswith("sweep")
    assert c.unique
