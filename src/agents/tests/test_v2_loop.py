"""The v2 loop (P27) on fakes: a full message with an initial and a refine round, can't answer, a gate refusal, the
G7 stop, Stop, and the chat state / prompt files (P28, P39)."""

import copy
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from anthropic.types.beta import BetaMessage

from earthgrep.agent_schemas import (
    CantAnswerReason,
    CheckLabel,
    EventType,
    FinalKind,
    Label,
    LabelSource,
    Message,
    Place,
    PlaceOrigin,
    SearchType,
    Step,
    StepKind,
    ToolStatus,
    new_id,
)
from earthgrep.chats import utcnow
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CallContext, GateVerdict, Tool, ToolContext, ToolResult
from earthgrep_agents.v2.fakes import FakeMeter, ListSink, make_context
from earthgrep_agents.v2.loop import run_message
from earthgrep_agents.v2.prompting import chat_state, is_draft, prompt_files, system_prompt
from earthgrep_agents.v2.registry import ToolRegistry
from earthgrep_agents.v2.schemas import CheckIn, CheckOut, FindExamplesIn, FindExamplesOut, ToolIn
from earthgrep_agents.v2.scripted import ScriptedStream
from earthgrep_agents.v2.tools.refine import refine_scan
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.set_scope import SetScopeTool
from earthgrep_agents.v2.tools.show import ShowTool

CARD = {"label": "Golf course", "features": ["fairways", "greens"], "look_alikes": ["park"]}
SCOPE = {
    "search_id": "new", "title": "Golf courses", "user_words": "golf courses in MA", "regions": ["Massachusetts"],
    "resolution_m": 40, "concept_card": CARD, "visible": True, "visible_reason": "large green areas",
}  # fmt: skip
CYCLE = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no, CheckLabel.sure_no]


# ---- a model that plays a list of turns ------------------------------------------------------------------------------


