"""The `set_polygon` tool (P31): builds an area that is not a whole index region and makes it the search's mask.

Parts come from the OSM database (earthgrep_tools.scope_osm) by strategy: admin boundary, theme recipe per country,
Wikidata cross-check (class items -> their OSM relations, "OSM n / Wikidata m"), PAD-US for US public land, or a
list of names from the web. scope_geom combines them (union, intersect, minus, buffer), clips them to the index and
measures them; the polygon goes to the search service (POST /v1/scopes) and its GeoJSON stays in the scopes table.

- AGENT_POLYGONS off, or the search service answers 501 (EARTHGREP_SCOPES off): not_supported.
- A part with several meanings: ambiguous_place with candidates (reply_now: ask the user).
- A part that finds nothing: unresolved; `next` names the strategy to try next.
- Nothing inside our index: not_possible (outside_coverage); fewer than MIN_SCOPE_CELLS cells: too_few_cells.
- expected_results is scaled from the previous whole-region scope by the share of its cells the polygon keeps.
- A search service scope id dies with a new build or a wiped instance store: ensure_search_scope() re-posts the
  stored GeoJSON (same polygon and layer give the same id until the build changes).
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Protocol

from earthgrep.agent_schemas import (
    MIN_SCOPE_CELLS,
    CantAnswerReason,
    EventType,
    Scope,
    ScopeData,
    Search,
    ToolStatus,
    layer_name,
    new_id,
)
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import ScanRule, ScopeCreate, scan_cells
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import PartFound, PolygonPart, SetPolygonIn, SetPolygonOut
from earthgrep_agents.v2.tools.common import ToolFail, cold_warning, fail_result, load_search, scope_line
from earthgrep_agents.v2.tools.common import ensure_search_scope as ensure_search_scope  # re-exported
from earthgrep_tools import aliases, scope_geom, scope_osm
from earthgrep_tools.scope_osm import PartGeom

log = get_logger("agents")
MAX_WIKIDATA_RELATIONS = 300
TOO_SPREAD = (
    "Split the area by state or country and search the part the user cares most about (say so), or use whole "
    "regions with set_scope."
)
NOT_SUPPORTED = "Tell the user areas smaller than a state are not supported yet; offer the enclosing state or country."
NEXT_STRATEGY = {
    "admin": "try the wikidata strategy (an item's OSM relation) or a web_list of names",
    "theme": "try the wikidata strategy (the class QID in this country), or padus for US public land",
    "padus": "try a theme recipe (OSM) or the wikidata strategy",
    "wikidata": "try a web_list of names found with web search",
    "web_list": "ask the user to name the area differently",
}


class ScopeDb(Protocol):
    """What set_polygon reads: scope_osm's fetchers on one connection (fakes in tests)."""

    async def admin(self, query: str, country: str | None, regions: list[str] | None) -> PartGeom: ...
    async def relation(self, osm_id: int) -> PartGeom: ...
    async def theme(self, theme: str, country: str | None) -> PartGeom: ...
    async def padus(
        self, codes: dict[str, list[str]], name: str | None, states: list[str] | None = None
    ) -> PartGeom: ...


class PgScopeDb:
    def __init__(self, conn: Any) -> None:
        self.conn = conn

    async def admin(self, query: str, country: str | None, regions: list[str] | None) -> PartGeom:
        return await scope_osm.fetch_admin(self.conn, query, country, regions)

    async def relation(self, osm_id: int) -> PartGeom:
        return await scope_osm.fetch_relation(self.conn, osm_id)

    async def theme(self, theme: str, country: str | None) -> PartGeom:
        return await scope_osm.fetch_theme(self.conn, theme, country)

    async def padus(self, codes: dict[str, list[str]], name: str | None, states: list[str] | None = None) -> PartGeom:
        return await scope_osm.fetch_padus(self.conn, codes, name, states)


