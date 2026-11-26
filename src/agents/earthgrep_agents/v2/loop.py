"""The v2 agent loop (P27): one user message = one fresh model conversation.

Entry point `run_message(ctx, steps, text, history)`, called by the worker's job lifecycle (v2/job.py):
- `ctx` is a ToolContext for this message (store, search, checker, meter, events, settings, cancel flag, and
  `search_id` when the user clicked a search or a result);
- `steps` records every model call, tool call and gate verdict in agent_steps (StepRecorder below), emits
  tool_start / tool_end and polls Stop into `ctx.cancel` before each step;
- `history` is the chat's earlier messages (oldest first, without this one).

Per message: the system prompt and the fixed tool list (cached prefix), then one user turn with the chat state
(earlier turns as text + one line per search, v2/prompting.py) and the message. Each orchestrator call is streamed
through `ctx.meter` with summarized thinking (`thinking` events). Before each Earthgrep tool the gates run
(v2/gates.py): a refusal goes back to the model as the tool's own output, a warning joins `warnings`. "Reply now"
(no tool use on the next call) follows a not-possible scope, a question to the user, and the G7 stop. Wrap-up at
18 min, stop at 20 min or $2 (a running check always finishes: gates only run before a call). Stop ends the message
after the step in progress. The `final` event closes the turn; the caller finishes the message row and the job.
"""

import re
import time
from typing import Any, Protocol

from pydantic import ValidationError

from earthgrep.agent_schemas import (
    MESSAGE_BUDGET_USD,
    CantAnswerReason,
    CostData,
    EventType,
    FinalData,
    FinalKind,
    LlmPurpose,
    Message,
    SearchesData,
    SearchSummary,
    ThinkingDelta,
    ToolStatus,
    search_line,
)
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.agents import registry_for
from earthgrep_agents.v2.api import BudgetExceeded, GateVerdict, Tool, ToolContext, ToolResult
from earthgrep_agents.v2.easter_eggs import easter_egg
from earthgrep_agents.v2.gates import Phase, phase, refusal_result, run_gates
from earthgrep_agents.v2.prompting import chat_state, prompt_version, system_prompt, user_turn
from earthgrep_agents.v2.registry import ToolRegistry
from earthgrep_agents.v2.schemas import ToolIn
from earthgrep_agents.v2.tools.common import changed_line
from earthgrep_agents.v2.tools.show import finalize

log = get_logger("agents")
MAX_TOKENS = 16000
MAX_MODEL_CALLS = 80  # a safety net far above a normal message (~10-25 calls); the time and $ stops come first
WRAP_UP_NOTE = (
    "[harness] 18 minutes are used. Do not start anything new: show the best round you have (if not shown yet), "
    "then write the final message and say the search stopped early."
)
STOP_NOTE = "[harness] The message's time or money is used up. Write the final message now, without tools."


class ModelStep(Protocol):
    """The agent_steps row of one orchestrator call, opened by StepRecorder.model_call."""

    async def done(self, output: dict[str, Any], summary: str) -> None: ...


class StepRecorder(Protocol):
    """Implemented in v2/steps.py. Every method first polls Stop and sets ctx.cancel when pressed."""

    async def model_call(self, name: str, input: dict[str, Any]) -> ModelStep: ...

    async def run_tool(self, tool: Tool, inp: ToolIn, call_id: str) -> ToolResult:
        """Writes the agent_steps row before the tool runs (ctx.step_id set), runs it, stores the FULL output and the
        search id, emits tool_start / tool_end."""
        ...

    async def gate(self, verdict: GateVerdict, tool: str, call_id: str) -> None: ...


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _block_dict(b: Any) -> dict[str, Any]:
    return b if isinstance(b, dict) else b.model_dump(mode="json", exclude_none=True)


