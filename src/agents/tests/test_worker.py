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