@asynccontextmanager
async def osm_db() -> AsyncGenerator[ScopeDb]:
    """The OSM database of earthgrep_tools' settings (EARTHGREP_OSM_DSN, role osm_reader)."""
    import psycopg

    from earthgrep_tools.context import resolve

    s = resolve(None).settings
    if s.osm_dsn is None or not s.osm_dsn.get_secret_value():
        raise ToolFail(ToolStatus.not_supported, "no OSM database configured", "Tell the user polygons are not "
                       "available right now; offer the enclosing state or country.")  # fmt: skip
    try:
        conn = await psycopg.AsyncConnection.connect(
            s.osm_dsn.get_secret_value(), connect_timeout=s.osm_pg_connect_timeout_s, autocommit=True,
            options=f"-c statement_timeout={int(1000 * max(s.osm_pg_timeout_s, 60))}",
        )  # fmt: skip
    except psycopg.Error as e:
        raise ToolFail(ToolStatus.error, f"OSM database unreachable: {str(e).strip()[:120]}",
                       "Try once more; if it fails again, offer the enclosing state or country.") from e  # fmt: skip
    async with conn:
        yield PgScopeDb(conn)


# Offline areas for `make up` / e2e (EARTHGREP_FAKES=1, no PostGIS): rough boxes [verify], not real outlines.
FAKE_AREAS: dict[str, list[tuple[int, str, tuple[float, float, float, float]]]] = {
    "middlesex county": [(1832203, "US-MA", (-71.90, 42.16, -71.02, 42.74)),
                         (1832204, "US-NJ", (-74.63, 40.24, -74.20, 40.61)),
                         (1832205, "US-CT", (-72.75, 41.25, -72.32, 41.65))],
    "barnstable county": [(1832206, "US-MA", (-70.70, 41.50, -69.90, 42.10))],
    "worcester county": [(1832207, "US-MA", (-72.32, 42.00, -71.47, 42.73))],
    "suffolk county": [(1832208, "US-MA", (-71.20, 42.23, -70.92, 42.40)),
                       (1832209, "US-NY", (-73.50, 40.60, -71.85, 41.15))],
}  # fmt: skip
FAKE_PADUS = {"NP": (-68.45, 44.20, -68.10, 44.45)}  # roughly Acadia


class FakeScopeDb:
    """ScopeDb without a database: FAKE_AREAS by name (with candidates when several match), PAD-US NP, relations."""

    def _rel(self) -> dict[int, tuple[str, str, tuple[float, float, float, float]]]:
        return {i: (name, reg, bb) for name, rows in FAKE_AREAS.items() for i, reg, bb in rows}

    async def admin(self, query: str, country: str | None, regions: list[str] | None) -> PartGeom:
        from shapely.geometry import box

        key = " ".join(query.lower().split())
        rows = FAKE_AREAS.get(key) or FAKE_AREAS.get(f"{key} county") or []
        rows = [r for r in rows if not regions or r[1] in regions]
        if country:
            rows = [r for r in rows if r[1].startswith(f"{country.upper()}-")]
        if not rows:
            return PartGeom(0, note=f"no admin boundary named {query!r} (offline fake)")
        if len(rows) > 1:
            return PartGeom(len(rows), candidates=[f"{query} ({r}, osm_relation {i})" for i, r, _ in rows])
        i, reg, bb = rows[0]
        return PartGeom(1, box(*bb), note=f"{query} ({reg}, osm_relation {i}, offline fake)")

    async def relation(self, osm_id: int) -> PartGeom:
        from shapely.geometry import box

        got = self._rel().get(osm_id)
        return PartGeom(1, box(*got[2]), note=got[0]) if got else PartGeom(0, note=f"no relation {osm_id} (fake)")

    async def theme(self, theme: str, country: str | None) -> PartGeom:
        return PartGeom(0, note="themes need the OSM database (offline fake)")

    async def padus(self, codes: dict[str, list[str]], name: str | None, states: list[str] | None = None) -> PartGeom:
        from shapely.geometry import box

        hits = [FAKE_PADUS[c] for c in codes.get("designation", []) if c in FAKE_PADUS]
        return PartGeom(len(hits), box(*hits[0]) if hits else None, note="offline fake")


@asynccontextmanager
async def fake_osm_db() -> AsyncGenerator[ScopeDb]:
    yield FakeScopeDb()