class Turns:
    """beta.messages stand-in: each call answers the next turn: ("tool", input) or a final text."""

    def __init__(self, turns: list[tuple[str, dict[str, Any]] | str]) -> None:
        self.turns, self.params = list(turns), []

    def _next(self, params: dict[str, Any]) -> BetaMessage:
        self.params.append(params | {"messages": copy.deepcopy(params["messages"])})
        turn = self.turns.pop(0) if self.turns else "Done."
        content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "I think about it.", "signature": "s"}]
        if isinstance(turn, str):
            content.append({"type": "text", "text": turn})
        else:
            content.append({"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:8]}", "name": turn[0],
                            "input": turn[1]})  # fmt: skip
        return BetaMessage.model_validate(
            {"id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": params["model"],
             "content": content, "stop_reason": "end_turn" if isinstance(turn, str) else "tool_use",
             "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 20}}
        )  # fmt: skip

    def stream(self, **params: Any) -> ScriptedStream:
        return ScriptedStream(self._next(params))


class StreamMeter(FakeMeter):
    """FakeMeter whose stream() plays `messages` (fixed cost per call)."""

    def __init__(self, messages: Turns, usd_per_call: float = 0.01) -> None:
        super().__init__(usd_per_call)
        self.messages = messages

    @asynccontextmanager
    async def stream(self, call: CallContext, **params: Any) -> Any:
        res = await self.reserve(call, self.usd_per_call)
        async with self.messages.stream(**params) as s:
            yield s
            await self.settle(res, call, await s.get_final_message(), 1)


class Recorder:
    """Minimal StepRecorder: rows in the store (G5, show and finalize read them)."""

    def __init__(self, ctx: ToolContext, cancel_after: str | None = None) -> None:
        self.ctx, self.seq, self.cancel_after = ctx, 0, cancel_after
        self.gates: list[GateVerdict] = []

    async def _add(self, kind: StepKind, name: str, inp: dict[str, Any]) -> Step:
        self.seq += 1
        c = self.ctx
        step = Step(
            id=new_id(), job_id=c.job_id, user_id=c.user_id, chat_id=c.chat_id, message_id=c.message_id,
            search_id=c.search_id, seq=self.seq, kind=kind, name=name, input=inp, started_at=utcnow(),
        )  # fmt: skip
        await c.store.add_step(step)
        return step

    async def model_call(self, name: str, input: dict[str, Any]) -> Any:
        step = await self._add(StepKind.model_call, name, input)
        store = self.ctx.store

        class Done:
            async def done(self, output: dict[str, Any], summary: str) -> None:
                await store.update_step(step.id, output=output, summary=summary)

        return Done()

    async def run_tool(self, tool: Tool, inp: ToolIn, call_id: str) -> ToolResult:
        step = await self._add(StepKind.tool_call, tool.name, inp.model_dump(mode="json"))
        self.ctx.step_id = step.id
        res = await tool.run(self.ctx, inp)
        if res.search_id:
            self.ctx.search_id = res.search_id
        await self.ctx.store.update_step(
            step.id, output=res.output.model_dump(mode="json"), status=res.output.status,
            search_id=res.search_id or self.ctx.search_id, summary=res.summary,
        )  # fmt: skip
        if tool.name == self.cancel_after:
            self.ctx.cancel.set()
        return res

    async def gate(self, verdict: GateVerdict, tool: str, call_id: str) -> None:
        self.gates.append(verdict)


# ---- stand-ins for agent 6's tools -----------------------------------------------------------------------------------


class FakeFindExamples:
    name, input_model, output_model = "find_examples", FindExamplesIn, FindExamplesOut

    async def run(self, ctx: ToolContext, inp: FindExamplesIn) -> ToolResult:
        sid = ctx.handles[inp.search_id]
        now = datetime.now(UTC)
        places = [
            Place(id=new_id(), search_id=sid, origin=PlaceOrigin.example, source="osm", lon=-71.5 + 0.1 * i, lat=42.3,
                  accepted=True, created_at=now + timedelta(milliseconds=i))
            for i in range(8)
        ]  # fmt: skip
        await ctx.store.add_places(places)
        await ctx.store.add_labels([_label(sid, p.id, CheckLabel.sure_yes) for p in places])
        out = FindExamplesOut(status=ToolStatus.ready, next="Search now.", budget=await ctx.budget(),
                              search_id=inp.search_id, added=8, accepted=8, total_accepted=8, areas=4)  # fmt: skip
        return ToolResult(output=out, summary="8 examples", search_id=sid)


class FakeCheck:
    name, input_model, output_model = "check", CheckIn, CheckOut

    async def run(self, ctx: ToolContext, inp: CheckIn) -> ToolResult:
        sid = ctx.handles[inp.search_id]
        rnd = (await ctx.store.list_rounds(sid))[-1]
        results = await ctx.store.results_for_round(rnd.id)
        await ctx.store.add_labels([_label(sid, r.place_id, CYCLE[(r.rank - 1) % 5]) for r in results])
        out = CheckOut(status=ToolStatus.ok, next="Refine or show.", budget=await ctx.budget(),
                       search_id=inp.search_id, round=rnd.n, checked=len(results))  # fmt: skip
        return ToolResult(output=out, summary=f"{len(results)} checked", search_id=sid)


def _label(sid: uuid.UUID, pid: uuid.UUID, lab: CheckLabel) -> Label:
    return Label(id=new_id(), search_id=sid, place_id=pid, label=lab, score=lab.score, source=LabelSource.haiku,
                 lon=0, lat=0, created_at=datetime.now(UTC))  # fmt: skip


def registry() -> ToolRegistry:
    tools = [SetScopeTool(), FakeFindExamples(), SearchTool({SearchType.refine: refine_scan}), FakeCheck(), ShowTool()]
    return ToolRegistry(tools)


async def _ctx(turns: list[Any], usd: float = 0.01, **settings: Any) -> tuple[ToolContext, Turns]:
    model = Turns(turns)
    ctx = await make_context(settings=AgentSettings(_env_file=None, **settings))
    ctx.meter = StreamMeter(model, usd)
    now = utcnow()
    for role, mid in (("user", new_id()), ("agent", ctx.message_id)):
        await ctx.store.add_message(Message(id=mid, chat_id=ctx.chat_id, role=role, text="x", created_at=now))
    return ctx, model


def _events(ctx: ToolContext, t: EventType) -> list[Any]:
    assert isinstance(ctx.events, ListSink)
    return ctx.events.of(t)


# ---- tests -----------------------------------------------------------------------------------------------------------


async def test_full_message_initial_check_refine_check_show() -> None:
    h = {"search_id": "s1"}
    ctx, model = await _ctx([
        ("set_scope", SCOPE), ("find_examples", h | {"source": "osm", "osm_tags": ["leisure=golf_course"]}),
        ("search", h | {"type": "initial"}), ("check", h), ("search", h | {"type": "refine"}), ("check", h),
        ("show", h), "I found golf courses in Massachusetts · 2025 · 40 m.",
    ])  # fmt: skip
    final = await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())
    assert final.kind is FinalKind.results
    assert final.scope_line == "Massachusetts · 2025 · 40 m"
    assert final.changed is not None
    assert final.changed.startswith("Changed since round 1: LR")
    assert final.changed in final.text
    assert final.cost_usd == 0.08  # 8 model calls
    rounds = await ctx.store.list_rounds(ctx.handles["s1"])
    assert [r.type for r in rounds] == [SearchType.initial, SearchType.refine]
    assert ctx.refine_rounds == 1
    assert len(model.params) == 8
    first = model.params[0]
    assert first["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert "tool_choice" not in first
    assert [d["name"] for d in first["tools"]][-2:] == ["web_search", "web_fetch"]
    assert "no search yet" in first["messages"][0]["content"][0]["text"]
    assert _events(ctx, EventType.thinking)
    assert _events(ctx, EventType.searches)[0].opened == ctx.handles["s1"]
    assert _events(ctx, EventType.final)[0] == final
    assert _events(ctx, EventType.show)
    chat = await ctx.store.get_chat(ctx.chat_id, ctx.user_id)
    assert chat is not None
    assert chat.active_search_id == ctx.handles["s1"]


async def test_cant_answer_replies_at_once_without_tools() -> None:
    ctx, model = await _ctx([("set_scope", SCOPE | {"regions": ["Kenya"]}), ("search", {"search_id": "s1"})])
    final = await run_message(ctx, Recorder(ctx), "golf courses in Kenya", [], registry())
    assert final.kind is FinalKind.cant_answer
    assert final.reason_code is CantAnswerReason.outside_coverage
    assert "outside" in final.text
    assert model.params[1]["tool_choice"] == {"type": "none"}
    assert len(model.params) == 2  # the tool use under "reply now" is not run


async def test_gate_refusal_goes_back_to_the_model() -> None:
    ctx, model = await _ctx([("search", {"search_id": "s1", "type": "initial"}), "What should I look for?"])
    rec = Recorder(ctx)
    final = await run_message(ctx, rec, "hello", [], registry())
    assert [g.gate.value for g in rec.gates] == ["G1"]
    result = model.params[1]["messages"][-1]["content"][0]
    assert '"status":"refused"' in result["content"]
    assert final.kind is FinalKind.question


async def test_unknown_tool_and_bad_input_are_errors_not_crashes() -> None:
    ctx, model = await _ctx([("nope", {}), ("set_scope", {"search_id": "new"}), "Sorry."])
    final = await run_message(ctx, Recorder(ctx), "hi", [], registry())
    assert final.kind is FinalKind.reply
    errs = [m["content"][0] for m in model.params[2]["messages"] if m["role"] == "user"][1:]
    assert all(e["is_error"] for e in errs)


async def test_money_stop_forces_the_final_message() -> None:
    turns: list[Any] = [("set_scope", SCOPE), ("find_examples", {"search_id": "s1", "source": "osm"}), "Stopped."]
    ctx, model = await _ctx(turns, usd=0.01, AGENT_MESSAGE_BUDGET_USD=0.015)
    final = await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())
    assert model.params[2]["tool_choice"] == {"type": "none"}
    assert "used up" in model.params[2]["messages"][-1]["content"][-1]["text"]
    assert final.text == "Stopped."


