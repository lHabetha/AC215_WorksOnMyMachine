"""The `set_scope` tool (P30): opens or changes a search on whole index regions and says whether it is possible.

Code decides, not the model's memory (03-long-version "When to say I can't answer"):
- region terms resolve through the alias table (earthgrep_tools.aliases): countries, states, the other index regions,
  "lower 48", "everywhere" and named groups. A term the table does not know needs a polygon (status needs_polygon,
  or not_supported while AGENT_POLYGONS is off); a name with several meanings is ambiguous_place (ask the user).
- not possible (reply at once, reply_now): every term outside our 43 countries, fewer than MIN_SCOPE_CELLS cells,
  the model judged the thing invisible in yearly 10 m data, or a year we do not serve.
- partly outside ("Europe", "Kenya and Brazil"): the covered part is searched and the missing part is named.
- time (`kind`): newest = 2025; older_year = one of 2017-2024; change = what became (gained) or stopped being (lost)
  the thing between year_from and year (default 2025), answered by the change store at 40 m (a 320 m change is
  moved to 40 m with a warning). Code checks the years. A newest scope whose user words name another year warns.
- expected results come from the model (find_examples updates them later); potential results default to 100, max 500.
- whole-region scopes carry a simplified outline in `polygon` for the map (earthgrep_tools.region_outlines).
- a security slot exists and stays empty (flags [], action none).
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from earthgrep.agent_schemas import (
    CHANGE_RESOLUTIONS,
    MIN_SCOPE_CELLS,
    YEAR,
    YEARS,
    CantAnswerReason,
    Direction,
    EventType,
    Resolution,
    Scope,
    ScopeData,
    Search,
    TimeKind,
    ToolStatus,
    new_id,
)
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import ScanRule, scan_cells
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import Security, SetScopeIn, SetScopeOut
from earthgrep_agents.v2.tools.common import ToolFail, cold_warning, fail_result, load_search, scope_line
from earthgrep_tools import aliases, region_outlines

log = get_logger("agents")
_YEAR = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")
REASONS = {
    CantAnswerReason.outside_coverage: "{what} is outside the area I can search (43 countries in the Americas and "
    "Europe).",
    CantAnswerReason.too_few_cells: "The area is too small to search: {cells} cells at {res} m, at least {min} needed.",
    CantAnswerReason.not_visible: "This cannot be seen in yearly satellite embeddings at 10 m: {why}",
    CantAnswerReason.year_not_served: "I can search the years {first} to {last} only: {why}",
}


@dataclass
class Years:
    kind: TimeKind
    year: int
    year_from: int | None = None
    direction: Direction | None = None
    error: str | None = None  # why the years cannot be searched (year_not_served)


def years_of(inp: SetScopeIn) -> Years:
    """The scope's time from the input, checked against the years the service serves."""
    if inp.kind == "newest" or (inp.kind == "older_year" and inp.year == YEAR):
        return Years("newest", YEAR)
    if inp.kind == "older_year":
        if inp.year is None:
            return Years("older_year", YEAR, error="no year given for an older-year search.")
        if inp.year not in YEARS:
            return Years("older_year", inp.year, error=f"{inp.year} is not one of them.")
        return Years("older_year", inp.year)
    to = YEAR if inp.year is None else inp.year
    t = Years("change", to, inp.year_from, inp.direction)
    if inp.year_from is None:
        t.error = "a change needs the earlier year (year_from)."
    elif inp.year_from not in YEARS or to not in YEARS:
        t.error = f"{', '.join(str(y) for y in (inp.year_from, to) if y not in YEARS)} is not one of them."
    elif inp.year_from >= to:
        t.error = f"the earlier year ({inp.year_from}) must come before the later one ({to})."
    return t


def scope_label(labels: list[str]) -> str:
    """'Massachusetts', 'Massachusetts and Rhode Island', 'New England, Quebec and 3 more'."""
    if len(labels) <= 2:
        return " and ".join(labels)
    if len(labels) <= 3:
        return f"{', '.join(labels[:-1])} and {labels[-1]}"
    return f"{', '.join(labels[:2])} and {len(labels) - 2} more"


def time_fields(t: Years) -> dict[str, Any]:
    """The Search / Scope fields of a time."""
    return {"time_kind": t.kind, "year": t.year, "year_from": t.year_from, "direction": t.direction}


def other_year(words: str) -> int | None:
    """A year other than 2025 named in the user's words ("solar farms in 2019"), else None."""
    years = [int(y) for y in _YEAR.findall(words) if int(y) != YEAR]
    return years[0] if years else None


