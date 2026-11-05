"""Scripted model (P40a): each script's tool order, inputs valid against the tool schemas, stream events, usage."""

import asyncio
import json
from typing import Any

import pytest
from anthropic.types.beta import BetaMessage as Message

from earthgrep_agents.v2.schemas import TOOLS
from earthgrep_agents.v2.scripted import ScriptedAnthropic, pick, read

LINE = "Middlesex County, MA · 2025 · 40 m"
CP2 = ["set_scope", "set_polygon", "find_examples", "search:initial", "check", "search:refine", "check", "show"]

OUTS: dict[str, dict[str, Any]] = {
    "set_scope": {"status": "needs_polygon", "search_id": "s1", "next": "Call set_polygon."},
    "set_polygon": {
        "status": "ok",
        "search_id": "s1",
        "search_possible": True,
        "scope_line": "Middlesex County, MA · 2025 · 40 m",
    },
    "find_examples": {"status": "ready", "search_id": "s1", "total_accepted": 11},
    "search": {"status": "ok", "search_id": "s1", "round": 1},
    "check": {"status": "ok", "search_id": "s1"},
    "show": {"status": "ok", "search_id": "s1", "shown": 87, "scope_line": LINE},
}


def converse(
    text: str, outs: dict[str, dict[str, Any]] | None = None, stream: bool = False
) -> tuple[list[str], str, list[Message]]:
    """A minimal loop: call the model, answer each tool call with a canned result, until it ends its turn."""
    client, msgs, tools, replies = ScriptedAnthropic().beta, [{"role": "user", "content": text}], [], []
    outs = outs or OUTS
    for _ in range(20):
        params = {"model": "claude-x", "max_tokens": 4000, "messages": msgs, "tools": [{"name": "set_scope"}],
                  "thinking": {"type": "adaptive", "display": "summarized"}}  # fmt: skip
        if stream:

            async def go(p: dict = params) -> Message:
                async with client.messages.stream(**p) as s:
                    async for _ev in s:
                        pass
                    return await s.get_final_message()

            m = asyncio.run(go())
        else:
            m = asyncio.run(client.messages.create(**params))
        replies.append(m)
        msgs = [*msgs, {"role": "assistant", "content": [b.model_dump() for b in m.content]}]
        uses = [b for b in m.content if b.type == "tool_use"]
        if m.stop_reason != "tool_use":
            return tools, m.content[-1].text, replies
        for u in uses:
            TOOLS[u.name][0].model_validate(u.input)  # every input fits the tool's schema
            tools.append(u.name if u.name != "search" else f"search:{u.input['type']}")
            out = outs.get(u.name, {"status": "ok", "search_id": "s1"})
            if u.name == "search" and u.input["type"] == "refine":
                out = out | {"changed": "Changed since round 1: logistic regression on 100 labels"}
            msgs = [
                *msgs,
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out)}]},
            ]
    raise AssertionError("no end")


def test_cp2_script() -> None:
    tools, text, replies = converse("golf courses in Middlesex County, Massachusetts")
    assert tools == [
        "set_scope",
        "set_polygon",
        "find_examples",
        "search:initial",
        "check",
        "search:refine",
        "check",
        "show",
    ]
    assert "Middlesex County, MA · 2025 · 40 m" in text
    assert "Changed since round 1" in text
    assert len({m.id for m in replies}) == len(replies)
    assert all(m.content[0].type == "thinking" for m in replies)
    first, later = replies[0].usage, replies[1].usage
    assert (first.cache_creation_input_tokens or 0) > 0
    assert (later.cache_read_input_tokens or 0) > 0
    assert all(m.usage.output_tokens >= 20 for m in replies)


def test_stream_matches_create() -> None:
    tools, text, _ = converse("golf courses in Middlesex County, Massachusetts", stream=True)
    assert len(tools) == 8
    assert "2025" in text


def test_stream_events() -> None:
    client = ScriptedAnthropic()
    params = {"model": "m", "messages": [{"role": "user", "content": "golf courses in Middlesex County"}],
              "tools": [{"name": "x"}], "thinking": {"type": "adaptive"}}  # fmt: skip

    async def go() -> list[Any]:
        async with client.messages.stream(**params) as s:
            return [e async for e in s]

    evs = asyncio.run(go())
    types = [e.type for e in evs]
    assert types[0] == "message_start"
    assert types[-2:] == ["message_delta", "message_stop"]
    thinking = "".join(
        e.delta.thinking for e in evs if e.type == "content_block_delta" and e.delta.type == "thinking_delta"
    )
    assert thinking.startswith("The user wants golf courses")
    js = "".join(
        e.delta.partial_json for e in evs if e.type == "content_block_delta" and e.delta.type == "input_json_delta"
    )
    assert json.loads(js)["search_id"] == "new"


