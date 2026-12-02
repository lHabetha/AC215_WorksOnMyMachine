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

Where to look (`_where`): the given region, the scope's single region or country, a polygon's bbox, or the scope's
regions expanded (a country code stands for all its index regions). A scope of several countries ("the Americas and
Europe") is never one bbox: Wikidata counts all its countries in one query (P17), places are geocoded restricted to
its countries, OSM samples a few of its countries. Wikidata gets WIKIDATA_TIMEOUT_S; any failure is status=error
with a next step, never a crash.

source=results takes the checked yes results (sure or likely yes, the label that counts) of a search in this chat,
`from_search` or this one, as examples: sure before likely, newest round first, spread over areas. Their labels are
copied into this search (the label stays one search's: a copy, never a shared row), so no image is checked again
and nothing is paid; `recheck` checks them with Haiku against this search's description instead (for a narrower or
different thing). Such an example points at its result in `ref` ("result/<id>") and keeps its best cells, which
seed the direction (search.example_items).
"""

import asyncio
import contextvars
import math
import random
import re
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from earthgrep.agent_schemas import (
    MAX_EXAMPLES_PER_CALL,
    MIN_EXAMPLES,
    READY_AREAS,
    READY_EXAMPLES,
    CheckLabel,
    CheckResultData,
    EventType,
    ExamplesData,
    ExampleSource,
    Label,
    Place,
    PlaceOrigin,
    Scope,
    Search,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ExampleBrief, FindExamplesIn, FindExamplesOut, WebPlace
from earthgrep_agents.v2.tools.checking import check_places, check_time, chip_url, coarse_note
from earthgrep_agents.v2.tools.common import ToolFail, example_refs, fail_result, load_search, result_ref
from earthgrep_agents.v2.tools.search import RESULT_REF, existed_in

log = get_logger("agents")
DUPLICATE_M = 200.0
AREA_DEG = 0.25
ACCEPT = (CheckLabel.sure_yes, CheckLabel.likely_yes)
UNVERIFIED_NEXT = (
    "The photo check could not confirm enough examples, so {n} unsure or unchecked ones count as examples (results "
    "over an empty map). Search now: search(search_id='{handle}', type='initial'), then check and show as usual. In "
    "the answer, say plainly that the examples were not confirmed, so the results are uncertain."
)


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


PLACES_TIMEOUT_S = 60.0  # find_examples(places): the whole lookup, then the call answers with what it has
PLACE_TIMEOUT_S = 45.0  # one name: up to three Nominatim queries and the OSM name search
PLACES_PARALLEL = 4  # names looked up at once (Nominatim requests still go out 1 per second)
OSM_NAME_TIMEOUT_S = 10.0  # the OSM name search, the last resort for one name
WIKIDATA_NAME_TIMEOUT_S = 10.0  # Wikidata entity search + coordinates (usually ~0.5 s; once 120 s on 30 Oct)
OVERPASS_NAME_TIMEOUT_S = 25.0  # Overpass, small box, when PostGIS lacks the thing (~10-25 s from a laptop)
NEAR_PAD_DEG = 0.15  # a wind farm can spill over its county line
NEAR_MAX_DEG2 = 6.0  # a "near" larger than this (a state) is no quick OSM name search
OSM_NAME_MAX_DEG2 = 50.0  # no OSM name search over larger boxes (a big state is ~ 50 square degrees)
WIKIDATA_TIMEOUT_S = 60.0  # the query service stops at 60 s; a whole continent can need that
OSM_MAX_COUNTRIES = 4  # a multi-country scope: OSM samples this many of its countries

# Seconds per lookup stage of one named place (ToolSources.geocode), summed by _geocode_all into the call's note, so
# the step output on dev shows where a slow places lookup spent its time ("nominatim 3 s, osm_near 40 s").
_STAGES: contextvars.ContextVar[dict[str, list[float]] | None] = contextvars.ContextVar("lookup_stages", default=None)


@asynccontextmanager
async def _stage(name: str) -> AsyncGenerator[None]:
    t0 = time.monotonic()
    try:
        yield
    finally:
        if (d := _STAGES.get()) is not None:
            d.setdefault(name, []).append(time.monotonic() - t0)


def stages_note(per_place: list[dict[str, list[float]]]) -> str | None:
    """'lookup time per stage, summed over names: osm_near 41 s (4x), nominatim 6 s (12x)', slowest first."""
    total: dict[str, list[float]] = {}
    for d in per_place:
        for k, v in d.items():
            total.setdefault(k, []).extend(v)
    if not total:
        return None
    parts = sorted(total.items(), key=lambda kv: -sum(kv[1]))
    return "lookup time per stage, summed over names: " + ", ".join(f"{k} {sum(v):.0f} s ({len(v)}x)" for k, v in parts)


class ExampleSources(Protocol):
    """`region`: an index region ("US-MA"), a whole country ("DE", "Canada"), or several countries as ISO2 codes
    joined by "," ("AR,AT,BE")."""

    async def osm(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> Found: ...
    async def wikidata(self, class_qid: str, region: str, limit: int) -> Found: ...
    async def geocode(
        self, name: str, near: str | None, region: str | None, bbox: list[float] | None
    ) -> Candidate | None: ...
    async def best_gsd(self, lon: float, lat: float) -> float: ...  # sharpest imagery expected there, m per pixel


SMALL_THING_M = 100.0  # a thing (smallest feature, else typical size) under this is < 10 Sentinel-2 pixels
SHARP_M = 5.0  # imagery sharper than this counts as sharp (NAIP, orthophotos, CBERS)
COARSE_SHARE = 0.25  # small things: at most this share of a call's candidates from places with only coarse imagery


def is_small(card: Any) -> bool:
    size = card.min_feature_m or card.typical_size_m
    return bool(size and size < SMALL_THING_M)


async def prefer_sharp(src: ExampleSources, places: list[Place], limit: int) -> tuple[list[Place], str | None]:
    """For small things: places with sharp imagery first. A share of the call (COARSE_SHARE, at least one) stays
    reserved for places that only have coarse imagery, so coarse-only regions are not dropped, and coarse places fill
    up when sharp ones run out. Order is kept within each group."""
    gsd = {p.id: await src.best_gsd(p.lon, p.lat) for p in places}
    sharp = [p for p in places if gsd[p.id] < SHARP_M]
    coarse = [p for p in places if gsd[p.id] >= SHARP_M]
    reserve = min(len(coarse), max(1, int(limit * COARSE_SHARE))) if coarse else 0
    picked = sharp[: limit - reserve]
    picked += coarse[: limit - len(picked)]
    if not coarse:
        return picked, None
    kept = sum(1 for p in picked if gsd[p.id] >= SHARP_M)
    return picked, (
        f"small thing: preferred places with sharp imagery; {kept} of {len(picked)} candidates only have "
        f"{max(gsd.values()):g} m imagery ({len(coarse) - kept} such places skipped this call)"
    )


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

        if "," in region:
            res = await _tools(t.wikidata_count_countries(class_qid, region.split(",")))
        else:
            res = await _tools(t.wikidata_count(class_qid, region))
        pts = [p for p in res.places if p.lon is not None and p.lat is not None]
        step = max(1, len(pts) // limit)  # spread over the list rather than the first few
        cands = [Candidate(p.label, p.qid, float(p.lon or 0), float(p.lat or 0)) for p in pts[::step][:limit]]
        return Found(cands, res.count, None if res.exact else "count estimated")

    async def geocode(
        self, name: str, near: str | None, region: str | None, bbox: list[float] | None
    ) -> Candidate | None:
        """In turn: Nominatim free text "name, near" (or "name, <region name>" without a near); Wikidata by name (the
        notable places a model names: wind farms, dams, campgrounds; ~0.5 s, no Nominatim slot); an OSM name search in
        the small area of `near` (a county, a town: Nominatim does not index power plants or other unaddressed things,
        and OSM names differ: "Capricorn Ridge Wind" for "Capricorn Ridge Wind Farm"); the bare name in Nominatim,
        bounded to the scope; an OSM name search in the scope when it is small. None when all miss."""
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
        if region and "," in region:
            country = region.lower()  # several countries: Nominatim's countrycodes takes the list
        elif reg is None and region and (whole := states.country_regions(region)):
            country = whole[0].country  # a whole country ("US", "Germany"): restrict, no viewbox
        text = f"{name}, {near}" if near else (f"{name}, {reg.name}" if reg else None)
        if text:
            async with _stage("nominatim"):
                g = await t.geocode_feature(text, viewbox=box, country=country)
            if g:
                return Candidate(name, g.osm_id, g.lon, g.lat, region=g.region_id)
        async with _stage("wikidata"):
            hit = await self._wikidata_name(name, box, country)
        if hit:
            return hit
        if near:
            async with _stage("near_box"):
                area = await self._near_box(near, country)
            if area:
                async with _stage("osm_near"):
                    hit = await self._osm_name(name, None, area, overpass_fallback=True)
                if hit:
                    return hit
        async with _stage("nominatim_bare"):
            g = await t.geocode_feature(name, viewbox=box, bounded=box is not None, country=country)
        if g:
            return Candidate(name, g.osm_id, g.lon, g.lat, region=g.region_id)
        async with _stage("osm_scope"):
            return await self._osm_name(name, region if reg else None, None if reg else bbox)

    async def best_gsd(self, lon: float, lat: float) -> float:
        import earthgrep_tools.sources as sources

        return await sources.best_gsd_m(lon, lat)

    async def _wikidata_name(
        self, name: str, box: tuple[float, float, float, float] | None, country: str | None
    ) -> Candidate | None:
        """The first Wikidata item whose label holds every distinctive word of the name and whose coordinates lie in
        the scope (its bbox, else its countries). None if none does or Wikidata is slow."""
        import earthgrep_tools as t
        from earthgrep_tools import states

        words = [w.lower() for w in _WORD.findall(name) if w.lower() not in GENERIC_WORDS]
        codes = {c.upper() for c in country.split(",")} if country else set()
        try:
            async with asyncio.timeout(WIKIDATA_NAME_TIMEOUT_S):
                items = (await t.wikidata_search(name, 5)).items
        except Exception as e:  # slow or failing: the next step tries OSM
            log.info("v2 wikidata name search failed", extra={"name": name, "error": repr(e)[:150]})
            return None
        for it in items:
            if it.lon is None or it.lat is None or not it.qid:
                continue
            label = (it.label or "").lower()
            if not words or not all(w in label for w in words):
                continue
            if box and not (box[0] <= it.lon <= box[2] and box[1] <= it.lat <= box[3]):
                continue
            if not box and codes:
                rid = states.region_of(it.lon, it.lat)
                if rid is None or states.get_region(rid).country not in codes:
                    continue
            return Candidate(it.label or name, it.qid, it.lon, it.lat)
        return None

    async def _near_box(self, near: str, country: str | None) -> list[float] | None:
        """The bbox of the `near` hint (a county or town), padded by NEAR_PAD_DEG; None if not found or too large
        for a quick OSM name search (a whole state)."""
        import earthgrep_tools as t

        cc = country.lower() if country and re.fullmatch(r"[A-Za-z]{2}(,[A-Za-z]{2})*", country) else None
        g = await t.geocode(near, country=cc)
        if g is None:
            return None
        w, s, e, n = g.bbox
        box = [w - NEAR_PAD_DEG, s - NEAR_PAD_DEG, e + NEAR_PAD_DEG, n + NEAR_PAD_DEG]
        return box if (box[2] - box[0]) * (box[3] - box[1]) <= NEAR_MAX_DEG2 else None

    async def _osm_name(
        self, name: str, region: str | None, bbox: list[float] | None, overpass_fallback: bool = False
    ) -> Candidate | None:
        import earthgrep_tools as t

        if region is None and bbox is None:
            return None  # a name search over all of CONUS is too slow
        if bbox and (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) > OSM_NAME_MAX_DEG2:
            return None  # a name regex over a huge box times out in PostGIS (dev, 30 Oct: 40 s per name)
        places: list[Any] = []
        patterns = name_patterns(name)
        for pattern in patterns:  # all distinctive words, then the first two
            try:
                async with asyncio.timeout(OSM_NAME_TIMEOUT_S):
                    places = (await t.osm_find([f"name~{pattern}"], region=region, bbox=bbox, limit=10)).places
            except TimeoutError:
                return None
            if places:
                break
        if (
            overpass_fallback
            and bbox
            and patterns
            and (not places or _name_hit_rank(min(places, key=_name_hit_rank))[0])
        ):
            # Only roads or substations in a small box: the PostGIS import lacks some site relations (dev, 30 Oct:
            # "Capricorn Ridge Wind", "Roscoe Wind Farm" are in OSM, not in PostGIS), so ask Overpass for this box.
            from earthgrep_tools.osm import osm_find_overpass

            try:
                async with _stage("overpass"), asyncio.timeout(OVERPASS_NAME_TIMEOUT_S):
                    more = (await osm_find_overpass([f"name~{patterns[0]}"], bbox=bbox, limit=10)).places
                places = more + places
            except Exception as e:  # Overpass busy or slow: keep what PostGIS had
                log.info("v2 overpass name search failed", extra={"name": name, "error": repr(e)[:150]})
        if not places:
            return None
        p = min(places, key=_name_hit_rank)
        return Candidate(p.name or name, p.osm_id, p.lon, p.lat, p.geometry if p.kind == "polygon" else None,
                         p.area_m2, p.region)  # fmt: skip


_WORD = re.compile(r"[A-Za-z0-9]+")
# Words that name the kind of place, not the place: dropped from OSM name searches ("Roscoe Wind Farm" is tagged
# "Roscoe Wind Farm", "Capricorn Ridge Wind Farm" only "Capricorn Ridge Wind", "Horse Hollow Wind Energy Center" is
# three plants "Horse Hollow 1".."3").
GENERIC_WORDS = {"farm", "farms", "center", "centre", "energy", "project", "facility", "plant", "station", "complex",
                 "llc", "inc", "ltd", "co", "the", "of", "and"}  # fmt: skip
NOT_THE_THING = re.compile(r"\b(substation|switching|road|street|lane|avenue|drive|tank|tie|line)\b", re.I)


def _ci(word: str) -> str:
    return "".join(f"[{c.upper()}{c.lower()}]" if c.isalpha() else c for c in word[:1]) + word[1:]


def name_patterns(name: str) -> list[str]:
    """Case-insensitive OSM name regexes, most specific first: the distinctive words in order, then (for 3+) the
    first two. "Horse Hollow Wind Energy Center" -> ["[Hh]orse.*[Hh]ollow.*[Ww]ind", "[Hh]orse.*[Hh]ollow"]."""
    words = [w for w in _WORD.findall(name) if w.lower() not in GENERIC_WORDS] or _WORD.findall(name)
    if not any(len(w) >= 3 for w in words):
        return []
    out = [".*".join(_ci(w) for w in words)]
    if len(words) > 2:
        out.append(".*".join(_ci(w) for w in words[:2]))
    return out


def _name_hit_rank(p: Any) -> tuple[bool, bool, int]:
    """Best OSM hit first: not a road, substation or tank; an outline or a power plant; the shortest name."""
    tags = p.tags or {}
    bad = bool(NOT_THE_THING.search(p.name or "")) or "highway" in tags
    feature = p.kind == "polygon" or tags.get("power") == "plant"
    return bad, not feature, len(p.name or "")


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


def _next(
    status: ToolStatus, accepted: int, n_areas: int, source: ExampleSource, handle: str, change: bool = False
) -> str:
    if status is ToolStatus.ready:
        return f"Search now: search(search_id='{handle}', type='initial')."
    if status is ToolStatus.can_search:
        more = "from other areas" if accepted >= READY_EXAMPLES else "more"
        return f"You may search now, or add {more} examples first (another tag, region or source)."
    other = {"osm": "other OSM tags or Wikidata", "wikidata": "OSM or web search + places", "places": "OSM tags",
             "results": "OSM tags or Wikidata"}  # fmt: skip
    tip = f"Too few accepted ({accepted}): try {other[source.value]}; examples may come from outside the scope."
    if change:  # examples must already be the thing in the earlier year: a card about the change rejects them all
        tip += " On a change search, first check that the concept card names the thing itself, not the change."
    return tip


def _bbox_country(bbox: list[float] | None) -> str:
    """The country at a bbox's centre (a polygon or part-of-a-country scope asks Wikidata for that country)."""
    from earthgrep_tools import states

    if bbox:
        rid = states.region_of((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
        if rid:
            r = states.get_region(rid)
            return states.COUNTRY_NAMES.get(r.country, r.country)
    raise ToolFail(ToolStatus.error, "cannot tell which country to ask Wikidata", "Give `region` (a country).")


@dataclass
class Where:
    region: str | None = None  # see ExampleSources: one region, a country, or "AR,AT,BE"
    bbox: list[float] | None = None
    countries: list[str] = field(default_factory=list)  # several countries
    in_scope: bool = False  # the source looks at exactly the scope: its count is the scope's


def _where(scope: Scope, region: str | None) -> Where:
    """Where the source looks. Scope regions are the search service's compact ids (aliases.expand): "DE" there is
    Germany, never Delaware, so a whole country is passed on by its name ("Germany"), which every source reads as the
    country. One index region: itself; one country: its name; several countries: their ISO2 codes joined by ",";
    part of one country: the bbox of its regions; a polygon: its bbox."""
    from earthgrep_tools import aliases, states

    if region:
        return Where(region=region, in_scope=scope.regions == [region])
    if scope.kind == "polygon" and scope.polygon:
        flat: list[Any] = scope.polygon["coordinates"]
        while isinstance(flat[0][0], list | tuple):  # GeoJSON from shapely has tuples
            flat = [pt for part in flat for pt in part]
        xs, ys = [p[0] for p in flat], [p[1] for p in flat]
        return Where(bbox=[min(xs), min(ys), max(xs), max(ys)])  # the bbox holds more than the polygon
    by_id = {r.id: r for r in states.regions()}
    ids: set[str] = set()
    unknown = []
    for r in scope.regions:
        try:
            ids.update(aliases.expand([r]))
        except KeyError:
            unknown.append(r)
    regs = [by_id[i] for i in sorted(ids) if i in by_id]
    if not regs:
        raise ToolFail(
            ToolStatus.error,
            f"no known regions in the scope ({', '.join(unknown) or 'none'})",
            "Give `region` (an index region such as 'US-MA', or a country), or set the scope again.",
        )
    countries = sorted({r.country for r in regs})
    whole = all({r.id for r in states.regions(country=c)} <= ids for c in countries) and not unknown
    if len(countries) > 1:
        return Where(region=",".join(countries), countries=countries, in_scope=whole)
    if len(regs) == 1:
        return Where(region=regs[0].id, in_scope=not unknown)
    if whole:
        return Where(region=states.COUNTRY_NAMES.get(countries[0], countries[0]), in_scope=True)
    boxes = [r.bbox for r in regs]
    bb = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
    return Where(bbox=bb)


@dataclass
class Earlier:
    """A checked yes result of an earlier search: the place, the label that counts, its newest ref (r2.5)."""

    place: Place
    label: Label
    ref: str
    order: tuple[float, int, int]  # sure first, newest round first, then rank


async def earlier_results(ctx: ToolContext, source: Search) -> list[Earlier]:
    """The search's result places whose label that counts is sure or likely yes, best first."""
    places = {p.id: p for p in await ctx.store.get_places(source.id) if p.origin is PlaceOrigin.result}
    labels = latest_labels(await ctx.store.labels_for_search(source.id))
    seen: dict[UUID, tuple[int, int]] = {}
    for rnd in sorted(await ctx.store.list_rounds(source.id), key=lambda r: r.n):
        for r in await ctx.store.results_for_round(rnd.id):
            seen[r.place_id] = (rnd.n, r.rank)  # a later round overwrites: the newest ref
    out = []
    for pid, (n, rank) in seen.items():
        lab, p = labels.get(pid), places.get(pid)
        if p is not None and lab is not None and lab.label in ACCEPT:
            out.append(Earlier(p, lab, result_ref(n, rank), (-lab.score, -n, rank)))
    return sorted(out, key=lambda e: e.order)


def spread(items: list[Earlier], limit: int) -> list[Earlier]:
    """Up to `limit` items, taken in turn from each area (as `areas` counts them), best first within an area, so a
    call's examples come from as many areas as the results cover."""
    many = len({e.place.region for e in items if e.place.region}) > 1
    groups: dict[object, list[Earlier]] = {}
    for e in items:
        p = e.place
        key = p.region if many else (math.floor(p.lon / AREA_DEG), math.floor(p.lat / AREA_DEG))
        groups.setdefault(key, []).append(e)
    queues, out = list(groups.values()), []
    while len(out) < limit and any(queues):
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out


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
        except Exception as e:  # never crash the agent's turn: say what failed and what to try instead
            log.exception("v2 find_examples failed", extra={"run_id": ctx.run_id, "source": inp.source.value})
            f = ToolFail(ToolStatus.error, f"find_examples failed: {type(e).__name__}: {str(e)[:150]}",
                         "Try another source, or give `region` (one index region or country).")  # fmt: skip
            return await fail_result(ctx, FindExamplesOut, f, search_id=inp.search_id)

    async def _find(self, ctx: ToolContext, inp: FindExamplesIn, scope: Scope) -> tuple[Found, bool]:
        src = self._sources(ctx)
        w = _where(scope, inp.region)
        region, bbox = w.region, w.bbox
        if inp.source is ExampleSource.osm:
            if not inp.osm_tags:
                raise ToolFail(ToolStatus.error, "osm needs osm_tags", "Give osm_tags, e.g. ['leisure=golf_course'].")
            if not w.countries:
                return await src.osm(inp.osm_tags, region, None if region else bbox, inp.limit), w.in_scope
            # several countries: a few of them (Overpass answers one country at a time), the limit split between them
            picked = random.Random(f"{scope.id}{inp.osm_tags}").sample(
                w.countries, min(OSM_MAX_COUNTRIES, len(w.countries))
            )
            per = math.ceil(inp.limit / len(picked))
            parts = [await src.osm(inp.osm_tags, c, None, per) for c in picked]
            note = f"OSM looked in {', '.join(picked)} of the scope's {len(w.countries)} countries"
            return Found([c for f in parts for c in f.candidates][: inp.limit], None, note), False
        if inp.source is ExampleSource.wikidata:
            if not inp.wikidata_class:
                raise ToolFail(ToolStatus.error, "wikidata needs wikidata_class", "Give the class QID, e.g. Q1048525.")
            where = region or _bbox_country(bbox)
            try:
                async with asyncio.timeout(WIKIDATA_TIMEOUT_S):
                    found = await src.wikidata(inp.wikidata_class, where, inp.limit)
            except TimeoutError:
                raise ToolFail(ToolStatus.error, f"Wikidata did not answer within {WIKIDATA_TIMEOUT_S:.0f} s",
                               "Try OSM tags or web search + places, or a narrower `region`.") from None  # fmt: skip
            return found, w.in_scope and region is not None
        if not inp.places:
            raise ToolFail(ToolStatus.error, "places needs names", "Give places found with web search: name, near.")
        return await self._geocode_all(ctx, src, inp, region, bbox), False

    async def _geocode_all(
        self, ctx: ToolContext, src: ExampleSources, inp: FindExamplesIn, region: str | None, bbox: list[float] | None
    ) -> Found:
        """Every named place looked up at once (PLACES_PARALLEL at a time; Nominatim's 1 request/s is enforced by the
        shared slot in earthgrep_tools), each within PLACE_TIMEOUT_S, all within PLACES_TIMEOUT_S: what is found by
        then is used, the rest is named in the note so the agent can call again with them. Never blocks a turn."""
        places = inp.places[: inp.limit]
        sem = asyncio.Semaphore(PLACES_PARALLEL)
        per_place: list[dict[str, list[float]]] = []

        async def one(p: WebPlace) -> Candidate | None:
            async with sem:
                if ctx.cancel.is_set():  # Stop pressed: start no new lookups
                    return None
                per_place.append({})
                _STAGES.set(per_place[-1])  # this task's own context: the stages of this name only
                try:
                    async with asyncio.timeout(PLACE_TIMEOUT_S):
                        return await src.geocode(p.name, p.near, region, bbox)
                except Exception as e:  # timeout or any failure of one place must not fail the others
                    log.warning("v2 geocode failed", extra={"run_id": ctx.run_id, "place": p.name,
                                                           "error": repr(e)[:200]})  # fmt: skip
                    return None

        tasks = [asyncio.create_task(one(p)) for p in places]
        stop = asyncio.create_task(ctx.cancel.wait())
        deadline = time.monotonic() + PLACES_TIMEOUT_S
        pending: set[asyncio.Task[Any]] = set(tasks)
        while pending and not ctx.cancel.is_set() and (left := deadline - time.monotonic()) > 0:
            _, pending = await asyncio.wait(pending | {stop}, timeout=left, return_when=asyncio.FIRST_COMPLETED)
            pending.discard(stop)
        stop.cancel()
        for task in pending:
            task.cancel()
        done = {t for t in tasks if t not in pending}
        hits = [t.result() if t in done else None for t in tasks]
        for p, h in zip(places, hits, strict=True):
            if h is not None and p.url:
                h.ref = p.url
        late = [p.name for p, t in zip(places, tasks, strict=True) if t in pending]
        missed = [p.name for p, t, h in zip(places, tasks, hits, strict=True) if h is None and t in done]
        notes = []
        if missed:
            notes.append(f"not found by the geocoder: {', '.join(missed)}")
        if late:
            why = "stopped by the user" if ctx.cancel.is_set() else f"not looked up within {PLACES_TIMEOUT_S:.0f} s"
            notes.append(f"{why} (call again with these): {', '.join(late)}")
        if len(inp.places) > len(places):
            notes.append(f"only the first {len(places)} places were looked up (limit)")
        if timing := stages_note(per_place):
            notes.append(timing)
        return Found([h for h in hits if h is not None], None, "; ".join(notes) or None)

    async def _run(self, ctx: ToolContext, inp: FindExamplesIn) -> ToolResult:
        t0 = time.monotonic()
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None
        if search.concept_card is None:
            raise ToolFail(ToolStatus.error, "the search has no concept card", "Call set_scope with a concept_card.")
        if inp.source is ExampleSource.results:
            return await self._from_results(ctx, inp, search, scope, t0)
        small = is_small(search.concept_card) and inp.source is not ExampleSource.places
        ask = inp.model_copy(update={"limit": min(2 * inp.limit, MAX_EXAMPLES_PER_CALL)}) if small else inp
        found, in_scope = await self._find(ctx, ask, scope)  # small things: twice the candidates to choose from
        old = [p for p in await ctx.store.get_places(search.id) if p.origin is PlaceOrigin.example]
        new = self._new_places(search, inp.source, found.candidates, old)
        if small and new:
            new, why = await prefer_sharp(self._sources(ctx), new, inp.limit)
            if why:
                found.note = f"{found.note}; {why}" if found.note else why
        await ctx.store.add_places(new)
        verdicts = await check_places(
            ctx, search.id, search.concept_card, new, year=check_time(search, example=True).year
        )
        if note := coarse_note(list(verdicts.values())):
            found.note = f"{found.note}; {note}" if found.note else note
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

    async def _from_results(
        self, ctx: ToolContext, inp: FindExamplesIn, search: Search, scope: Scope, t0: float
    ) -> ToolResult:
        """source=results: see the module doc."""
        src = (await load_search(ctx, inp.from_search, need_scope=False)).search if inp.from_search else search
        earlier = await earlier_results(ctx, src)
        if not earlier:
            had = await ctx.store.list_rounds(src.id)
            why = "no checked yes results" if had else "no results yet"
            raise ToolFail(ToolStatus.error, f"{src.handle} has {why}", "Use osm, wikidata or places instead.")
        old = [p for p in await ctx.store.get_places(search.id) if p.origin is PlaceOrigin.example]
        refs = {p.ref for p in old if p.ref}
        pts = [(p.lon, p.lat) for p in old]
        fresh = [
            e for e in earlier
            if f"{RESULT_REF}{e.place.id}" not in refs
            and all(_metres((e.place.lon, e.place.lat), q) >= DUPLICATE_M for q in pts)
        ]  # fmt: skip
        picked = spread(fresh, inp.limit)
        now = datetime.now(UTC)
        new = [
            Place(
                id=new_id(), search_id=search.id, origin=PlaceOrigin.example, source=ExampleSource.results,
                name=f"{src.handle} {e.ref}", ref=f"{RESULT_REF}{e.place.id}", lon=e.place.lon, lat=e.place.lat,
                geometry=e.place.geometry, area_m2=e.place.area_m2, region=e.place.region,
                best_cells=e.place.best_cells, created_at=now + timedelta(microseconds=i),
            )
            for i, e in enumerate(picked)
        ]  # fmt: skip
        await ctx.store.add_places(new)
        recheck = inp.recheck and src.id != search.id
        left = len(fresh) - len(picked)
        notes = [f"{left} more checked yes results of {src.handle} left (call again for more)"] if left else []
        if recheck and search.concept_card is not None:  # _run refuses a search without one
            verdicts = await check_places(
                ctx, search.id, search.concept_card, new, year=check_time(search, example=True).year
            )
            if note := coarse_note(list(verdicts.values())):
                notes.append(note)
            for p in new:
                v = verdicts.get(p.id)
                p.accepted = bool(v and v.label in ACCEPT)
                await ctx.store.update_place(p.id, accepted=p.accepted)
        else:
            await self._copy_labels(ctx, search, src, picked, new)
            for p in new:
                p.accepted = True
                await ctx.store.update_place(p.id, accepted=True)
        found = Found([], None, "; ".join(notes) or None)
        out = await self._summarize(ctx, search, scope, inp, new, found, in_scope=False)
        log.info(
            "v2 find_examples",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "source": inp.source.value,
                   "from": src.handle, "recheck": recheck, "candidates": len(earlier), "added": out.added,
                   "accepted": out.accepted, "total_accepted": out.total_accepted, "areas": out.areas,
                   "status": out.status.value, "ms": int((time.monotonic() - t0) * 1000)},
        )  # fmt: skip
        summary = (
            f"{search.handle}: {out.added} examples from {src.handle}'s results, {out.accepted} accepted "
            f"({out.total_accepted} in total from {out.areas} areas)"
        )
        return ToolResult(output=out, summary=summary, search_id=search.id)

    @staticmethod
    async def _copy_labels(
        ctx: ToolContext, search: Search, src: Search, picked: list[Earlier], new: list[Place]
    ) -> None:
        """Each new example gets a copy of its result's label in this search, and the app a check_result for it."""
        now = datetime.now(UTC)
        labels = []
        for e, p in zip(picked, new, strict=True):
            old = e.label
            reason = f"checked in {src.handle} ({e.ref}): {old.reason or old.label.value}"[:300]
            labels.append(
                old.model_copy(
                    update={"id": new_id(), "search_id": search.id, "place_id": p.id, "reason": reason,
                            "round_id": None, "message_id": ctx.message_id, "created_at": now}
                )
            )  # fmt: skip
        await ctx.store.add_labels(labels)
        for lab in labels:
            await ctx.events.emit(
                EventType.check_result,
                CheckResultData(
                    search_id=search.id, place_id=lab.place_id, label=lab.label, score=lab.score, reason=lab.reason,
                    chip_id=lab.chip_id, chip_url=chip_url(lab.chip_id), seen=lab.seen,
                    capped=lab.cap_reason is not None,
                ),
            )  # fmt: skip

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
        warnings = [found.note] if found.note else []
        unverified = await self._unverified_fallback(ctx, examples, accepted, labels)
        accepted += unverified
        existed, both = await self._existed(ctx, scope, accepted, warnings)
        usable = [p for p in accepted if existed is None or p.id in existed]
        n_areas = areas(usable)
        status = examples_status(len(usable), n_areas)
        refs = example_refs(examples)
        expected = search.expected_results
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
        nxt = _next(status, len(usable), n_areas, inp.source, search.handle, scope.time_kind == "change")
        if unverified and status is not ToolStatus.cannot:
            nxt = UNVERIFIED_NEXT.format(n=len(unverified), handle=search.handle)
        return FindExamplesOut(
            status=status, next=nxt[:300],
            budget=await ctx.budget(), warnings=warnings, search_id=search.handle, added=len(new),
            accepted=sum(bool(p.accepted) for p in new), total_accepted=len(accepted), areas=n_areas,
            exists_in_scope=found.exists if in_scope else None, expected_results=expected, examples=briefs,
            existed=len(usable) if existed is not None else None, existed_both=both, unverified=len(unverified),
        )  # fmt: skip

    async def _unverified_fallback(
        self, ctx: ToolContext, examples: list[Place], accepted: list[Place], labels: dict[UUID, Label]
    ) -> list[Place]:
        """Results over an empty map (Linus): when fewer than MIN_EXAMPLES examples passed the photo check but enough
        were only unsure or could not be checked (no image), those count as accepted, so the search still runs. A
        "no" (sure or likely) never counts. Returns the examples newly accepted this way (empty when not needed)."""
        if len(accepted) >= MIN_EXAMPLES:
            return []
        maybe = [
            p for p in examples
            if not p.accepted and (p.id not in labels or labels[p.id].label is CheckLabel.unsure)
        ]  # fmt: skip
        if len(accepted) + len(maybe) < MIN_EXAMPLES:
            return []
        for p in maybe:
            p.accepted = True
            await ctx.store.update_place(p.id, accepted=True)
        extra = {"run_id": ctx.run_id, "job_id": ctx.job_id, "accepted": len(accepted), "unverified": len(maybe)}
        log.info("v2 find_examples unverified fallback", extra=extra)
        return maybe

    async def _existed(
        self, ctx: ToolContext, scope: Scope, accepted: list[Place], warnings: list[str]
    ) -> tuple[set[UUID] | None, int | None]:
        """Older-year and change scopes: the accepted examples the search tool can use, and for a change how many of
        them were the thing in both years. An older year: those that already stood there then. A change: those that
        were the thing in the year it must be in (gained: the later year, lost: the earlier one), which the methods
        new_thing and a_then_b run on; same_thing runs on the ones of both years. (None, None) for the newest year,
        or when the vectors cannot be read now."""
        if scope.time_kind == "newest" or not accepted:
            return None, None
        years = [scope.year] if scope.year_from is None else [scope.year_from, scope.year]
        try:
            found = await existed_in(ctx, scope, accepted, years)
        except (SearchError, ToolFail) as e:
            warnings.append(f"could not test which examples existed in {', '.join(map(str, years))}: {str(e)[:100]}")
            return None, None
        if scope.year_from is None:
            if found.dropped:
                warnings.append(
                    f"{len(found.kept)} of {len(accepted)} accepted examples already existed in {scope.year}; the "
                    "search uses only those"
                )
            return {p.id for p in found.kept}, None
        a, b = scope.year_from, scope.year
        anchor = b if (scope.direction or "gained") == "gained" else a
        at_anchor = found.by_year[anchor]
        if found.dropped:
            warnings.append(
                f"of {len(accepted)} accepted examples, {len(found.by_year[a])} were the thing in {a}, "
                f"{len(found.by_year[b])} in {b} and {len(found.kept)} in both: search method same_thing runs on "
                f"those of both years, new_thing and a_then_b on those of {anchor}, a `was` search on those of the "
                "year it names"
            )
        return {p.id for p in at_anchor}, len(found.kept)