def _within(query: str, country: str | None) -> tuple[str, str | None, list[str] | None]:
    """'Cook County, Illinois' -> ('Cook County', country, ['US-IL']): the part after the last comma narrows the
    search when the alias table knows it."""
    if "," not in query:
        return query, country, None
    name, rest = (x.strip() for x in query.rsplit(",", 1))
    m = aliases.resolve(rest)
    if m.status != "regions" or not m.regions:
        return query, country, None
    return name, country, aliases.expand(m.regions)


async def fetch_part(db: ScopeDb, p: PolygonPart) -> PartGeom:
    """One part by its strategy; an osm_relation always wins."""
    from earthgrep_tools.wikidata import wikidata_count

    country = p.country.upper() if p.country else None
    if p.osm_relation:
        return await db.relation(p.osm_relation)
    if p.strategy == "admin":
        name, country, regions = _within(p.query, country)
        return await db.admin(name, country, regions)
    if p.strategy == "theme":
        if not country:
            raise ToolFail(ToolStatus.error, "a theme needs a country", "Give the part's ISO country code.")
        return await db.theme(p.theme or p.query, country)
    if p.strategy == "padus":
        codes = scope_osm.recipe(p.theme, "US").padus or {} if p.theme else {}
        name, states = p.query, None
        if "," in p.query:  # "national parks, Utah" / "Zion, Utah": the part after the comma is a state
            name, rest = (x.strip() for x in p.query.rsplit(",", 1))
            states = scope_osm.state_codes([rest])
        return await db.padus(codes, None if codes else name, states)
    if p.strategy == "wikidata":
        if not country:
            raise ToolFail(ToolStatus.error, "wikidata needs a country", "Give the part's ISO country code.")
        wc = await wikidata_count(p.query, country)
        rels = [w.osm_relation for w in wc.places if w.osm_relation][:MAX_WIKIDATA_RELATIONS]
        got = [await db.relation(r) for r in rels]
        geoms = [g.geometry for g in got if g.geometry is not None]
        part = PartGeom(len(geoms), scope_geom.combine(geoms) if geoms else None)
        part.note = f"OSM {len(geoms)} / Wikidata {wc.count}" + (" (estimate)" if not wc.exact else "")
        return part
    # web_list: every name as an admin boundary or named area; names not found are listed
    got, missing = [], []
    for name in p.names or [p.query]:
        n, c, regions = _within(name, country)  # "Escambia County, Florida": the state narrows it, as in admin
        g = await db.admin(n, c, regions)
        (got if g.geometry is not None else missing).append((name, g))
    geoms = [g.geometry for _, g in got]
    part = PartGeom(len(geoms), scope_geom.combine(geoms) if geoms else None)
    part.note = f"{len(got)} of {len(got) + len(missing)} names found" + (
        f"; not found: {', '.join(n for n, _ in missing[:10])}" if missing else ""
    )
    return part