async def test_wrap_up_note_after_18_minutes() -> None:
    ctx, model = await _ctx([("set_scope", SCOPE), "Wrapped up."])
    ctx.started = time.monotonic() - 1081
    await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())
    assert "18 minutes" in model.params[0]["messages"][0]["content"][-1]["text"]


async def test_stop_pressed_ends_after_the_step() -> None:
    ctx, model = await _ctx([("set_scope", SCOPE), ("find_examples", {"search_id": "s1", "source": "osm"})])
    final = await run_message(ctx, Recorder(ctx, cancel_after="set_scope"), "golf", [], registry())
    assert final.kind is FinalKind.cancelled
    assert len(model.params) == 1


async def test_chat_state_lists_history_searches_and_click() -> None:
    ctx = await make_context()
    s1 = await ctx.store.open_search(ctx.chat_id, "Golf courses")
    s2 = await ctx.store.open_search(ctx.chat_id, "Driving ranges")
    now = utcnow()
    hist = [
        Message(id=new_id(), chat_id=ctx.chat_id, role="user", text="golf in MA", created_at=now),
        Message(id=new_id(), chat_id=ctx.chat_id, role="agent", text="Found 40." + "x" * 2000, search_id=s1.id,
                kind=FinalKind.results, created_at=now),
    ]  # fmt: skip
    st = chat_state(hist, [s1, s2], {s1.id: "MA"}, s2.id, s1.id)
    assert "User: golf in MA" in st
    assert "Agent (s1, results): Found 40." in st
    assert "[...cut]" in st
    assert "s1 Golf courses in MA · round 0" in st
    assert "Active search: s2." in st
    assert "The user clicked s1" in st
    assert "no search yet" in chat_state([], [], {}, None, None)


