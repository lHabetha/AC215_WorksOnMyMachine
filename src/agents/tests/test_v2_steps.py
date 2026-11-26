"""P15: the step recorder (agent_steps rows, events, cancel) and the v2 job lifecycle (chat message, job status)."""

import json
from datetime import timedelta
from types import SimpleNamespace

import fakeredis
import pytest

from earthgrep import jobs
from earthgrep.agent_schemas import (
    EventType,
    FinalData,
    FinalKind,
    Gate,
    Message,
    MessageStatus,
    StepKind,
    ToolStatus,
    new_id,
)
from earthgrep.chats import InMemoryChatStore, utcnow
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2 import job as v2job
from earthgrep_agents.v2.api import GateVerdict, ToolResult
from earthgrep_agents.v2.fakes import FakeChecker, FakeMeter, FakeSearch, make_context
from earthgrep_agents.v2.meter import AnthropicMeter
from earthgrep_agents.v2.schemas import ToolIn, ToolOut
from earthgrep_agents.v2.steps import StepRecorder

SETTINGS = AgentSettings(_env_file=None)


class EchoIn(ToolIn):
    x: int


class EchoOut(ToolOut):
    x: int = 0


class Echo:
    """A tool that checks its own row exists while it runs, and opens a search."""

    name, input_model, output_model = "echo", EchoIn, EchoOut

    def __init__(self, fail: bool = False) -> None:
        self.fail, self.seen = fail, None

    async def run(self, ctx, inp):
        self.seen = await ctx.store.get_step(ctx.step_id)
        if self.fail:
            raise RuntimeError("boom")
        s = await ctx.store.open_search(ctx.chat_id, "Golf")
        out = EchoOut(status=ToolStatus.ok, next="go on", budget=await ctx.budget(), x=inp.x)
        full = {"x": inp.x, "big": list(range(50))}
        return ToolResult(output=out, summary=f"echo {inp.x}", full=full, search_id=s.id)


async def test_run_tool_writes_full_row_and_events():
    ctx = await make_context()
    rec, tool = StepRecorder(ctx), Echo()
    res = await rec.run_tool(tool, EchoIn(x=7), "call_1")
    assert (tool.seen.output, tool.seen.kind) == (None, StepKind.tool_call)  # the row existed while the tool ran
    assert ctx.step_id is None
    (step,) = await ctx.store.steps_for_message(ctx.message_id)
    assert (step.seq, step.name, step.input, step.status) == (1, "echo", {"x": 7}, ToolStatus.ok)
    assert step.output == {"x": 7, "big": list(range(50))}  # the FULL output
    assert (step.summary, step.search_id, step.user_id) == ("echo 7", res.search_id, "u-test")
    assert step.ms is not None
    assert ctx.search_id == res.search_id
    (start,), (end,) = ctx.events.of(EventType.tool_start), ctx.events.of(EventType.tool_end)
    assert (start.call_id, start.step_id, end.step_id, end.next) == ("call_1", step.id, step.id, "go on")


async def test_failing_tool_is_recorded_and_raised():
    ctx = await make_context()
    rec = StepRecorder(ctx)
    with pytest.raises(RuntimeError):
        await rec.run_tool(Echo(fail=True), EchoIn(x=1), "c")
    (step,) = await ctx.store.steps_for_message(ctx.message_id)
    assert step.status is ToolStatus.error
    assert "boom" in step.output["error"]
    assert ctx.events.of(EventType.tool_end)[0].status is ToolStatus.error
    assert ctx.step_id is None


async def test_model_gate_server_steps_and_cancel():
    ctx = await make_context()
    pressed = {"v": False}

    async def check():
        return pressed["v"]

    rec = StepRecorder(ctx, cancel_check=check)
    m = await rec.model_call("claude-x", {"turn": 1})
    await m.done({"stop_reason": "tool_use"}, "1 tool call")
    assert (m.step.output, m.step.summary) == ({"stop_reason": "tool_use"}, "1 tool call")
    v = GateVerdict(gate=Gate.G2, refuse=True, message="needs 3 examples", next="find_examples first")
    await rec.gate(v, "search", "call_9")
    assert not ctx.cancel.is_set()
    pressed["v"] = True
    await rec.run_tool(Echo(), EchoIn(x=2), "c")  # the step in progress still runs
    assert ctx.cancel.is_set()
    steps = await ctx.store.steps_for_message(ctx.message_id)
    assert [s.kind for s in steps] == [StepKind.model_call, StepKind.gate, StepKind.tool_call]
    assert (steps[1].name, steps[1].status, steps[1].input["tool"]) == ("G2", ToolStatus.refused, "search")


# ---- job lifecycle ---------------------------------------------------------------------------------------------------


async def turn(r, store, job_id="j1", user_id="u1"):
    """What POST /jobs writes: the job in Redis and the chat turn in the store."""
    await jobs.create_job(r, job_id=job_id, session_id="s", conversation_id="c", client_msg_id="m", text="golf",
                          user_id=user_id)  # fmt: skip
    chat = await store.create_chat(user_id, title="golf")
    t = utcnow()
    await store.add_message(Message(id=new_id(), chat_id=chat.id, role="user", text="old", created_at=t))
    user = Message(id=new_id(), chat_id=chat.id, role="user", text="golf", job_id=job_id,
                   created_at=t + timedelta(seconds=1))  # fmt: skip
    agent = Message(id=new_id(), chat_id=chat.id, role="agent", job_id=job_id, status=MessageStatus.queued,
                    created_at=t + timedelta(seconds=2))  # fmt: skip
    await store.add_message(user)
    await store.add_message(agent)
    return agent


