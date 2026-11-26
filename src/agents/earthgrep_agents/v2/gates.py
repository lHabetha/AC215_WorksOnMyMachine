"""Hard rules in code (P29): gates G1-G7 that the loop runs before every Earthgrep tool call, and the per-message
budget phase. A gate returns None (passes), a refusal (the tool does not run; the model gets the tool's output with
status=refused, the gate, the reason and what to do instead) or a warning (the tool runs; the message joins
`warnings`). Only G6 and G3's thin negatives warn. Web search, web fetch and a plain reply are never gated.

    G1  nothing before a scope: while the chat has no search only set_scope(search_id="new"); find_examples, search,
        check and show need a scope that is possible
    G2  an initial search needs >= 3 accepted examples
    G3  refine needs >= 3 positives (accepted examples + yes results); fewer than 5 checked negatives only warns
    G4  no round identical to an earlier one (search.plan_fingerprint)
    G5  a follow-up on an earlier search runs find_feedback (record, then an accepted diagnosis) before any change;
        look needs none (it reads, and its relabel rests on the agent's own image of the place from this message)
    G6  warning only: 3 example rounds or 45 s before the first search
    G7  per message: at most 3 refine rounds; from 18 min only show; at 20 min or $2 nothing. A check that already
        started always finishes: gates only run before a call.
"""

from enum import StrEnum
from uuid import UUID

from earthgrep.agent_schemas import (
    G6_EXAMPLE_ROUNDS,
    G6_SECONDS,
    MAX_REFINE_ROUNDS_PER_MESSAGE,
    MIN_EXAMPLES,
    THIN_NEGATIVES,
    Gate,
    PlaceOrigin,
    Search,
    SearchType,
    ToolStatus,
)
from earthgrep.chats import latest_labels
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import GateCheck, GateVerdict, ToolContext, ToolResult
from earthgrep_agents.v2.schemas import TOOLS, SearchIn, ToolIn
from earthgrep_agents.v2.tools.common import ToolFail, fail_result
from earthgrep_agents.v2.tools.find_feedback import diagnosis_accepted
from earthgrep_agents.v2.tools.search import accepted_examples, kept_way, plan_fingerprint

log = get_logger("agents")

NEEDS_SCOPE = {"find_examples", "search", "check", "show", "make_file"}
READS_ONLY = {"find_feedback", "look", "make_file"}  # change no search: G5 lets them through on an earlier search
WRAP_UP_TOOLS = {"show", "make_file"}  # still allowed while wrapping up (G7)
NO_SEARCH = {"massgis_look", "parcel_info"}  # take coordinates, not a search: G1 lets them run in a chat without one


class Phase(StrEnum):
    """Where the message stands on G7: the loop writes the final message at wrap_up and stops at stop."""

    run = "run"
    wrap_up = "wrap_up"  # from settings.wrap_up_s (18 min): only show, then the final message
    stop = "stop"  # settings.message_wall_s (20 min) or settings.message_budget_usd ($2): no more tools


async def phase(ctx: ToolContext) -> Phase:
    s = ctx.settings
    if ctx.elapsed_s() >= s.message_wall_s or await ctx.meter.message_usd(ctx.message_id) >= s.message_budget_usd:
        return Phase.stop
    return Phase.wrap_up if ctx.elapsed_s() >= s.wrap_up_s else Phase.run


async def _target(ctx: ToolContext, inp: ToolIn) -> Search | None:
    handle = getattr(inp, "search_id", None)
    sid: UUID | None = ctx.handles.get(handle) if handle else None
    if sid is None and handle and handle != "new":
        sid = next((s.id for s in await ctx.store.list_searches(ctx.chat_id) if s.handle == handle), None)
    return await ctx.store.get_search(sid) if sid else None


def _refuse(gate: Gate, message: str, next: str) -> GateVerdict:
    return GateVerdict(gate=gate, refuse=True, message=message, next=next)