def test_every_prompt_is_a_draft_file() -> None:
    files = prompt_files()
    assert any(p.name == "system.md" for p in files)
    assert all(is_draft(p) for p in files), [p.name for p in files if not is_draft(p)]
    assert "DRAFT" not in system_prompt()  # the banner is an HTML comment: never sent


def test_system_prompt_says_no_files() -> None:
    p = system_prompt()
    assert "make_file is the only way to make a file" in p
    assert "never name or describe a file that make_file did not return" in p


async def test_cp2_script_with_polygon_runs_to_results() -> None:
    from earthgrep_agents.v2.scripted import ScriptedAnthropic
    from earthgrep_agents.v2.tools.set_polygon import SetPolygonTool

    scripted = ScriptedAnthropic()
    ctx, _ = await _ctx([], fakes=True, AGENT_POLYGONS=True)
    ctx.meter = StreamMeter(scripted.messages)
    reg = registry()
    reg.register(SetPolygonTool())
    text = "golf courses in Middlesex County, Massachusetts"
    final = await run_message(ctx, Recorder(ctx), text, [], reg)
    assert [c["tool"] for c in scripted.calls][:8] == [
        "set_scope", "set_polygon", "find_examples", "search", "check", "search", "check", "show",
    ]  # fmt: skip
    assert final.kind is FinalKind.results, final.text
    assert final.scope_line is not None
    assert "2025 · 40 m" in final.scope_line
    assert final.changed