class SetPolygonTool:
    name = "set_polygon"
    input_model = SetPolygonIn
    output_model = SetPolygonOut

    def __init__(self, db: Any = None) -> None:
        self.db = (
            db  # () -> async context manager yielding a ScopeDb; None: fake_osm_db with EARTHGREP_FAKES, else osm_db
        )

    async def run(self, ctx: ToolContext, inp: SetPolygonIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, SetPolygonOut, f, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: SetPolygonIn) -> ToolResult:
        search = (await load_search(ctx, inp.search_id, need_scope=False)).search
        ctx.search_id = search.id
        if not ctx.settings.polygon_enabled:
            raise ToolFail(ToolStatus.not_supported, "polygon scopes are not switched on", NOT_SUPPORTED)
        if search.resolution_m is None:
            raise ToolFail(ToolStatus.refused, "no resolution yet", f"Call set_scope on {search.handle} first.")
        found: list[PartFound] = []
        geoms, cands, empty = [], [], []
        factory = self.db or (fake_osm_db if ctx.settings.fakes else osm_db)
        async with factory() as db:
            for p in inp.parts:
                g = await self._fetch(db, p)
                area = scope_geom.geodesic_area_km2(scope_geom.area_only(g.geometry)) if g.geometry is not None else 0
                found.append(PartFound(query=p.query, found=g.found, area_km2=round(area, 1), note=g.note))
                cands += g.candidates
                if g.candidates:
                    continue
                (geoms if g.geometry is not None else empty).append(g.geometry if g.geometry is not None else p)
        base: dict[str, Any] = {"search_id": search.handle, "parts": found}

        async def done(status: ToolStatus, nxt: str, reply_now: bool = False, **fields: Any) -> ToolResult:
            o = SetPolygonOut.model_validate(base | fields | {"status": status, "next": nxt,
                                                              "budget": await ctx.budget()})  # fmt: skip
            log.info(
                "v2 set_polygon",
                extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "status": status.value,
                       "parts": [f.model_dump() for f in found], "cells": o.cells, "coverage": o.coverage},
            )  # fmt: skip
            summary = f"{status.value}: {o.scope_line or o.reason or inp.label}"[:200]
            return ToolResult(output=o, summary=summary, reply_now=reply_now, search_id=search.id)

        if cands:
            return await done(ToolStatus.ambiguous_place, "Ask the user which of the candidates they mean; then "
                              "call set_polygon with its osm_relation.", reply_now=True, candidates=cands)  # fmt: skip
        if empty:
            p = empty[0]
            return await done(ToolStatus.unresolved, f"Nothing found for {p.query!r} ({p.strategy}): "
                              f"{NEXT_STRATEGY[p.strategy]}.")  # fmt: skip
        res = int(search.resolution_m)
        f = scope_geom.finish(scope_geom.combine(geoms, inp.combine, inp.buffer_m), res)
        if f.area_km2 <= 0 and f.dropped_parts:  # inside the index, but no part holds a whole cell
            reason = f"{inp.label} is too small to search at {res} m: no part holds {scope_geom.MIN_PART_CELLS} cells."
            await self._save(ctx, search, inp, f, 0, None, CantAnswerReason.too_few_cells, reason)
            return await done(ToolStatus.not_possible, "Answer the user now with the reason; do not search.",
                              reply_now=True, search_possible=False, reason_code=CantAnswerReason.too_few_cells,
                              reason=reason, cells=0, area_km2=f.full_area_km2)  # fmt: skip
        if f.area_km2 <= 0:
            reason = f"{inp.label} lies outside the area I can search (49 countries in the Americas and Europe)."
            await self._save(ctx, search, inp, f, 0, None, CantAnswerReason.outside_coverage, reason)
            return await done(ToolStatus.not_possible, "Answer the user now with the reason; do not search.",
                              reply_now=True, search_possible=False, reason_code=CantAnswerReason.outside_coverage,
                              reason=reason, area_km2=f.full_area_km2, coverage=0.0)  # fmt: skip
        try:
            info = await ctx.search.create_scope(
                ScopeCreate(geometry=f.geojson(), layer=layer_name(res), name=inp.label)
            )
        except SearchError as e:
            if e.status == 501:
                msg = "the search service has polygon masks switched off"
                raise ToolFail(ToolStatus.not_supported, msg, NOT_SUPPORTED) from e
            if e.status == 422 and "still being built" in str(e):  # the mask grid warms up after a boot
                raise ToolFail(
                    ToolStatus.error, "the search service is still building its mask index",
                    "Retry set_polygon in a few minutes; meanwhile tell the user, or use whole regions with set_scope.",
                ) from e  # fmt: skip
            if e.status == 422:
                raise ToolFail(
                    ToolStatus.error, f"the search service refused the mask ({f.parts} parts over "
                    f"{len(f.regions)} regions): {str(e)[:160]}", TOO_SPREAD,
                ) from e  # fmt: skip
            raise ToolFail(ToolStatus.error, str(e)[:200], "Try again once; if it fails again, tell the user.") from e
        cells = info.cells
        if cells < MIN_SCOPE_CELLS:
            reason = f"{inp.label} is too small to search: {cells} cells at {res} m, at least {MIN_SCOPE_CELLS} needed."
            await self._save(ctx, search, inp, f, cells, info.scope_id, CantAnswerReason.too_few_cells, reason)
            return await done(ToolStatus.not_possible, "Answer the user now with the reason; do not search.",
                              reply_now=True, search_possible=False, reason_code=CantAnswerReason.too_few_cells,
                              reason=reason, cells=cells, area_km2=f.area_km2)  # fmt: skip
        expected = await self._expected(ctx, search, cells)
        scope = await self._save(ctx, search, inp, f, cells, info.scope_id, None, None, expected)
        warn = [] if f.coverage >= 0.9 else [f"only {f.coverage:.0%} of the area is in our index (water, borders)"]
        if f.dropped_parts:
            warn.append(
                f"{f.dropped_parts} slivers under {scope_geom.MIN_PART_CELLS} cells left out ({f.dropped_km2} km²)"
            )
        if slow := cold_warning(f.regions):
            warn.append(slow)
        return await done(
            ToolStatus.ok, "Find examples next (find_examples), or search if the search already has examples.",
            search_possible=True, scope_line=scope_line(scope), area_km2=f.area_km2, cells=cells,
            scan_cells=scope.scan_cells, coverage=f.coverage, expected_results=expected, warnings=warn,
        )  # fmt: skip

    async def _fetch(self, db: ScopeDb, p: PolygonPart) -> PartGeom:
        """fetch_part, with database and lookup errors turned into status=error and the strategy to try instead."""
        import psycopg

        from earthgrep_tools.context import ToolError

        other = f"Try another strategy: {NEXT_STRATEGY[p.strategy]}."
        try:
            return await fetch_part(db, p)
        except ToolFail:
            raise
        except ToolError as e:
            raise ToolFail(
                ToolStatus.error, str(e)[:200], f"Fix the part {p.query!r}, or {other[0].lower()}{other[1:]}"
            ) from e
        except psycopg.errors.UndefinedTable as e:
            padus = p.strategy == "padus" or scope_osm.PADUS_TABLE in str(e)  # a US theme recipe reads PAD-US too
            what = "PAD-US is not loaded yet" if padus else "a table is missing in the OSM database"
            raise ToolFail(ToolStatus.error, what, other) from e
        except psycopg.errors.QueryCanceled as e:
            raise ToolFail(ToolStatus.error, f"the OSM query for {p.query!r} timed out",
                           f"Narrow the part (a country or state) or {other[0].lower()}{other[1:]}") from e  # fmt: skip
        except psycopg.Error as e:
            raise ToolFail(ToolStatus.error, f"OSM database error: {str(e).strip()[:150]}", other) from e

    async def _expected(self, ctx: ToolContext, search: Search, cells: int) -> int | None:
        """The search's expected count scaled to the polygon's share of the previous whole-region scope."""
        old = await ctx.store.get_scope(search.scope_id) if search.scope_id else None
        if search.expected_results is None or old is None or old.kind != "regions" or not old.cells:
            return search.expected_results
        return round(search.expected_results * min(1.0, cells / old.cells))

    async def _save(
        self, ctx: ToolContext, search: Search, inp: SetPolygonIn, f: scope_geom.Finished, cells: int,
        search_scope_id: str | None, code: CantAnswerReason | None, reason: str | None, expected: int | None = None,
    ) -> Scope:  # fmt: skip
        assert search.resolution_m is not None
        scope = Scope(
            id=new_id(), search_id=search.id, kind="polygon", label=inp.label, regions=f.regions,
            polygon=f.geojson() if f.area_km2 > 0 else None,
            recipe={"strategy": "set_polygon", "parts": [p.model_dump(exclude_none=True) for p in inp.parts],
                    "combine": inp.combine, "buffer_m": inp.buffer_m, "simplified_deg": f.simplified_deg},
            search_scope_id=search_scope_id, resolution_m=search.resolution_m, year=search.year,
            time_kind=search.time_kind, year_from=search.year_from, direction=search.direction, cells=cells,
            scan_cells=scan_cells(ScanRule.base, cells) if cells else None, coverage=f.coverage,
            area_km2=f.area_km2, expected_results=expected, potential_results=search.potential_results,
            search_possible=code is None, reason_code=code, reason=reason, created_at=datetime.now(UTC),
        )  # fmt: skip
        await ctx.store.add_scope(scope)
        await ctx.store.update_search(
            search.id, scope_id=scope.id, search_possible=code is None, reason_code=code, expected_results=expected
        )
        await ctx.events.emit(EventType.scope, ScopeData(search_id=search.id, scope=scope))
        return scope