class SetScopeTool:
    name = "set_scope"
    input_model = SetScopeIn
    output_model = SetScopeOut

    async def run(self, ctx: ToolContext, inp: SetScopeIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, SetScopeOut, f, search_id=inp.search_id)

    async def _search(self, ctx: ToolContext, inp: SetScopeIn) -> tuple[Search, list[str]]:
        warnings: list[str] = []
        if inp.search_id == "new":
            s = await ctx.store.open_search(ctx.chat_id, inp.title, inp.concept_card)
            ctx.handles[s.handle] = s.id
        else:
            s = (await load_search(ctx, inp.search_id, need_scope=False)).search
            fields: dict[str, object] = {"title": inp.title}
            if s.rounds and s.concept_card and s.concept_card != inp.concept_card:
                warnings.append("concept card kept: it stays fixed once a search has rounds; open a new search")
            else:
                fields["concept_card"] = inp.concept_card
            s = await ctx.store.update_search(s.id, **fields)
        ctx.search_id = s.id
        return s, warnings

    async def _run(self, ctx: ToolContext, inp: SetScopeIn) -> ToolResult:
        search, warnings = await self._search(ctx, inp)
        t = years_of(inp)
        if t.kind == "change" and int(inp.resolution_m) not in CHANGE_RESOLUTIONS:
            warnings.append(f"change searches run at {CHANGE_RESOLUTIONS[0]} m: resolution set to that")
            inp = inp.model_copy(update={"resolution_m": Resolution(CHANGE_RESOLUTIONS[0])})
        res = int(inp.resolution_m)
        if inp.kind == "newest" and (inp.year not in (None, YEAR) or inp.year_from is not None):
            warnings.append(
                "kind newest ignores year and year_from: this scope is 2025; for another year use kind older_year, "
                "for a change kind change"
            )
        if t.kind == "newest" and (y := other_year(inp.user_words)) is not None:
            warnings.append(
                f"the user named {y}: this scope is {YEAR}; if they mean {y}, call set_scope again with kind "
                "older_year (one year) or change (since / between years)"
            )
        matches = aliases.resolve_all(inp.regions)
        unknown = [m.term for m in matches if m.status == "unknown"]
        ambiguous = [m for m in matches if m.status == "ambiguous"]
        outside = [m for m in matches if m.status == "outside"]
        found = [m for m in matches if m.status == "regions"]
        missing = [x for m in found + outside for x in m.missing]
        out = {
            "search_id": search.handle, "potential_results": inp.potential_results, "security": Security(),
            "kind": t.kind, "year": t.year, "year_from": t.year_from, "direction": t.direction,
        }  # fmt: skip

        async def done(status: ToolStatus, nxt: str, reply_now: bool = False, **fields: object) -> ToolResult:
            o = SetScopeOut.model_validate(
                out | fields | {"status": status, "next": nxt, "budget": await ctx.budget(), "warnings": warnings}
            )
            log.info(
                "v2 set_scope",
                extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "status": status.value,
                       "terms": inp.regions, "regions": o.regions[:20], "cells": o.cells},
            )  # fmt: skip
            summary = f"{status.value}: {o.scope_line or o.reason or ', '.join(inp.regions)}"[:200]
            return ToolResult(output=o, summary=summary, reply_now=reply_now, search_id=search.id)

        async def impossible(code: CantAnswerReason, reason: str, **fields: object) -> ToolResult:
            await self._save(ctx, search, inp, t, scope_label([m.label for m in found]) or ", ".join(inp.regions),
                             [], 0, 0.0, code, reason)  # fmt: skip
            return await done(
                ToolStatus.not_possible, "Answer the user now with the reason and the nearest question you can "
                "answer; do not search.", reply_now=True, search_possible=False, reason_code=code, reason=reason,
                **fields,
            )  # fmt: skip

        if t.error:
            why = REASONS[CantAnswerReason.year_not_served].format(first=YEARS[0], last=YEARS[-1], why=t.error)
            t = Years("newest", YEAR)  # the refused years live in the reason only, never on the search
            return await impossible(CantAnswerReason.year_not_served, why)
        if not inp.visible:
            why = inp.visible_reason.rstrip(".") + "."
            return await impossible(CantAnswerReason.not_visible, REASONS[CantAnswerReason.not_visible].format(why=why))
        # set_polygon builds on this search's resolution and result counts, so keep them before asking or polygons
        await ctx.store.update_search(
            search.id, resolution_m=inp.resolution_m, potential_results=inp.potential_results,
            expected_results=inp.expected_results, **time_fields(t),
        )  # fmt: skip
        if ambiguous:
            cands = [f"{m.term}: {o.label}" for m in ambiguous for o in m.options]
            return await done(
                ToolStatus.ambiguous_place, f"Ask the user which place they mean ({ambiguous[0].term!r}); then call "
                "set_scope again on this search.", reply_now=True, candidates=cands,
            )  # fmt: skip
        if unknown:
            if not ctx.settings.polygon_enabled:
                return await done(
                    ToolStatus.not_supported, f"Areas like {unknown[0]!r} (smaller than a state, or a theme) are not "
                    "supported yet: tell the user and offer the enclosing state or country.",
                    unresolved_terms=unknown, regions=[r for m in found for r in m.regions],
                )  # fmt: skip
            return await done(
                ToolStatus.needs_polygon, f"Call set_polygon on {search.handle} to build {', '.join(unknown)}"
                + (" together with the regions found" if found else "") + ".",
                unresolved_terms=unknown, regions=[r for m in found for r in m.regions],
            )  # fmt: skip
        if not found:
            what = " and ".join(m.label or m.term for m in outside)
            return await impossible(
                CantAnswerReason.outside_coverage, REASONS[CantAnswerReason.outside_coverage].format(what=what)
            )
        regions = aliases.compact([r for m in found for r in m.regions])
        cells = aliases.cell_estimate(regions, res)
        label = scope_label([m.label for m in found])
        if cells < MIN_SCOPE_CELLS:
            reason = REASONS[CantAnswerReason.too_few_cells].format(cells=cells, res=res, min=MIN_SCOPE_CELLS)
            return await impossible(CantAnswerReason.too_few_cells, reason, regions=regions, cells=cells)
        if missing:
            warnings.append(f"not covered, say so in the final message: {', '.join(dict.fromkeys(missing))}")
        if slow := cold_warning(regions):
            warnings.append(slow)
        scan = scan_cells(ScanRule.base, cells)  # the search service's rule; n until E1 measures it
        scope = await self._save(
            ctx,
            search,
            inp,
            t,
            label,
            regions,
            cells,
            1.0,
            None,
            None,
            scan,
            missing,
            await self._outline(ctx, regions),
        )
        nxt = "Find examples next (find_examples, OSM first)."
        if inp.expected_results is None:
            nxt = "Find examples next (find_examples, OSM first); their count in the scope sets the expected results."
        if t.kind == "older_year":
            nxt += f" The search keeps the examples that already existed in {t.year}."
        elif t.kind == "change":  # which examples count depends on the search method (search doc)
            nxt += " How the change is searched (method, rank, `was`) is your choice in search."
        return await done(
            ToolStatus.ok, nxt, search_possible=True, scope_line=scope_line(scope), regions=regions, cells=cells,
            scan_cells=scan, coverage=1.0, expected_results=inp.expected_results,
        )  # fmt: skip

    async def _outline(self, ctx: ToolContext, regions: list[str]) -> dict[str, Any] | None:
        """The map's dashed line. Only for drawing: a scope without one still searches."""
        try:
            return await asyncio.to_thread(region_outlines.outline, regions)
        except Exception as e:
            log.warning("v2 scope outline failed", extra={"run_id": ctx.run_id, "error": str(e)[:200]})
            return None

    async def _save(
        self, ctx: ToolContext, search: Search, inp: SetScopeIn, t: Years, label: str, regions: list[str], cells: int,
        coverage: float, code: CantAnswerReason | None, reason: str | None, scan: int | None = None,
        missing: list[str] | None = None, outline: dict[str, Any] | None = None,
    ) -> Scope:  # fmt: skip
        possible = code is None
        scope = Scope(
            id=new_id(), search_id=search.id, kind="regions", label=label, regions=regions, polygon=outline,
            recipe={"strategy": "aliases", "terms": inp.regions, "missing": missing or []},
            resolution_m=inp.resolution_m, **time_fields(t), cells=cells, scan_cells=scan, coverage=coverage,
            expected_results=inp.expected_results, potential_results=inp.potential_results,
            search_possible=possible, reason_code=code, reason=reason, created_at=datetime.now(UTC),
        )  # fmt: skip
        await ctx.store.add_scope(scope)
        await ctx.store.update_search(
            search.id, scope_id=scope.id, resolution_m=inp.resolution_m, potential_results=inp.potential_results,
            expected_results=inp.expected_results, search_possible=possible, reason_code=code, **time_fields(t),
        )  # fmt: skip
        await ctx.events.emit(EventType.scope, ScopeData(search_id=search.id, scope=scope))
        return scope