async def test_cp2_job_end_to_end_on_the_worker_path() -> None:
    """The worker's v2 path on fakes: job -> StepRecorder -> loop -> scripted model behind the real Meter."""
    import functools

    import fakeredis

    from earthgrep import jobs
    from earthgrep.agent_schemas import MessageStatus
    from earthgrep.chats import InMemoryChatStore
    from earthgrep_agents.v2 import job as v2job
    from earthgrep_agents.v2.meter import Ledger
    from earthgrep_agents.v2.registry import default_registry

    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    s = AgentSettings(_env_file=None, fakes=True, AGENT_POLYGONS=True, AGENT_HARNESS="v2")
    ctx: dict[str, Any] = {"redis": r, "ledger": Ledger(None)}
    await v2job.startup_v2(ctx, s)
    ctx["chats"] = store
    text = "golf courses in Middlesex County, Massachusetts"
    await jobs.create_job(r, job_id="j1", session_id="s", conversation_id="c", client_msg_id="m", text=text,
                          user_id="u1")  # fmt: skip
    chat = await store.create_chat("u1")
    now = utcnow()
    await store.add_message(Message(id=new_id(), chat_id=chat.id, role="user", text=text, job_id="j1",
                                    created_at=now - timedelta(seconds=1)))  # fmt: skip
    await store.add_message(Message(id=new_id(), chat_id=chat.id, role="agent", job_id="j1",
                                    status=MessageStatus.queued, created_at=now))  # fmt: skip
    reg = default_registry()
    assert reg.names() == [
        "set_scope", "set_polygon", "find_examples", "search", "check", "look", "show", "find_feedback", "make_file"
    ]  # fmt: skip
    ctx["v2_loop"] = functools.partial(run_message, registry=reg)
    out = await v2job.run_job_v2(ctx, "j1", await jobs.get_meta(r, "j1"), s)
    assert out.startswith("done")
    msg = await store.message_for_job("j1")
    assert msg is not None
    assert msg.kind is FinalKind.results, msg.text
    assert msg.cost_usd
    assert len(ctx["ledger"].rows) >= 9  # 9 orchestrator calls; Haiku checks are fakes here
    assert any(k.startswith(b"chip:") for k in await r.keys("chip:*"))  # fake chips served to /app2
    steps = await store.steps_for_message(msg.id)
    assert [x.name for x in steps if x.kind is StepKind.tool_call][:3] == ["set_scope", "set_polygon", "find_examples"]
    types = [e["type"] for e in await jobs.get_events(r, "j1")]
    for t in ("thinking", "tool_start", "tool_end", "round", "show", "cost", "final"):
        assert t in types