class Turn:
    """The state of one message's loop."""

    def __init__(self, ctx: ToolContext, steps: StepRecorder, registry: ToolRegistry) -> None:
        self.ctx, self.steps, self.registry = ctx, steps, registry
        self.messages: list[dict[str, Any]] = []
        self.reply_now = False
        self.wrap_up_sent = False
        self.stop_sent = False
        self.text = ""  # the model's latest text
        self.cant: tuple[CantAnswerReason | None, str | None] | None = None  # from set_scope / set_polygon
        self.question = False  # a tool said: ask the user (ambiguous place)
        self.candidates: list[str] = []  # what an ambiguous place could mean
        self.shown = False  # show ran in this message (also a show-only follow-up)
        self.asked_regions: list[str] | None = None  # region terms of a set_scope call that failed in this message
        self.scope_changes: list[str] = []  # "Searched X instead of Y" lines for the final message
        self.calls = 0
        self.thinking_blocks = 0
        self.stopped = ""  # why the loop stopped early (budget, time, cancel)

    # -- model --

    def params(self) -> dict[str, Any]:
        s = self.ctx.settings
        p: dict[str, Any] = {
            "model": s.agent_model,
            "max_tokens": MAX_TOKENS,
            "system": [{"type": "text", "text": system_prompt(self.ctx.agent)}],
            "tools": self.registry.definitions(s),
            "messages": self.messages,
            "cache_control": {"type": "ephemeral"},
            "thinking": {"type": "adaptive", "display": s.thinking_display},
            "output_config": {"effort": s.agent_effort},
        }
        if self.reply_now:
            p["tool_choice"] = {"type": "none"}  # "reply now": same tools (the cache holds), no tool use
        return p

    async def call_model(self) -> Any:
        ctx = self.ctx
        self.calls += 1
        step = await self.steps.model_call(
            ctx.settings.agent_model,
            {"call": self.calls, "reply_now": self.reply_now, "prompt_version": prompt_version()},
        )
        t0 = time.monotonic()
        async with ctx.meter.stream(ctx.call(LlmPurpose.agent), **self.params()) as stream:
            async for ev in stream:
                await self._on_event(ev)
            final = await stream.get_final_message()
        content = [_block_dict(b) for b in _get(final, "content", [])]
        texts = [b.get("text", "") for b in content if b.get("type") == "text"]
        tools = [b.get("name") for b in content if b.get("type") in ("tool_use", "server_tool_use")]
        stop = _get(final, "stop_reason")
        await step.done(
            {"id": _get(final, "id"), "stop_reason": stop, "text": "\n".join(texts), "tool_calls": tools,
             "usage": _block_dict(_get(final, "usage") or {}), "ms": round(1000 * (time.monotonic() - t0))},
            f"{stop}: " + (", ".join(t for t in tools if t) or (texts[-1][:120] if texts else "")),
        )  # fmt: skip
        await self.cost_event()
        return final

    async def _on_event(self, ev: Any) -> None:
        """Summarized thinking, streamed word by word to the process panel."""
        t = _get(ev, "type")
        if t == "content_block_start" and _get(_get(ev, "content_block"), "type") == "thinking":
            self.thinking_blocks += 1
        elif t == "content_block_delta" and _get(_get(ev, "delta"), "type") == "thinking_delta":
            delta = _get(_get(ev, "delta"), "thinking") or ""
            if delta:
                block = max(0, self.thinking_blocks - 1)
                await self.ctx.events.emit(EventType.thinking, ThinkingDelta(block=block, delta=delta))

    async def cost_event(self) -> None:
        usd = await self.ctx.meter.message_usd(self.ctx.message_id)
        budget = self.ctx.settings.message_budget_usd or MESSAGE_BUDGET_USD
        await self.ctx.events.emit(EventType.cost, CostData(message_usd=round(usd, 4), budget_usd=budget))

    def note(self, text: str) -> None:
        """A harness note on the user side of the conversation (after the last tool results)."""
        last = self.messages[-1]
        if last["role"] == "user" and isinstance(last["content"], list):
            last["content"].append({"type": "text", "text": text})
        else:
            self.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})

    # -- tools --

    async def run_call(self, block: dict[str, Any]) -> dict[str, Any]:
        """One tool_use block -> its tool_result block."""
        ctx, name, call_id = self.ctx, str(block.get("name")), str(block.get("id"))
        tool = self.registry.get(name)
        if tool is None:
            return _error(call_id, f"There is no tool {name!r}. Use one of: {', '.join(self.registry.names())}.")
        try:
            inp = tool.input_model.model_validate(block.get("input") or {})
        except ValidationError as e:
            raw = (block.get("input") or {}).get("regions") if name == "set_scope" else None
            if isinstance(raw, list) and raw:  # a set_scope that failed on its input (e.g. too many regions)
                self.asked_regions = self.asked_regions or [str(t) for t in raw]
            return _error(call_id, f"Invalid input for {name}: {e.errors(include_url=False)}"[:2000])
        refusal, warnings = await run_gates(ctx, name, inp)
        for w in warnings:
            await self.steps.gate(w, name, call_id)
        if refusal is not None:
            await self.steps.gate(refusal, name, call_id)
            res = await refusal_result(ctx, name, inp, refusal)
            self.watch_scope(name, inp, res)
        else:
            try:
                res = await self.steps.run_tool(tool, inp, call_id)
            except BudgetExceeded:
                raise
            except Exception as e:  # recorded as an error step by the recorder; the model may retry
                log.exception("v2 tool crashed", extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "tool": name})
                return _error(call_id, f"{name} failed: {type(e).__name__}. Try again or change course.")
            res.output.warnings += [f"{w.gate.value}: {w.message}. {w.next}" for w in warnings]
            await self.after_tool(name, inp, res)
        out = res.output.model_dump_json()
        if res.blocks:  # look's images follow the output JSON in the same tool_result
            content = [{"type": "text", "text": out}, *res.blocks]
            return {"type": "tool_result", "tool_use_id": call_id, "content": content}
        return {"type": "tool_result", "tool_use_id": call_id, "content": out}

    def watch_scope(self, name: str, inp: ToolIn, res: ToolResult) -> None:
        """Never narrow or change the user's area silently: after a set_scope that failed, a set_scope that succeeds
        with other region terms gets a warning for the model, and the final message names the change."""
        if name != "set_scope":
            return
        terms = [str(t) for t in getattr(inp, "regions", [])]
        out = res.output
        if out.status in SCOPE_FAILED:
            self.asked_regions = self.asked_regions or terms
            return
        asked = self.asked_regions
        if out.status is not ToolStatus.ok or not asked or {t.lower() for t in terms} == {t.lower() for t in asked}:
            return
        got = getattr(out, "scope_line", None) or ", ".join(terms)
        line = f"Note: I searched {got} instead of {', '.join(asked)}, the area you asked for."
        self.scope_changes.append(line)
        out.warnings.append(
            f"This scope differs from the user's request ({', '.join(asked)}). Retry with the user's area (e.g. a "
            "group name such as 'Europe'), or tell the user plainly in the final message what is searched instead."
        )
        self.asked_regions = None

    async def after_tool(self, name: str, inp: ToolIn, res: ToolResult) -> None:
        ctx, out = self.ctx, res.output
        self.watch_scope(name, inp, res)
        if res.search_id is not None:
            ctx.search_id = res.search_id
            await ctx.store.set_active_search(ctx.chat_id, res.search_id)
        if name == "set_scope" and getattr(inp, "search_id", None) == "new" and res.search_id is not None:
            await self.searches_event(opened=res.search_id)
        if out.status is ToolStatus.not_possible:
            self.cant = (getattr(out, "reason_code", None), getattr(out, "reason", None))
        if name == "show" and out.status is ToolStatus.ok:
            self.shown = True
        if out.status is ToolStatus.ambiguous_place:
            self.question = True
            self.candidates = list(getattr(out, "candidates", []) or [])
        if res.reply_now:
            self.reply_now = True

    async def searches_event(self, opened: Any = None) -> None:
        ctx = self.ctx
        searches = await ctx.store.list_searches(ctx.chat_id)
        ctx.handles.update({s.handle: s.id for s in searches})
        items = [SearchSummary(id=s.id, handle=s.handle, title=s.title, line=search_line(s)) for s in searches]
        await ctx.events.emit(
            EventType.searches, SearchesData(active_search_id=ctx.search_id, searches=items, opened=opened)
        )

    # -- the loop --

    async def run(self) -> None:
        ctx = self.ctx
        no_tool_answers = 0
        while self.calls < MAX_MODEL_CALLS:
            if ctx.cancel.is_set():
                self.stopped = "cancel"
                return
            p = await phase(ctx)
            if p is Phase.stop:
                if self.stop_sent:
                    self.stopped = self.stopped or "budget"
                    return
                self.stop_sent = self.reply_now = True
                self.note(STOP_NOTE)
            elif p is Phase.wrap_up and not self.wrap_up_sent:
                self.wrap_up_sent = True
                self.note(WRAP_UP_NOTE)
            try:
                final = await self.call_model()
            except BudgetExceeded:
                self.stopped = "budget"
                return
            blocks = list(_get(final, "content", []))
            self.messages.append({"role": "assistant", "content": blocks})  # sent back unchanged (thinking signatures)
            content = [_block_dict(b) for b in blocks]
            texts = [b["text"].strip() for b in content if b.get("type") == "text" and b.get("text", "").strip()]
            if texts:
                self.text = "\n\n".join(texts)
            stop = _get(final, "stop_reason")
            if stop == "refusal":
                self.stopped = "refusal"
                return
            if stop == "pause_turn":
                continue  # server tools paused: send the same conversation back, the API resumes
            calls = [b for b in content if b.get("type") == "tool_use"]
            if not calls or self.reply_now:  # a final answer (tool use is not run while replying now)
                if calls or texts or no_tool_answers:
                    return
                no_tool_answers += 1  # an empty answer: ask once for the final message
                self.note("[harness] Please write the final message for the user now.")
                continue
            self.reply_now = False
            results = []
            try:
                for b in calls:
                    results.append(await self.run_call(b))
                    if ctx.cancel.is_set():  # Stop: finish this step, answer the rest as skipped, then end
                        break
            except BudgetExceeded:  # a tool's own model call hit the $ stop
                self.stopped = "budget"
                return
            done = {r["tool_use_id"] for r in results}
            skipped = [b for b in calls if b["id"] not in done]
            results += [_error(str(b["id"]), "Skipped: the user pressed Stop.") for b in skipped]
            self.messages.append({"role": "user", "content": results})
            if self.cant is not None or self.question:
                self.reply_now = True


