"""Helpers every v2 tool shares (agents 5, 6, 7): load a search by handle, refuse or fail with the tool's own output
model, place refs (e7, r2.15) and resolving them, the scope line and the "changed since" line.

A tool raises ToolFail anywhere in its run and turns it into its output with `fail_result`, so every answer, also a
refusal, still ends with status, next and budget.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import UUID

from earthgrep import coverage
from earthgrep.agent_schemas import (
    Direction,
    Gate,
    Round,
    Scope,
    Search,
    SearchType,
    ToolStatus,
    layer_name,
    years_text,
)
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import ScopeCreate, VectorsCellsRequest
from earthgrep.showing import example_refs as example_refs
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ToolOut

log = get_logger("agents")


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


def result_ref(round_n: int, rank: int) -> str:
    return f"r{round_n}.{rank}"


def resolve_refs(refs: list[str], examples: dict[UUID, str], rounds: dict[int, dict[int, UUID]]) -> list[UUID]:
    """e7 / r2.15 -> place ids, in order without repeats. `examples`: example_refs(); `rounds`: round n -> rank -> place
    id. An unknown ref fails the call."""
    by_ref = {v: k for k, v in examples.items()}
    out: list[UUID] = []
    bad: list[str] = []
    for ref in refs:
        pid = by_ref.get(ref)
        if pid is None and ref.startswith("r") and "." in ref:
            n, rank = ref[1:].split(".", 1)
            pid = rounds.get(int(n), {}).get(int(rank)) if n.isdigit() and rank.isdigit() else None
        if pid is None:
            bad.append(ref)
        else:
            out.append(pid)
    if bad:
        raise ToolFail(ToolStatus.error, f"unknown refs {bad[:5]}", "Use e7 (example 7) or r2.15 (round 2, rank 15).")
    return list(dict.fromkeys(out))


def scope_line(scope: Scope) -> str:
    """'63 US national parks · 2025 · 40 m', 'Maine · 2020 → 2025 · 40 m': what the final message and the show event
    repeat. A scope touching the cold tier (docs/hot-cold-tiers.md) ends in ' · slower: outside the default area'."""
    line = f"{scope.label} · {years_text(scope.year, scope.year_from, scope.direction)} · {int(scope.resolution_m)} m"
    return line + COLD_SUFFIX if cold_countries_of(scope.regions) else line


COLD_SUFFIX = " · slower: outside the default area"


def cold_countries_of(regions: list[str]) -> list[str]:
    """English names of the cold countries (earthgrep.coverage) among compact region ids ("ALL", "CA", "US-MA"): their
    data is read from S3 on demand, so a search there takes longer."""
    from earthgrep_tools import aliases
    from earthgrep_tools.states import COUNTRY_NAMES

    try:
        ids = aliases.expand(list(regions))
    except KeyError:
        ids = list(regions)
    codes = dict.fromkeys(coverage.country_of(r) for r in ids if coverage.is_cold(r))
    return [COUNTRY_NAMES.get(c, c) for c in codes]


def cold_warning(regions: list[str]) -> str | None:
    """The set_scope / set_polygon warning for a scope with cold regions, or None."""
    names = cold_countries_of(regions)
    if not names:
        return None
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    return (
        f"{shown}: {coverage.COLD_NOTE}. Tell the user now, in one short sentence, that this search is outside the "
        "default area and takes longer (then search as usual), and say it again in the final message."
    )


class RoundTime(TypedDict):
    year: int
    year_from: int | None
    direction: Direction | None


def round_time(rnd: Round) -> RoundTime:
    """The RoundData fields of a round's years: year, and for a change round year_from and direction."""
    return {"year": rnd.year, "year_from": rnd.year_from, "direction": rnd.change.direction if rnd.change else None}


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


async def ensure_search_scope(ctx: ToolContext, scope: Scope, force: bool = False) -> str | None:
    """The search service's mask id for a polygon scope; the stored GeoJSON is posted again when the service lost
    the id (a new build or a wiped instance store: GET answers 404) or when `force` (a scan answered 422). Same
    polygon + layer + build = the same id, so nothing needs saving. None for whole-region scopes."""
    if scope.kind != "polygon" or not scope.polygon:
        return None
    if not force and scope.search_scope_id and await ctx.search.get_scope(scope.search_scope_id) is not None:
        return scope.search_scope_id
    info = await ctx.search.create_scope(
        ScopeCreate(geometry=scope.polygon, layer=layer_name(scope.resolution_m), name=scope.label)
    )
    log.info(
        "v2 scope re-posted",
        extra={"run_id": ctx.run_id, "scope": str(scope.id), "old": scope.search_scope_id, "scope_id": info.scope_id},
    )  # fmt: skip
    return info.scope_id


async def scan_in_scope[T](ctx: ToolContext, scope: Scope, scan: Callable[[str | None], Awaitable[T]]) -> T:
    """Runs a scan with the scope's live mask id; when the box no longer knows the mask (422 "unknown scope_id",
    e.g. after a restart) posts the polygon again once and retries. Other 422s (too much data, ...) fail at once."""
    sid = await ensure_search_scope(ctx, scope)
    try:
        return await scan(sid)
    except SearchError as e:
        if e.status != 422 or scope.kind != "polygon" or "unknown scope_id" not in str(e):
            raise
        return await scan(await ensure_search_scope(ctx, scope, force=True))


def vectors_key(req: VectorsCellsRequest) -> str:
    """The same question to POST /v1/vectors whatever the order of its points and outlines (the answer's items are
    read by id, never by position): a hash of the request with both lists sorted by id."""
    d = req.model_dump(mode="json")
    for k in ("points", "polygons"):
        d[k] = sorted(d[k], key=lambda it: str(it.get("id")))
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def vectors(ctx: ToolContext, req: VectorsCellsRequest) -> dict[str, Any]:
    """POST /v1/vectors. With AGENT_REUSE_VECTORS, a request this message already sent is answered from its first
    answer (ctx.vectors): find_examples reads the examples' vectors for a change's years, and the search rounds after
    it read the same again (search.existed_in, change_lines). A layer's vectors do not change within a message, and
    a failed request is not kept. Callers only read the answer."""
    if not ctx.settings.reuse_vectors:
        return await ctx.search.vector_cells(req)
    key = vectors_key(req)
    if (kept := ctx.vectors.get(key)) is not None:
        return kept
    resp = await ctx.search.vector_cells(req)
    ctx.vectors[key] = resp
    return resp