class G1:
    gate = Gate.G1

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        if tool in NO_SEARCH:
            return None
        if not await ctx.store.list_searches(ctx.chat_id):
            if tool == "set_scope" and getattr(inp, "search_id", None) == "new":
                return None
            return _refuse(Gate.G1, "this chat has no search yet", 'Open one with set_scope(search_id="new").')
        search = await _target(ctx, inp)
        if search is None or tool not in NEEDS_SCOPE:
            return None  # unknown handles: the tool answers error
        scope = await ctx.store.get_scope(search.scope_id) if search.scope_id else None
        if scope is None:
            return _refuse(Gate.G1, f"{search.handle} has no scope yet", f"Call set_scope for {search.handle} first.")
        if not scope.search_possible:
            why = scope.reason or (scope.reason_code.value if scope.reason_code else "not possible")
            return _refuse(Gate.G1, f"the search is not possible: {why}", "Answer the user now with the reason.")
        return None


class G2G3:
    """G2 for initial, G3 for refine (positives; thin negatives warn)."""

    gate = Gate.G2

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        if not isinstance(inp, SearchIn) or (search := await _target(ctx, inp)) is None:
            return None
        places = await ctx.store.get_places(search.id)
        examples = len(accepted_examples(places))
        if inp.type is SearchType.initial and examples < MIN_EXAMPLES:
            return _refuse(
                Gate.G2, f"{examples} accepted examples, an initial search needs {MIN_EXAMPLES}",
                "Collect more examples with find_examples.",
            )  # fmt: skip
        if inp.type is not SearchType.refine:
            return None
        results = {p.id for p in places if p.origin is PlaceOrigin.result}
        latest = [
            lab for pid, lab in latest_labels(await ctx.store.labels_for_search(search.id)).items() if pid in results
        ]
        pos = examples + sum(lab.score > 0 for lab in latest)
        neg = sum(lab.score <= -0.5 for lab in latest)
        if pos < MIN_EXAMPLES:
            return _refuse(
                Gate.G3, f"{pos} positives (examples and yes results), refine needs {MIN_EXAMPLES}",
                "Collect more examples with find_examples, or check more results.",
            )  # fmt: skip
        if neg < THIN_NEGATIVES:
            msg = f"only {neg} checked negatives: LR leans on background cells"
            return GateVerdict(
                gate=Gate.G3, refuse=False, message=msg, next="Say in the final message that labels are thin."
            )
        return None


class G4:
    gate = Gate.G4

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        if not isinstance(inp, SearchIn) or (search := await _target(ctx, inp)) is None:
            return None
        if search.time_kind == "change":  # a plain refine keeps the latest change round's way, as the tool does
            inp, _ = await kept_way(ctx.store, search.id, inp)
        fp = await plan_fingerprint(
            ctx.store, search.id, inp.type, inp.was, inp.was_year, inp.was_not, inp.method, inp.rank
        )
        same = next((r for r in await ctx.store.list_rounds(search.id) if r.fingerprint == fp), None)
        if fp is None or same is None:
            return None
        return _refuse(
            Gate.G4, f"identical to round {same.n}",
            "Change something real first: new examples, a differently biased check, the scope, the type, or on a "
            "change search another method, rank or `was`.",
        )  # fmt: skip


async def is_follow_up(ctx: ToolContext, search: Search) -> bool:
    """The search existed before this message: it was created before the agent message, or has rounds or steps of
    another message."""
    msg = next((m for m in await ctx.store.list_messages(ctx.chat_id) if m.id == ctx.message_id), None)
    if msg is not None and search.created_at < msg.created_at:
        return True
    if any(r.message_id not in (None, ctx.message_id) for r in await ctx.store.list_rounds(search.id)):
        return True
    return any(s.message_id not in (None, ctx.message_id) for s in await ctx.store.steps_for_search(search.id))


class G5:
    gate = Gate.G5

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        if tool in READS_ONLY or (search := await _target(ctx, inp)) is None:
            return None
        if not await is_follow_up(ctx, search) or await diagnosis_accepted(ctx.store, ctx.message_id, search.id):
            return None
        return _refuse(
            Gate.G5, f"{search.handle} is an earlier search: read its record and diagnose first",
            f"Call find_feedback(search_id={search.handle!r}), then again with your diagnosis.",
        )  # fmt: skip