def _error(call_id: str, text: str) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": True}


async def _scope_labels(ctx: ToolContext) -> dict[Any, str]:
    out = {}
    for s in await ctx.store.list_searches(ctx.chat_id):
        scope = await ctx.store.get_scope(s.scope_id) if s.scope_id else None
        if scope is not None:
            out[s.id] = scope.label
    return out


async def run_message(
    ctx: ToolContext,
    steps: StepRecorder,
    text: str,
    history: list[Message],
    registry: ToolRegistry | None = None,
) -> FinalData:
    """Runs one agent turn and emits its `final` event. Raises LLMUnavailable when Anthropic cannot be reached."""
    t0 = time.monotonic()
    egg = await easter_egg(ctx, text)  # "find Waldo" (Linus 5 Nov): answered without the agent; else no change
    if egg is not None:
        return egg
    turn = Turn(ctx, steps, registry or registry_for(ctx.agent))
    searches = await ctx.store.list_searches(ctx.chat_id)
    ctx.handles.update({s.handle: s.id for s in searches})
    chat = await ctx.store.get_chat(ctx.chat_id, ctx.user_id)
    clicked = ctx.search_id  # the UI attached it (rule 2)
    active = clicked or (chat.active_search_id if chat else None)
    if clicked is not None:
        await ctx.store.set_active_search(ctx.chat_id, clicked)
    ctx.search_id = active
    state = chat_state(history, searches, await _scope_labels(ctx), active, clicked)
    turn.messages.append({"role": "user", "content": [{"type": "text", "text": user_turn(state, text)}]})
    log.info(
        "v2 message started",
        extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "message_id": str(ctx.message_id), "searches": len(searches),
               "clicked": str(clicked) if clicked else None, "prompt_version": prompt_version(),
               "agent": ctx.agent.value},
    )  # fmt: skip
    if searches:
        await turn.searches_event()
    await turn.run()
    final = await build_final(turn, time.monotonic() - t0)
    await ctx.events.emit(EventType.final, final)
    log.info(
        "v2 message finished",
        extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "kind": final.kind.value, "model_calls": turn.calls,
               "usd": final.cost_usd, "s": final.elapsed_s, "stopped": turn.stopped or None},
    )  # fmt: skip
    return final


