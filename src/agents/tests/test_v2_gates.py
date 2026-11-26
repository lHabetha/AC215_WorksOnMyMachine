"""Gates G1-G7 (P29): refusals, warnings, the G7 phase and refusals as the tool's own output."""

import time
from datetime import UTC, datetime, timedelta

from earthgrep.agent_schemas import Gate, LlmPurpose, Message, SearchType, Step, StepKind, ToolStatus, new_id
from earthgrep_agents.v2 import gates as g
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import FakeMeter, make_context
from earthgrep_agents.v2.schemas import (
    FindExamplesIn,
    FindFeedbackIn,
    SearchIn,
    SearchOut,
    SetScopeIn,
    ShowIn,
    ToolIn,
)
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search

INITIAL = SearchIn(search_id="s1", type=SearchType.initial)
REFINE = SearchIn(search_id="s1", type=SearchType.refine)
EXAMPLES = FindExamplesIn(search_id="s1", source="osm")


async def _gate(ctx: ToolContext, tool: str, inp: ToolIn) -> Gate | None:
    refused, _ = await g.run_gates(ctx, tool, inp)
    return refused.gate if refused else None


async def _warnings(ctx: ToolContext, tool: str, inp: ToolIn) -> list[Gate]:
    refused, warns = await g.run_gates(ctx, tool, inp)
    assert refused is None
    return [w.gate for w in warns]


async def _step(ctx: ToolContext, name: str, output: dict | None = None) -> None:
    await ctx.store.add_step(
        Step(id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=ctx.search_id,
             seq=len(ctx.store.steps) + 1, kind=StepKind.tool_call, name=name, output=output,  # type: ignore[attr-defined]
             status=ToolStatus.ok, started_at=datetime.now(UTC))
    )  # fmt: skip


async def test_g1_new_chat_and_scope() -> None:
    assert [x.gate for x in g.default_gates()] == [Gate.G7, Gate.G8, Gate.G1, Gate.G5, Gate.G2, Gate.G4, Gate.G6]
    ctx = await make_context()
    assert await _gate(ctx, "set_scope", SetScopeIn.model_construct(search_id="new")) is None
    assert await _gate(ctx, "set_scope", SetScopeIn.model_construct(search_id="s1")) is Gate.G1
    assert await _gate(ctx, "find_examples", EXAMPLES) is Gate.G1
    assert await _gate(ctx, "web_search", EXAMPLES) is None  # server tools are never gated
    await ctx.store.open_search(ctx.chat_id, "bare")
    assert await _gate(ctx, "find_examples", EXAMPLES) is Gate.G1  # no scope yet
    assert await _gate(ctx, "set_polygon", EXAMPLES) is None
    ctx2 = await make_context()
    await seed_search(ctx2, possible=False)
    refused, _ = await g.run_gates(ctx2, "show", ShowIn(search_id="s1"))
    assert refused is not None
    assert refused.gate is Gate.G1
    assert "not possible" in refused.message


async def test_g2_g3_examples_and_positives() -> None:
    ctx = await make_context()
    await seed_search(ctx, examples=2)
    assert await _gate(ctx, "search", INITIAL) is Gate.G2
    assert await _gate(ctx, "search", REFINE) is Gate.G3
    ctx = await make_context()
    await seed_search(ctx)
    assert await _warnings(ctx, "search", INITIAL) == []
    assert await _warnings(ctx, "search", REFINE) == [Gate.G3]  # thin negatives: runs, warns


async def test_g4_identical_round_and_refusal_output() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    await SearchTool().run(ctx, INITIAL)
    refused, _ = await g.run_gates(ctx, "search", INITIAL)
    assert refused is not None
    assert refused.gate is Gate.G4
    res = await g.refusal_result(ctx, "search", INITIAL, refused)
    assert isinstance(res.output, SearchOut)
    assert (res.output.status, res.output.gate, res.output.search_id) == (ToolStatus.refused, Gate.G4, "s1")


async def test_g5_follow_up_needs_an_accepted_diagnosis() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    assert await _gate(ctx, "show", ShowIn(search_id="s1")) is None  # same message: not a follow-up
    ctx.message_id = new_id()
    msg = Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", created_at=datetime.now(UTC) + timedelta(1))
    await ctx.store.add_message(msg)
    assert await _gate(ctx, "show", ShowIn(search_id="s1")) is Gate.G5
    assert await _gate(ctx, "find_feedback", FindFeedbackIn(search_id="s1")) is None
    await _step(ctx, "find_feedback", {"diagnosis_accepted": True})
    assert await _gate(ctx, "show", ShowIn(search_id="s1")) is None
    assert await _gate(ctx, "set_scope", SetScopeIn.model_construct(search_id="new")) is None


async def test_g5_detects_rounds_of_earlier_messages() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    await SearchTool().run(ctx, INITIAL)
    ctx.message_id = new_id()  # no message row: the round of another message tells
    assert await _gate(ctx, "check", ShowIn(search_id="s1")) is Gate.G5


async def test_g6_warns_only() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    assert await _warnings(ctx, "find_examples", EXAMPLES) == []
    for _ in range(3):
        await _step(ctx, "find_examples")
    assert await _warnings(ctx, "find_examples", EXAMPLES) == [Gate.G6]
    ctx2 = await make_context()
    await seed_search(ctx2)
    ctx2.started = time.monotonic() - 50
    assert await _warnings(ctx2, "find_examples", EXAMPLES) == [Gate.G6]
    await SearchTool().run(ctx2, INITIAL)
    assert await _warnings(ctx2, "find_examples", EXAMPLES) == []  # after the first search


async def test_g7_phases_money_and_refine_rounds() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    assert await g.phase(ctx) is g.Phase.run
    ctx.refine_rounds = 3
    assert await _gate(ctx, "search", REFINE) is Gate.G7
    assert await _gate(ctx, "search", INITIAL) is None
    ctx.started = time.monotonic() - 1100
    assert await g.phase(ctx) is g.Phase.wrap_up
    assert await _gate(ctx, "search", INITIAL) is Gate.G7
    assert await _gate(ctx, "show", ShowIn(search_id="s1")) is None
    ctx.started = time.monotonic() - 1250
    assert await _gate(ctx, "show", ShowIn(search_id="s1")) is Gate.G7
    ctx.started = time.monotonic()
    ctx.meter = FakeMeter(usd_per_call=2.5)
    await ctx.meter.create(ctx.call(LlmPurpose.agent))
    assert await g.phase(ctx) is g.Phase.stop
