"""The "find Waldo" easter egg: regex pre-check, Haiku yes/no, and run_message answering without the agent."""

import asyncio
from typing import Any

from earthgrep.agent_schemas import EventType, FinalKind, LlmPurpose
from earthgrep_agents.v2.easter_eggs import WALDO, WALDO_TEXT, asks_for_waldo, easter_egg, might_be_waldo
from earthgrep_agents.v2.fakes import FakeMeter, ListSink, make_context
from earthgrep_agents.v2.loop import run_message


def _says(value: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f'{{"waldo": {value}}}'}], "stop_reason": "end_turn"}


def test_pre_check() -> None:
    for yes in ["find waldo", "Where's WALDO?", "where is wally", "find willy", "find wald0", "Waldo Lake, Oregon"]:
        assert might_be_waldo(yes), yes
    for no in ["solar farms in Arizona", "walls in Berlin", "golf courses near Wallingford", ""]:
        assert not might_be_waldo(no), no


def test_no_model_call_without_the_word() -> None:
    async def go() -> None:
        ctx = await make_context()
        assert await easter_egg(ctx, "solar farms in Arizona") is None
        assert ctx.meter.calls == []  # type: ignore[attr-defined]

    asyncio.run(go())


def test_haiku_decides() -> None:
    async def go() -> None:
        ctx = await make_context()
        ctx.meter = FakeMeter(responses=[_says("true"), _says("false"), {"content": [], "stop_reason": "end_turn"}])
        assert await asks_for_waldo(ctx, "can you find waldo?")
        assert not await asks_for_waldo(ctx, "Waldo Lake in Oregon")
        assert not await asks_for_waldo(ctx, "waldo")  # no usable answer: no egg
        assert [c.purpose for c in ctx.meter.calls] == [LlmPurpose.other] * 3

    asyncio.run(go())


def test_failure_means_no_egg() -> None:
    class Broken(FakeMeter):
        async def create(self, call: Any, **params: Any) -> Any:
            raise RuntimeError("Anthropic down")

    async def go() -> None:
        ctx = await make_context()
        ctx.meter = Broken()
        assert await easter_egg(ctx, "find waldo") is None

    asyncio.run(go())


def test_run_message_plays_the_egg() -> None:
    async def go() -> None:
        ctx = await make_context()
        ctx.meter = FakeMeter(responses=[_says("true")])
        final = await run_message(ctx, None, "find waldo", [])  # type: ignore[arg-type]  # the egg takes no steps
        assert final.kind is FinalKind.reply
        assert final.easter_egg == WALDO
        assert final.text == WALDO_TEXT
        assert final.cost_usd == 0.01
        sink = ctx.events
        assert isinstance(sink, ListSink)
        assert [t for _, t, _ in sink.events] == [EventType.final]
        assert await ctx.store.list_searches(ctx.chat_id) == []

    asyncio.run(go())