class G6:
    """Warning only: the agent goes on until it is happy with the examples."""

    gate = Gate.G6

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        if tool != "find_examples" or (search := await _target(ctx, inp)) is None or search.rounds:
            return None
        done = sum(s.name == "find_examples" for s in await ctx.store.steps_for_search(search.id))
        if done < G6_EXAMPLE_ROUNDS and ctx.elapsed_s() < G6_SECONDS:
            return None
        msg = f"{done} example rounds and {ctx.elapsed_s():.0f} s before the first search"
        return GateVerdict(gate=Gate.G6, refuse=False, message=msg, next="Search once the examples are good enough.")


class G7:
    gate = Gate.G7

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        p = await phase(ctx)
        if p is Phase.stop:
            return _refuse(Gate.G7, "the message's time or money is used up", "Write the final message now.")
        if p is Phase.wrap_up and tool not in WRAP_UP_TOOLS:
            return _refuse(Gate.G7, "wrapping up (18 min)", "Show the results you have, then write the final message.")
        if (
            isinstance(inp, SearchIn)
            and inp.type is SearchType.refine
            and ctx.refine_rounds >= MAX_REFINE_ROUNDS_PER_MESSAGE
        ):
            return _refuse(
                Gate.G7, f"{MAX_REFINE_ROUNDS_PER_MESSAGE} refine rounds in this message already",
                "Show the best round and offer to refine more in the next message.",
            )  # fmt: skip
        return None


class G8:
    """The chat's agent covers one area only (v2/agents.py; the Massachusetts agent: US-MA): a set_scope whose region
    terms name index regions outside it is refused before it opens or changes a search. Terms that need a polygon
    pass here; the Massachusetts agent's set_polygon refuses a polygon outside its area after building it."""

    gate = Gate.G8

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None:
        from earthgrep_agents.v2.agents import OUTSIDE_MA, area_regions

        allowed = area_regions(ctx.agent)
        if allowed is None or tool != "set_scope":
            return None
        from earthgrep_tools import aliases

        terms = [str(t) for t in getattr(inp, "regions", [])]
        outside = [m.term for m in aliases.resolve_all(terms)
                   if m.status == "outside" or (m.status == "regions" and not set(m.regions) <= allowed)]  # fmt: skip
        if not outside:
            return None
        return _refuse(Gate.G8, f"{OUTSIDE_MA[0]} ({', '.join(outside[:5])})", OUTSIDE_MA[1])


GATES: tuple[GateCheck, ...] = (G7(), G8(), G1(), G5(), G2G3(), G4(), G6())


def default_gates() -> list[GateCheck]:
    """The gates the loop runs before every Earthgrep tool call, in order (the loop may also use run_gates)."""
    return list(GATES)


async def run_gates(ctx: ToolContext, tool: str, inp: ToolIn) -> tuple[GateVerdict | None, list[GateVerdict]]:
    """The first refusal (None = the tool may run) and every warning, in gate order. Non-Earthgrep tools pass."""
    if tool not in TOOLS:
        return None, []
    warnings: list[GateVerdict] = []
    for g in default_gates():
        v = await g(ctx, tool, inp)
        if v is None:
            continue
        if v.refuse:
            log.info(
                "v2 gate refused",
                extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "tool": tool, "gate": v.gate.value,
                       "why": v.message},
            )  # fmt: skip
            return v, warnings
        warnings.append(v)
    return None, warnings


async def refusal_result(ctx: ToolContext, tool: str, inp: ToolIn, v: GateVerdict) -> ToolResult:
    """A refusal as the tool's own output (status=refused, gate, reason in warnings, next), for the model."""
    fail = ToolFail(ToolStatus.refused, v.message, v.next, v.gate)
    out = TOOLS[tool][1]
    fields = {"search_id": getattr(inp, "search_id", "new")} if "search_id" in out.model_fields else {}
    return await fail_result(ctx, out, fail, **fields)
