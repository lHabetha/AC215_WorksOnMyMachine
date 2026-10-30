import fakeredis
import pytest

from earthgrep import jobs as store
from earthgrep_agents import worker
from earthgrep_agents.fakes import FakeSearch, FakeTools, ScriptedLLM


@pytest.fixture
async def ctx():
    r = fakeredis.FakeAsyncRedis()
    await store.create_job(r, job_id="j", session_id="s", conversation_id="c", client_msg_id="m", text="golf in Ohio")
    return {"redis": r, "llm": ScriptedLLM(), "tools": FakeTools(), "search": FakeSearch()}


async def test_run_job_runs_harness(ctx):
    out = await worker.run_job(ctx, "j")
    assert out.startswith("done")
    assert (await store.get_meta(ctx["redis"], "j"))["status"] == "done"


async def test_run_job_never_runs_twice(ctx):
    await store.set_status(ctx["redis"], "j", "running")
    assert (await worker.run_job(ctx, "j")).startswith("skipped")
    assert await worker.run_job(ctx, "missing") == "expired"


async def test_run_job_without_api_key_fails_cleanly(ctx):
    ctx["llm"] = None
    assert (await worker.run_job(ctx, "j")).startswith("failed")
    job = await store.get_job(ctx["redis"], "j")
    assert job["status"] == "failed"
    assert job["events"][-2]["data"]["code"] == "llm_unavailable"


async def test_startup_with_fakes(monkeypatch):
    monkeypatch.setattr(worker.SETTINGS, "__dict__", worker.SETTINGS.__dict__ | {"fakes": True}, raising=False)
    ctx = {"redis": fakeredis.FakeAsyncRedis()}
    await worker.startup(ctx)
    assert isinstance(ctx["llm"], ScriptedLLM)


async def test_busy_worker_hands_a_fresh_job_back_once(ctx):
    from arq import Retry

    ctx["running"] = 1
    ctx["job_try"] = 1
    with pytest.raises(Retry):
        await worker.run_job(ctx, "j")
    assert (await store.get_meta(ctx["redis"], "j"))["status"] == "queued"
    ctx["job_try"] = 2  # nobody else took it: run it here
    assert (await worker.run_job(ctx, "j")).startswith("done")
    assert ctx["running"] == 1


async def test_job_cancelled_in_the_queue_never_runs(ctx):
    assert await store.request_cancel(ctx["redis"], "j")
    assert await worker.run_job(ctx, "j") == "cancelled"
    job = await store.get_job(ctx["redis"], "j")
    assert job["status"] == "cancelled"
    assert job["events"][-1]["data"]["phase"] == "cancelled"
    assert (await worker.run_job(ctx, "j")).startswith("skipped")


async def test_worker_drains_on_sigterm_and_outlives_compose():
    assert worker.WorkerSettings.job_completion_wait == worker.SETTINGS.drain_s == 300
    assert worker.WorkerSettings.on_shutdown is worker.shutdown


async def test_heartbeat_claim_and_clean_shutdown(ctx, monkeypatch):
    import asyncio

    r = ctx["redis"]
    ctx["worker_id"] = "vm-1-abcd1234"
    await store.worker_heartbeat(r, ctx["worker_id"])
    ctx["heartbeat"] = asyncio.create_task(asyncio.sleep(3600))
    assert (await worker.run_job(ctx, "j")).startswith("done")
    assert (await r.hget(store.job_key("j"), "worker")) == b"vm-1-abcd1234"
    await worker.shutdown(ctx)
    assert not await r.exists(store.worker_key("vm-1-abcd1234"))
    await asyncio.sleep(0)
    assert ctx["heartbeat"].cancelled()


async def test_cancelled_job_is_failed_not_orphaned(ctx, monkeypatch):
    import asyncio

    failed_msgs = []

    async def fail_msg(dsn, job_id, kind="error"):
        failed_msgs.append(job_id)
        return True

    monkeypatch.setattr("earthgrep.db.fail_job_message", fail_msg)
    monkeypatch.setattr(worker, "SETTINGS", worker.SETTINGS.model_copy(update={"database_url": "postgresql://x"}))
    started = asyncio.Event()

    async def slow(ctx_, job_id, meta):
        await store.set_status(ctx_["redis"], job_id, "running")
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(worker, "_run", slow)
    task = asyncio.create_task(worker.run_job(ctx, "j"))
    await started.wait()
    task.cancel()  # what arq does after the drain wait
    with pytest.raises(asyncio.CancelledError):
        await task
    job = await store.get_job(ctx["redis"], "j")
    assert job["status"] == "failed"
    assert job["events"][-2]["data"]["message"].startswith("worker stopped: the server restarted")
    assert job["events"][-1]["data"]["phase"] == "failed"
    assert failed_msgs == ["j"]
    assert await worker.fail_unfinished(ctx["redis"], "j") is False  # already ended: untouched