async def run(r, store, loop, job_id="j1", meter=None):
    meta = await jobs.get_meta(r, job_id)
    fakes = {"search": FakeSearch(), "checker": FakeChecker(), "meter": meter or FakeMeter()}
    return await v2job.run_v2_job(r, job_id, meta, store=store, run_message=loop, settings=SETTINGS, **fakes)


async def test_job_runs_the_loop_and_finishes_the_message():
    r, store, meter = fakeredis.FakeAsyncRedis(), InMemoryChatStore(), FakeMeter(usd_per_call=0.25)
    agent = await turn(r, store)
    seen = {}

    async def loop(ctx, steps, text, history):
        seen.update(text=text, history=[m.text for m in history], status=(await store.message_for_job("j1")).status)
        await steps.run_tool(Echo(), EchoIn(x=1), "c1")
        await meter.create(ctx.call("agent"))
        return FinalData(kind=FinalKind.results, text="Found 40 golf courses.")

    assert (await run(r, store, loop, meter=meter)).startswith("done")
    assert seen == {"text": "golf", "history": ["old"], "status": MessageStatus.running}
    m = await store.message_for_job("j1")
    assert (m.status, m.kind, m.cost_usd) == (MessageStatus.done, FinalKind.results, 0.25)
    assert m.text == "Found 40 golf courses."
    assert None not in (m.finished_at, m.search_id)  # search_id: the search the turn worked on
    job = await jobs.get_job(r, "j1")
    assert job["status"] == "done"
    assert [e["type"] for e in job["events"]] == ["status", "status", "tool_start", "tool_end", "status"]
    assert len(await store.steps_for_message(agent.id)) == 1


async def test_api_message_runs_under_the_keys_money_left():
    """An API key's job carries budget_usd: the message budget shrinks to it and the meter caps the message."""
    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    agent = await turn(r, store)
    await r.hset(jobs.job_key("j1"), "options", json.dumps({"agent": "default", "budget_usd": 0.3}))  # ty: ignore[invalid-await]
    caps = []

    class CappedMeter(FakeMeter):
        def cap_message(self, message_id, usd):
            caps.append((message_id, usd))

    seen = {}

    async def loop(ctx, steps, text, history):
        seen["budget"] = ctx.settings.message_budget_usd
        return FinalData(kind=FinalKind.reply, text="ok")

    assert (await run(r, store, loop, meter=CappedMeter())).startswith("done")
    assert seen["budget"] == 0.3
    assert caps == [(agent.id, 0.3), (agent.id, None)]
    assert SETTINGS.message_budget_usd > 0.3  # the worker's own settings are untouched
    assert v2job.api_budget({"options": {}}) is None
    assert v2job.api_budget({"options": {"budget_usd": "x"}}) is None


async def test_stop_pressed_ends_cancelled():
    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    await turn(r, store)

    async def loop(ctx, steps, text, history):
        await jobs.request_cancel(r, "j1")
        await steps.run_tool(Echo(), EchoIn(x=1), "c1")
        assert ctx.cancel.is_set()
        return FinalData(kind=FinalKind.results, text="Stopped early.")

    assert (await run(r, store, loop)).startswith("cancelled")
    m = await store.message_for_job("j1")
    assert (m.status, m.kind) == (MessageStatus.cancelled, FinalKind.cancelled)
    assert (await jobs.get_meta(r, "j1"))["status"] == "cancelled"


async def test_loop_error_fails_job_and_message():
    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    await turn(r, store)

    async def loop(ctx, steps, text, history):
        raise ValueError("bad")

    assert (await run(r, store, loop)).startswith("failed")
    m = await store.message_for_job("j1")
    assert (m.status, m.kind) == (MessageStatus.failed, FinalKind.error)
    job = await jobs.get_job(r, "j1")
    assert (job["status"], job["events"][-2]["type"]) == ("failed", "error")


async def never(ctx, steps, text, history):
    raise AssertionError("the loop must not run")


async def test_job_without_chat_messages_fails_cleanly():
    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    await jobs.create_job(r, job_id="j2", session_id="s", conversation_id="c", client_msg_id="m", text="t")
    assert await run(r, store, never, job_id="j2") == "failed: internal"
    assert (await jobs.get_meta(r, "j2"))["status"] == "failed"


async def test_worker_wiring_with_fakes_and_without_loop():
    r = fakeredis.FakeAsyncRedis()
    s = SimpleNamespace(database_url=None, fakes=True, worker_jobs=4, search_url="http://x", search_internal_token=None)
    ctx = {"redis": r}
    await v2job.startup_v2(ctx, s)
    assert (type(ctx["v2_search"]), type(ctx["v2_meter"])) == (FakeSearch, AnthropicMeter)
    await turn(r, ctx["chats"])
    ctx["v2_loop"] = None  # the loop is not merged: fail cleanly, chat message included
    assert await v2job.run_job_v2(ctx, "j1", await jobs.get_meta(r, "j1"), s) == "failed: llm_unavailable"
    assert (await ctx["chats"].message_for_job("j1")).status is MessageStatus.failed

    await turn(r, ctx["chats"], job_id="j3")
    await v2job.close_message(ctx["chats"], "j3", MessageStatus.cancelled, FinalKind.cancelled)
    assert (await ctx["chats"].message_for_job("j3")).kind is FinalKind.cancelled