SCOPE_FAILED = frozenset(
    {ToolStatus.error, ToolStatus.refused, ToolStatus.unresolved, ToolStatus.not_supported, ToolStatus.needs_polygon}
)
_MD = re.compile(r"[*_`>#\s]+$|^[\s>*_`#-]+")


def asks_user(text: str, paragraphs: int = 3) -> bool:
    """The reply ends by asking the user something: a line of its last paragraphs ends in "?" (markdown stripped), e.g.
    "Which one do you mean?" followed by a bullet list of candidates and an offer."""
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    lines = [_MD.sub("", ln) for p in paras[-paragraphs:] for ln in p.splitlines()]
    return any(ln.rstrip(")").endswith("?") for ln in lines if ln)


STOPPED_TEXT = {
    "cancel": "Stopped as you asked.",
    "budget": "I stopped here: this message reached its time or cost limit.",
    "refusal": "I can't help with this request.",
}


async def build_final(turn: Turn, elapsed_s: float) -> FinalData:
    """The final message: the model's text, plus the facts code knows (scope line, what changed, a new search)."""
    ctx = turn.ctx
    facts = None if ctx.cancel.is_set() else await finalize(ctx)
    text = turn.text or STOPPED_TEXT.get(turn.stopped, "")
    if turn.stopped in STOPPED_TEXT and turn.text and turn.stopped != "cancel":
        text = f"{turn.text}\n\n{STOPPED_TEXT[turn.stopped]}"
    rounds_now = []
    if facts is not None:
        rounds = await ctx.store.list_rounds(facts.search_id)
        rounds_now = [r for r in rounds if r.message_id == ctx.message_id]
        if facts.changed is None and len(rounds_now) >= 2:  # a refine in the same message changed the first round
            facts.changed = changed_line(rounds_now[-2], rounds_now[-1])
        for line in (facts.new_search_note, facts.changed):
            if line and line not in text:
                text = f"{text}\n\n{line}".strip()
    for line in turn.scope_changes:  # a narrowed or changed area is always named
        if line not in text:
            text = f"{text}\n\n{line}".strip()
    shown = bool(rounds_now) or turn.shown or bool(facts and facts.auto_shown)
    if ctx.cancel.is_set():
        kind = FinalKind.cancelled
    elif turn.cant is not None:
        kind = FinalKind.cant_answer
    elif turn.question or (not shown and asks_user(text)):
        kind = FinalKind.question
    elif shown:  # a round was shown in this message (also a show-only follow-up, or code's auto-show)
        kind = FinalKind.results
    elif turn.stopped == "budget":
        kind = FinalKind.cant_answer
    else:
        kind = FinalKind.reply
    reason = turn.cant[0] if turn.cant else (CantAnswerReason.budget if kind is FinalKind.cant_answer else None)
    if turn.cant and not turn.text and turn.cant[1]:
        text = turn.cant[1]
    if turn.question and not turn.text and turn.candidates:
        text = "Which one do you mean: " + " or ".join(turn.candidates[:5]) + "?"
    if facts is not None and facts.new_search:
        await turn.searches_event(opened=facts.search_id)
    await turn.cost_event()
    return FinalData(
        kind=kind, text=text or "Done.", search_id=facts.search_id if facts else ctx.search_id, reason_code=reason,
        scope_line=facts.scope_line if facts else None, changed=facts.changed if facts else None,
        new_search=bool(facts and facts.new_search), cost_usd=round(await ctx.meter.message_usd(ctx.message_id), 4),
        elapsed_s=round(elapsed_s, 1),
    )  # fmt: skip