def test_cant_answer() -> None:
    outs = {"set_scope": {"status": "not_possible", "search_id": "s1", "search_possible": False,
                          "reason": "Kenya is not in my searchable range."}}  # fmt: skip
    tools, text, _ = converse("solar farms in Kenya", outs)
    assert tools == ["set_scope"]
    assert text == "Kenya is not in my searchable range."


def test_not_possible_stops_any_script() -> None:
    outs = {"set_scope": {"status": "not_possible", "search_id": "s1", "search_possible": False, "reason": "No."}}
    tools, text, _ = converse("golf courses in Middlesex County", outs)
    assert tools == ["set_scope"]
    assert text == "No."


def test_other_year() -> None:
    outs = OUTS | {"set_scope": {"status": "ok", "search_id": "s1", "search_possible": True}}
    tools, text, _ = converse("solar farms in Rhode Island in 2019", outs)
    assert tools == ["set_scope", "find_examples", "search:initial", "check", "show"]
    assert "Scope:" in text


def test_since_year_is_a_change_search() -> None:
    from earthgrep_agents.v2 import scripted

    name, steps = scripted.pick("new solar farms in Rhode Island since 2018")
    assert name == "since_year"
    assert steps[0].input is not None
    args = steps[0].input(None)  # type: ignore[arg-type]
    assert (args["kind"], args["year_from"], args["direction"]) == ("change", 2018, "gained")


def test_question() -> None:
    outs = {"set_scope": {"status": "ambiguous_place", "search_id": "s1", "candidates": ["US-GA", "GE"]}}
    tools, text, _ = converse("parks in Georgia", outs)
    assert tools == ["set_scope"]
    assert text == "Which Georgia do you mean: US-GA or GE?"


def test_refusal_ends_script() -> None:
    outs = OUTS | {"find_examples": {"status": "refused", "gate": "G1", "next": "Call set_scope first."}}
    tools, text, _ = converse("golf courses in Middlesex County", outs)
    assert tools == ["set_scope", "set_polygon", "find_examples"]
    assert "Call set_scope first." in text


def test_reply_now_and_plain() -> None:
    client = ScriptedAnthropic()
    msgs = [{"role": "user", "content": "parks in Georgia"}]
    m = asyncio.run(client.messages.create(model="m", messages=msgs, tools=[]))
    assert m.stop_reason == "end_turn"
    tc = {"type": "none"}
    m = asyncio.run(client.messages.create(model="m", messages=msgs, tools=[{"name": "set_scope"}], tool_choice=tc))
    assert m.stop_reason == "end_turn"
    assert m.content[-1].type == "text"
    tools, text, _ = converse("hello")
    assert tools == []
    assert "golf courses" in text


@pytest.mark.parametrize(
    ("text", "name"),
    [("golf courses in Middlesex County, MA", "cp2"), ("Solar farms in Kenya", "cant_answer"),
     ("solar in RI in 2019", "other_year"), ("solar in RI in 2025", "plain"), ("parks in Georgia", "question")],
)  # fmt: skip
def test_pick(text: str, name: str) -> None:
    assert pick(text)[0] == name


def test_read_skips_tool_result_turns() -> None:
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "earlier\n\nnew: golf in Middlesex"}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "set_scope", "input": {}}]},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x", "is_error": True}],
        },
    ]
    user, turns, state = read(msgs)
    assert user.endswith("golf in Middlesex")
    assert turns == 1
    assert state.results == [{"raw": "x", "status": "error"}]


@pytest.mark.parametrize(
    ("text", "name"),
    [("refine it", "follow_refine"), ("now solar farms in Vermont", "new_in_chat"),
     ("what about the other ones?", "unclear")],
)  # fmt: skip
def test_pick_routing_scripts(text: str, name: str) -> None:
    assert pick(text)[0] == name


def test_read_takes_the_newest_message_and_active_search_from_the_chat_state() -> None:
    state = (
        "<earlier_messages>\nuser: golf courses in Middlesex County\n</earlier_messages>\n"
        "<searches>\ns1 Golf courses · round 2\ns2 Solar farms · round 1\n</searches>\nActive search: s2.\n\n"
        "<user_message>\nrefine it\n</user_message>"
    )
    user, turns, st = read([{"role": "user", "content": state}])
    assert user == "refine it"
    assert turns == 0
    assert st.handle == "s2"
