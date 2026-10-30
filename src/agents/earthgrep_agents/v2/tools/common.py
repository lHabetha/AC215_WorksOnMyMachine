"""Helpers every v2 tool shares (agents 5, 6, 7): load a search by handle, refuse or fail with the tool's own output
model, place refs (e7, r2.15), the scope line and the "changed since" line.

A tool raises ToolFail anywhere in its run and turns it into its output with `fail_result`, so every answer, also a
refusal, still ends with status, next and budget.
"""

from dataclasses import dataclass
from uuid import UUID

from earthgrep.agent_schemas import Gate, Place, PlaceOrigin, Round, Scope, Search, SearchType, ToolStatus
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ToolOut


class ToolFail(Exception):
    """Ends a tool call early: status error or refused (with the gate), a short reason and what to do instead."""

    def __init__(self, status: ToolStatus, message: str, next: str, gate: Gate | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.next = next
        self.gate = gate


async def fail_result[O: ToolOut](ctx: ToolContext, out: type[O], fail: ToolFail, **fields: object) -> ToolResult:
    """The tool's own output model with only the required fields filled (a gate refusal or an error)."""
    o = out.model_validate(
        {"status": fail.status, "next": fail.next[:300], "budget": await ctx.budget(), "gate": fail.gate} | fields
    )
    o.warnings.append(fail.message)
    return ToolResult(output=o, summary=f"{fail.status.value}: {fail.message}"[:200])


@dataclass
class Loaded:
    search: Search
    scope: Scope | None


async def load_search(ctx: ToolContext, handle: str, need_scope: bool = True) -> Loaded:
    """s1 -> the search of this chat (ctx.handles first, else the store). need_scope: refuse (G1) without a scope
    or when set_scope said the search is not possible."""
    sid: UUID | None = ctx.handles.get(handle)
    if sid is None:
        sid = next((s.id for s in await ctx.store.list_searches(ctx.chat_id) if s.handle == handle), None)
    search = await ctx.store.get_search(sid) if sid else None
    if search is None or search.chat_id != ctx.chat_id:
        raise ToolFail(ToolStatus.error, f"no search {handle} in this chat", "Use a handle from the search list.")
    scope = await ctx.store.get_scope(search.scope_id) if search.scope_id else None
    if need_scope and scope is None:
        raise ToolFail(ToolStatus.refused, "no scope yet", f"Call set_scope for {handle} first.", Gate.G1)
    if need_scope and scope is not None and not scope.search_possible:
        raise ToolFail(
            ToolStatus.refused, f"search not possible: {scope.reason or scope.reason_code}",
            "Answer the user now with the reason.", Gate.G1,
        )  # fmt: skip
    return Loaded(search, scope)


def example_refs(places: list[Place]) -> dict[UUID, str]:
    """e1, e2, ... for the search's examples (accepted or not) in the order they were added."""
    ex = sorted((p for p in places if p.origin is PlaceOrigin.example), key=lambda p: p.created_at)
    return {p.id: f"e{i}" for i, p in enumerate(ex, 1)}


def result_ref(round_n: int, rank: int) -> str:
    return f"r{round_n}.{rank}"


def scope_line(scope: Scope) -> str:
    """'63 US national parks · 2025 · 40 m': what the final message and the show event repeat."""
    return f"{scope.label} · {scope.year} · {int(scope.resolution_m)} m"


def changed_line(prev: Round | None, cur: Round, added_sources: set[str] | None = None) -> str | None:
    """What a round changed against the one before, built from the data: 'Changed since round 1: LR on 64 labels;
    3 new examples (wikidata)'. None for a first round."""
    if prev is None:
        return None
    parts: list[str] = []
    if cur.type is SearchType.refine:
        parts.append(f"LR on {cur.label_count} labels" + ("" if prev.type is SearchType.refine else " (was initial)"))
    elif prev.type is not cur.type:
        parts.append(f"{cur.type.value} search instead of {prev.type.value}")
    added = set(cur.example_ids) - set(prev.example_ids)
    removed = set(prev.example_ids) - set(cur.example_ids)
    if added:
        src = f" ({', '.join(sorted(added_sources))})" if added_sources else ""
        parts.append(f"{len(added)} new example{'s' * (len(added) > 1)}{src}")
    if removed:
        parts.append(f"{len(removed)} example{'s' * (len(removed) > 1)} dropped")
    if cur.check_bias is not prev.check_bias:
        parts.append(f"check bias {cur.check_bias.value}")
    if cur.scope_id != prev.scope_id:
        parts.append("new scope")
    if cur.resolution_m != prev.resolution_m:
        parts.append(f"{int(cur.resolution_m)} m instead of {int(prev.resolution_m)} m")
    if cur.potential_results != prev.potential_results:
        parts.append(f"{cur.potential_results} potential results instead of {prev.potential_results}")
    return f"Changed since round {prev.n}: " + ("; ".join(parts) if parts else "nothing")