async def test_show_only_follow_up_ends_as_results() -> None:
    from earthgrep_agents.v2.tools.find_feedback import FindFeedbackTool

    h = {"search_id": "s1"}
    ctx, model = await _ctx([
        ("set_scope", SCOPE), ("find_examples", h | {"source": "osm"}), ("search", h | {"type": "initial"}),
        ("check", h), ("show", h), "Found them.",
    ])  # fmt: skip
    reg = registry()
    reg.register(FindFeedbackTool())
    assert (await run_message(ctx, Recorder(ctx), "golf courses in MA", [], reg)).kind is FinalKind.results
    diagnosis = {"wants": "See every result", "complaint": "show_differently", "evidence": "sure_no hidden",
                 "change": "show all"}  # fmt: skip
    model.turns = [("find_feedback", h), ("find_feedback", h | {"diagnosis": diagnosis}),
                   ("show", h | {"filter": "all"}), "Here are all of them."]  # fmt: skip
    ctx.message_id, ctx.job_id, ctx.search_id, ctx.started = new_id(), "job2", None, time.monotonic()
    later = utcnow() + timedelta(seconds=1)
    await ctx.store.add_message(Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", created_at=later))
    final = await run_message(ctx, Recorder(ctx), "show me all of them", [], reg)
    assert final.kind is FinalKind.results
    assert len(_events(ctx, EventType.show)) == 2


async def test_loop_sends_look_images_to_the_model():
    from earthgrep_agents.v2.tools.look import LookTool
    from earthgrep_agents.v2.tools.testing import seed_search

    ctx = await make_context()
    await seed_search(ctx)
    model = Turns([("look", {"search_id": "s1", "places": ["e1"]}), "It is a golf course: fairways and greens."])
    ctx.meter = StreamMeter(model)
    now = utcnow()
    for role, mid in (("user", new_id()), ("agent", ctx.message_id)):
        await ctx.store.add_message(Message(id=mid, chat_id=ctx.chat_id, role=role, text="x", created_at=now))
    final = await run_message(ctx, Recorder(ctx), "What is e1? Look it up.", [], ToolRegistry([LookTool()]))
    assert "golf course" in final.text
    assert "look" in [d["name"] for d in model.params[0]["tools"]]
    result = model.params[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result"
    kinds = [b["type"] for b in result["content"]]
    assert kinds == ["text", "text", "image"]  # the output JSON, the caption, the image
    assert '"looked"' in result["content"][0]["text"]


GEORGIA = """"Georgia" could mean two different places. Which one do you mean?

- **Georgia, the US state** (Atlanta, Savannah)
- **Georgia, the country** in the Caucasus (Tbilisi)

If you like, I can also search both."""


def test_asks_user_finds_a_question_before_a_list_and_an_offer() -> None:
    from earthgrep_agents.v2.loop import asks_user

    assert asks_user(GEORGIA)
    assert asks_user("Do you mean **golf courses** or driving ranges?**")
    assert asks_user("Which county?\n\n> (Middlesex, MA or Middlesex, NJ?)")
    assert not asks_user("I found 40 golf courses in Massachusetts · 2025 · 40 m.")
    assert not asks_user("Why?\n\nSmall ones are hard.\n\nFirst para.\n\nI found 40 golf courses.")


async def test_question_kinds_with_and_without_set_scope() -> None:
    ctx, _ = await _ctx([GEORGIA])
    assert (await run_message(ctx, Recorder(ctx), "parks in Georgia", [], registry())).kind is FinalKind.question
    ctx, model = await _ctx([("set_scope", SCOPE | {"regions": ["Georgia"]}), "Which Georgia do you mean."])
    final = await run_message(ctx, Recorder(ctx), "parks in Georgia", [], registry())
    assert final.kind is FinalKind.question  # set_scope said ambiguous_place, the text need not end in "?"
    assert model.params[1]["tool_choice"] == {"type": "none"}


async def test_results_text_with_an_offer_stays_results() -> None:
    h = {"search_id": "s1"}
    ctx, _ = await _ctx([
        ("set_scope", SCOPE), ("find_examples", h | {"source": "osm"}), ("search", h | {"type": "initial"}),
        ("check", h), ("show", h), "I found 40 golf courses.\n\nShould I refine to drop the parks?",
    ])  # fmt: skip
    assert (await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())).kind is FinalKind.results


async def test_a_narrowed_scope_after_a_failed_set_scope_is_named() -> None:
    many = SCOPE | {"regions": [f"Region {i}" for i in range(61)]}  # over the input cap: an input error
    ctx, model = await _ctx([("set_scope", many), ("set_scope", SCOPE), "Searching Massachusetts."])
    final = await run_message(ctx, Recorder(ctx), "golf courses in the US and Europe", [], registry())
    out = model.params[2]["messages"][-1]["content"][0]["content"]
    assert "differs from the user's request" in out
    assert "Note: I searched Massachusetts · 2025 · 40 m instead of Region 0" in final.text


async def test_scope_change_only_when_the_terms_differ() -> None:
    ctx, _ = await _ctx([("set_scope", SCOPE | {"regions": ["Atlantis"]}), ("set_scope", SCOPE), "Ok."])
    final = await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())
    assert "Note: I searched" in final.text  # Atlantis needs a polygon / is unknown: Massachusetts is a change
    ctx, _ = await _ctx([("set_scope", SCOPE), ("set_scope", SCOPE), "Ok."])
    assert "Note:" not in (await run_message(ctx, Recorder(ctx), "golf courses in MA", [], registry())).text
