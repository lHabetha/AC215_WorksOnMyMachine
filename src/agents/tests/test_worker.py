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
