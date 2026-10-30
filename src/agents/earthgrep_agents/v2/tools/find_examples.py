"""The `find_examples` tool (P34): adds example places from OSM, Wikidata or named web places, and checks them.

One call: candidates from the source (osm: earthgrep_tools.osm_find; wikidata: wikidata_count, points only;
places: geocoded names, coordinates are never invented), minus places the search already has (same ref, or within
DUPLICATE_M), stored as example places, checked with Haiku in the same call (sure/likely yes = accepted), and
counted. Status: ready (>= READY_EXAMPLES accepted from >= READY_AREAS areas), can_search (>= MIN_EXAMPLES), cannot.
An "area" is an index region when the accepted examples span several, else a 0.25 degree grid cell (~25 km), so
eight examples from one town do not count as spread out.

When the source looked in the search's own scope, its count there (`exists_in_scope`) updates the expected number
of results (capped at the potential results, which is what check compares against).
Sources come through `ExampleSources`; EARTHGREP_FAKES=1 uses FakeExampleSources (offline golf courses).
"""

import math
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from earthgrep.agent_schemas import (
    MIN_EXAMPLES,
    READY_AREAS,
    READY_EXAMPLES,
    CheckLabel,
    EventType,
    ExamplesData,
    ExampleSource,
    Place,
    PlaceOrigin,
    Scope,
    Search,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ExampleBrief, FindExamplesIn, FindExamplesOut
from earthgrep_agents.v2.tools.checking import check_places
from earthgrep_agents.v2.tools.common import ToolFail, example_refs, fail_result, load_search

log = get_logger("agents")
DUPLICATE_M = 200.0
AREA_DEG = 0.25
ACCEPT = (CheckLabel.sure_yes, CheckLabel.likely_yes)


@dataclass
class Candidate:
    name: str | None
    ref: str | None  # "way/123", "Q42", a URL
    lon: float
    lat: float
    geometry: dict[str, Any] | None = None
    area_m2: float | None = None
    region: str | None = None


@dataclass
class Found:
    candidates: list[Candidate]
    exists: int | None = None  # how many the source knows where it looked
    note: str | None = None


class ExampleSources(Protocol):
    async def osm(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> Found: ...
    async def wikidata(self, class_qid: str, region: str, limit: int) -> Found: ...
    async def geocode(
        self, name: str, near: str | None, region: str | None, bbox: list[float] | None
    ) -> Candidate | None: ...


class ToolsExampleSources:
    """ExampleSources over earthgrep_tools (Overpass or the OSM PostGIS database, Wikidata, Nominatim)."""

    async def osm(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> Found:
        import earthgrep_tools as t

        res = await _tools(t.osm_find(tags, region=region, bbox=bbox, limit=limit))
        cands = [
            Candidate(p.name, p.osm_id, p.lon, p.lat, p.geometry if p.kind == "polygon" else None, p.area_m2, p.region)
            for p in res.places
        ]
        return Found(cands, res.total, "; ".join(res.notes) or None)

    async def wikidata(self, class_qid: str, region: str, limit: int) -> Found:
        import earthgrep_tools as t

        res = await _tools(t.wikidata_count(class_qid, region))
        pts = [p for p in res.places if p.lon is not None and p.lat is not None]
        step = max(1, len(pts) // limit)  # spread over the list rather than the first few
        cands = [Candidate(p.label, p.qid, float(p.lon or 0), float(p.lat or 0)) for p in pts[::step][:limit]]
        return Found(cands, res.count, None if res.exact else "count estimated")

    async def geocode(
        self, name: str, near: str | None, region: str | None, bbox: list[float] | None
    ) -> Candidate | None:
        """Nominatim first, as free text, trying in turn: "name, near"; "name, <region name>"; the bare name bounded
        to the area. Then an OSM name search in the area (Overpass or PostGIS), which also finds unaddressed things
        such as solar farms and brings their outline. None when all miss."""
        import earthgrep_tools as t
        from earthgrep_tools import states

        reg = None
        if region:
            try:
                reg = states.get_region(region)
            except KeyError:
                reg = None
        box: tuple[float, float, float, float] | None = None
        if bbox:
            box = (bbox[0], bbox[1], bbox[2], bbox[3])
        elif reg:
            box = reg.bbox
        country = reg.country if reg else None
        if reg is None and region and (whole := states.country_regions(region)):
            country = whole[0].country  # a whole country ("US", "Germany"): restrict, no viewbox
        texts = [f"{name}, {near}" if near else None]
        if reg and (not near or reg.name.lower() not in near.lower()):
            texts.append(f"{name}, {reg.name}")
        for text in [x for x in texts if x]:
            g = await t.geocode_feature(text, viewbox=box, country=country)
            if g:
                return Candidate(name, g.osm_id, g.lon, g.lat, region=g.region_id)
        g = await t.geocode_feature(name, viewbox=box, bounded=box is not None, country=country)
        if g:
            return Candidate(name, g.osm_id, g.lon, g.lat, region=g.region_id)
        return await self._osm_name(name, region if reg else None, None if reg else bbox)

    async def _osm_name(self, name: str, region: str | None, bbox: list[float] | None) -> Candidate | None:
        import earthgrep_tools as t

        if region is None and bbox is None:
            return None  # a name search over all of CONUS is too slow
        pattern = name_pattern(name)
        if pattern is None:
            return None
        res = await t.osm_find([f"name~{pattern}"], region=region, bbox=bbox, limit=5)
        if not res.places:
            return None
        p = min(res.places, key=lambda p: (p.kind != "polygon", len(p.name or "")))
        return Candidate(p.name or name, p.osm_id, p.lon, p.lat, p.geometry if p.kind == "polygon" else None,
                         p.area_m2, p.region)  # fmt: skip


_WORD = re.compile(r"[A-Za-z0-9]+")


def name_pattern(name: str) -> str | None:
    """A case-insensitive regex for an OSM name, the words in order with anything between (works in Overpass and
    PostgreSQL): "Hope Farm Solar" -> "[Hh]ope.*[Ff]arm.*[Ss]olar". None without a word of 3+ letters."""
    words = _WORD.findall(name)
    if not any(len(w) >= 3 for w in words):
        return None
    return ".*".join("".join(f"[{c.upper()}{c.lower()}]" if c.isalpha() else c for c in w[:1]) + w[1:] for w in words)


async def _tools(aw: Any) -> Any:
    import earthgrep_tools as t

    try:
        return await aw
    except t.ToolError as e:
        raise ToolFail(ToolStatus.error, str(e)[:300], "Try other tags, a smaller region or another source.") from e


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    dx = (a[0] - b[0]) * 111_320 * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot(dx, (a[1] - b[1]) * 110_540)


def areas(places: list[Place]) -> int:
    """Distinct areas among places: index regions when they span several, else 0.25 degree grid cells."""
    regions = {p.region for p in places if p.region}
    if len(regions) > 1:
        return len(regions)
    return len({(math.floor(p.lon / AREA_DEG), math.floor(p.lat / AREA_DEG)) for p in places})


def examples_status(accepted: int, n_areas: int) -> ToolStatus:
    if accepted >= READY_EXAMPLES and n_areas >= READY_AREAS:
        return ToolStatus.ready
    return ToolStatus.can_search if accepted >= MIN_EXAMPLES else ToolStatus.cannot


def _next(status: ToolStatus, accepted: int, n_areas: int, source: ExampleSource, handle: str) -> str:
    if status is ToolStatus.ready:
        return f"Search now: search(search_id='{handle}', type='initial')."
    if status is ToolStatus.can_search:
        more = "from other areas" if accepted >= READY_EXAMPLES else "more"
        return f"You may search now, or add {more} examples first (another tag, region or source)."
    other = {"osm": "other OSM tags or Wikidata", "wikidata": "OSM or web search + places", "places": "OSM tags"}
    return f"Too few accepted ({accepted}): try {other[source.value]}; examples may come from outside the scope."


def _where(scope: Scope, region: str | None) -> tuple[str | None, list[float] | None, bool]:
    """(region, bbox, in_scope) for the source query: the given region, the scope's single region, or its bbox."""
    if region:
        return region, None, region in scope.regions and len(scope.regions) == 1
    if scope.kind == "regions" and len(scope.regions) == 1:
        return scope.regions[0], None, True
    if scope.polygon:
        flat: list[Any] = scope.polygon["coordinates"]
        while isinstance(flat[0][0], list | tuple):  # GeoJSON from shapely has tuples
            flat = [pt for part in flat for pt in part]
        xs, ys = [p[0] for p in flat], [p[1] for p in flat]
        return None, [min(xs), min(ys), max(xs), max(ys)], False  # the bbox holds more than the polygon
    from earthgrep_tools import states

    boxes = [states.get_region(r).bbox for r in scope.regions]
    bb = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
    return None, bb, False


class FindExamplesTool:
    name = "find_examples"
    input_model = FindExamplesIn
    output_model = FindExamplesOut

    def __init__(self, sources: ExampleSources | None = None) -> None:
        self.sources = sources

    def _sources(self, ctx: ToolContext) -> ExampleSources:
        if self.sources is not None:
            return self.sources
        if ctx.settings.fakes:
            from earthgrep_agents.v2.tools.fake_examples import FakeExampleSources

            return FakeExampleSources()
        return ToolsExampleSources()

    async def run(self, ctx: ToolContext, inp: FindExamplesIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, FindExamplesOut, f, search_id=inp.search_id)

    async def _find(self, ctx: ToolContext, inp: FindExamplesIn, scope: Scope) -> tuple[Found, bool]:
        src = self._sources(ctx)
        region, bbox, in_scope = _where(scope, inp.region)
        if inp.source is ExampleSource.osm:
            if not inp.osm_tags:
                raise ToolFail(ToolStatus.error, "osm needs osm_tags", "Give osm_tags, e.g. ['leisure=golf_course'].")
            return await src.osm(inp.osm_tags, region, None if region else bbox, inp.limit), in_scope
        if inp.source is ExampleSource.wikidata:
            if not inp.wikidata_class:
                raise ToolFail(ToolStatus.error, "wikidata needs wikidata_class", "Give the class QID, e.g. Q1048525.")
            where = region or scope.regions[0].split("-")[0]  # several regions: their country
            return await src.wikidata(inp.wikidata_class, where, inp.limit), in_scope and region is not None
        if not inp.places:
            raise ToolFail(ToolStatus.error, "places needs names", "Give places found with web search: name, near.")
        hits = []
        for p in inp.places[: inp.limit]:
            try:
                hits.append(await src.geocode(p.name, p.near, region, bbox))
            except Exception as e:  # one place the geocoder or OSM cannot answer must not fail the others
                log.warning("v2 geocode failed", extra={"run_id": ctx.run_id, "place": p.name, "error": repr(e)[:200]})
                hits.append(None)
        missed = [p.name for p, h in zip(inp.places, hits, strict=False) if h is None]
        for p, h in zip(inp.places, hits, strict=False):
            if h is not None and p.url:
                h.ref = p.url
        note = f"not found by the geocoder: {', '.join(missed)}" if missed else None
        return Found([h for h in hits if h is not None], None, note), False

    async def _run(self, ctx: ToolContext, inp: FindExamplesIn) -> ToolResult:
        t0 = time.monotonic()
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None
        if search.concept_card is None:
            raise ToolFail(ToolStatus.error, "the search has no concept card", "Call set_scope with a concept_card.")
        found, in_scope = await self._find(ctx, inp, scope)
        old = [p for p in await ctx.store.get_places(search.id) if p.origin is PlaceOrigin.example]
        new = self._new_places(search, inp.source, found.candidates, old)
        await ctx.store.add_places(new)
        verdicts = await check_places(ctx, search.id, search.concept_card, new)
        for p in new:
            v = verdicts.get(p.id)
            p.accepted = bool(v and v.label in ACCEPT)
            await ctx.store.update_place(p.id, accepted=p.accepted)
        out = await self._summarize(ctx, search, scope, inp, new, found, in_scope)
        log.info(
            "v2 find_examples",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "source": inp.source.value,
                   "candidates": len(found.candidates), "added": out.added, "accepted": out.accepted,
                   "total_accepted": out.total_accepted, "areas": out.areas, "status": out.status.value,
                   "ms": int((time.monotonic() - t0) * 1000)},
        )  # fmt: skip
        summary = (
            f"{search.handle}: {out.added} {inp.source.value} examples, {out.accepted} accepted "
            f"({out.total_accepted} in total from {out.areas} areas)"
        )
        return ToolResult(output=out, summary=summary, search_id=search.id)

    @staticmethod
    def _new_places(search: Search, source: ExampleSource, cands: list[Candidate], old: list[Place]) -> list[Place]:
        refs = {p.ref for p in old if p.ref}
        pts = [(p.lon, p.lat) for p in old]
        now, out = datetime.now(UTC), []
        for c in cands:
            if (c.ref and c.ref in refs) or any(_metres((c.lon, c.lat), q) < DUPLICATE_M for q in pts):
                continue
            region = c.region
            if region is None:
                from earthgrep_tools import states

                region = states.region_of(c.lon, c.lat)
            out.append(
                Place(
                    id=new_id(),
                    search_id=search.id,
                    origin=PlaceOrigin.example,
                    source=source,
                    name=c.name,
                    ref=c.ref,
                    lon=c.lon,
                    lat=c.lat,
                    geometry=c.geometry,
                    area_m2=c.area_m2,
                    region=region,
                    created_at=now + timedelta(microseconds=len(out)),  # keeps e-numbers in the order found
                )
            )
            refs.add(c.ref or "")
            pts.append((c.lon, c.lat))
        return out

    async def _summarize(
        self, ctx: ToolContext, search: Search, scope: Scope, inp: FindExamplesIn, new: list[Place], found: Found,
        in_scope: bool,
    ) -> FindExamplesOut:  # fmt: skip
        examples = [p for p in await ctx.store.get_places(search.id) if p.origin is PlaceOrigin.example]
        labels = latest_labels(await ctx.store.labels_for_search(search.id))
        accepted = [p for p in examples if p.accepted]
        n_areas = areas(accepted)
        status = examples_status(len(accepted), n_areas)
        refs = example_refs(examples)
        expected = search.expected_results
        warnings = [found.note] if found.note else []
        if in_scope and found.exists is not None:
            expected = min(found.exists, search.potential_results)
            if expected != search.expected_results:
                await ctx.store.update_search(search.id, expected_results=expected)
                warnings.append(f"expected results now {expected} ({inp.source.value} knows {found.exists} here)")
        if not new:
            warnings.append("no new places: all were already examples of this search, or the source found none")
        await ctx.events.emit(
            EventType.examples,
            ExamplesData(search_id=search.id, examples=examples, accepted=len(accepted), areas=n_areas),
        )
        briefs = []
        for p in new:
            lab = labels.get(p.id)
            briefs.append(
                ExampleBrief(
                    ref=refs[p.id],
                    source=inp.source,
                    name=p.name,
                    region=p.region,
                    label=lab.label if lab else None,
                    accepted=bool(p.accepted),
                    reason=(lab.reason if lab else "not checked: no image") or None,
                )
            )
        return FindExamplesOut(
            status=status, next=_next(status, len(accepted), n_areas, inp.source, search.handle)[:300],
            budget=await ctx.budget(), warnings=warnings, search_id=search.handle, added=len(new),
            accepted=sum(bool(p.accepted) for p in new), total_accepted=len(accepted), areas=n_areas,
            exists_in_scope=found.exists if in_scope else None, expected_results=expected, examples=briefs,
        )  # fmt: skip
