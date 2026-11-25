"""The imagery router: which imagery source answers `imagery_chip` at a point.

Every caller of imagery (the agent's image checks, the chips the app shows, the cluster-tagging batch) goes through
`imagery_chip`, so the choice of source lives in one place. A source is a function that cuts a Chip, plus the
countries it can cover and its typical resolution. For a point the router:

1. looks up the region (states.region_of, the index's 590 regions) and keeps the configured sources
   (`EARTHGREP_IMAGERY_SOURCES`) that cover the region or its country, or every global source at sea / outside our
   regions;
2. tries them sharpest first; a source answers when its chip covers at least `imagery_min_coverage` of the square;
3. otherwise goes on to the next one (no data there, a blank tile, a failed read), keeping the best partial chip;
   the last resort is Sentinel-2 (10 m, global).

Each Chip says which source, resolution, capture date and attribution it has, so the vision model can be told how
sharp the image is and the app shows the right credit. Sources and licences: docs/imagery.md (all allow commercial
use, keeping chips and sending them to an LLM, except `esri`: non-commercial AC215 use behind AGENT_CHECK_ESRI, which
runs after NAIP, orthophotos and CBERS and before Sentinel-2; revisit before billing).
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from earthgrep.runlog import get_logger
from earthgrep_tools import cbers, esri, ogc, sentinel2
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import Chip, in_year_window

log = get_logger("tools")
_RATE_LIMITED = re.compile(r"rate limit|\b429\b", re.I)

Fetch = Callable[[ToolContext, float, float, float, int], Awaitable[Chip]]
FetchYear = Callable[[ToolContext, float, float, float, int, int], Awaitable[Chip]]


@dataclass(frozen=True)
class Source:
    name: str
    areas: frozenset[str] | None  # country codes ("US") or region ids ("DE-BY") it covers; None = everywhere
    gsd_m: float  # typical native resolution, for the order
    fetch: Fetch
    fetch_year: FetchYear | None = None  # a chip captured within a year of the given year; None: today's imagery only


async def _naip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    from earthgrep_tools.imagery import naip_chip

    return await naip_chip(ctx, lon, lat, size_m, px)


async def _naip_year(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    from earthgrep_tools.imagery import naip_chip

    return await naip_chip(ctx, lon, lat, size_m, px, year)


async def _s2_year(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    return await sentinel2.chip(ctx, lon, lat, size_m, px, year=year)


def _ortho(src: ogc.OrthoSource) -> Source:
    async def fetch(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
        return await ogc.chip(ctx, src, lon, lat, size_m, px)

    return Source(src.name, src.areas, src.gsd_m, fetch)


ESRI_ORDER_M = 3.0  # its place in the order, not its resolution (that depends on the zoom it finds): before 10 m

SOURCES: dict[str, Source] = {
    s.name: s
    for s in (
        Source("naip", frozenset({"US"}), 0.6, _naip, _naip_year),
        *(_ortho(o) for o in ogc.ORTHO_SOURCES),
        Source("cbers4a", frozenset({"BR"}), cbers.RES, cbers.chip),
        Source("esri", None, ESRI_ORDER_M, esri.chip, esri.wayback_chip),  # a year: Esri Wayback
        Source("sentinel2", None, sentinel2.RES, sentinel2.chip, _s2_year),
    )
}
GROUPS = {"ortho": tuple(o.name for o in ogc.ORTHO_SOURCES)}  # names that stand for several sources


def source_names(setting: str) -> list[str]:
    """The configured source names in order, groups expanded; unknown names are a configuration error."""
    names = [m for n in setting.split(",") if n.strip() for m in GROUPS.get(n.strip(), (n.strip(),))]
    bad = [n for n in names if n not in SOURCES]
    if bad or not setting.strip():
        raise ToolError("imagery", f"unknown imagery sources {bad or setting!r}; known: {', '.join(SOURCES)}")
    return names


def active_names(ctx: ToolContext) -> list[str]:
    """The configured sources this run may use: `esri` only with AGENT_CHECK_ESRI."""
    names = source_names(ctx.settings.imagery_sources)
    return [n for n in names if n != "esri" or ctx.settings.check_esri]


def areas_of(lon: float, lat: float) -> set[str]:
    """{region id, country code} of the point ("DE-BY", "DE"); empty at sea or outside our regions."""
    from earthgrep_tools.states import region_of

    region = region_of(lon, lat)
    return {region, region.split("-")[0]} if region else set()


def route(lon: float, lat: float, names: list[str]) -> list[Source]:
    """The sources to try at the point, sharpest first."""
    here = areas_of(lon, lat)
    cands = [s for s in (SOURCES[n] for n in names) if s.areas is None or not here.isdisjoint(s.areas)]
    return sorted(cands, key=lambda s: s.gsd_m)


async def best_gsd_m(lon: float, lat: float, ctx: ToolContext | None = None) -> float:
    """The sharpest imagery the router can expect at the point, in metres per pixel, without reading an image: NAIP
    where its footprint index has an item (assumed anywhere in the US when the index cannot be loaded or the tiler
    backend is used), other sources by the areas they cover, else Sentinel-2. find_examples uses it to prefer
    examples that can be checked on sharp images (NAIP skips e.g. the Nevada National Security Site)."""
    from earthgrep_tools.context import resolve

    ctx = resolve(ctx)
    for src in route(lon, lat, active_names(ctx)):
        if src.name != "naip":
            return src.gsd_m
        if ctx.settings.imagery_backend != "direct":
            return src.gsd_m
        from earthgrep_tools.imagery import _direct_index

        index = await _direct_index(ctx)
        d = 0.001  # ~100 m around the point
        if index is None or index.lookup((lon - d, lat - d, lon + d, lat + d)):
            return src.gsd_m
    return sentinel2.RES


RACE_SOURCE, RACE_BACKUP = "esri", "sentinel2"  # imagery_year_race_s: Wayback raced by Sentinel-2


async def routed_chip(
    ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int | None = None
) -> Chip:
    """The first chip that covers enough of the square, else the best partial chip, else a Chip whose reason lists
    why each source had nothing. A source that fails (ToolError) is skipped, except a rate limit (429, a 403 from the
    sharpest source, "rate limit"): that is raised at once, so the caller backs off and retries the sharp source
    rather than quietly getting a 10 m image. Esri Wayback's metadata failing (also a 429, or its breaker open) is a
    plain failure (esri.WaybackUnavailable, no status): waiting for it would hold the caller up to its chip wait for a
    date lookup that Sentinel-2 can stand in for. If every source failed, the first error is raised. A chip from a later
    source than the sharpest is logged ("imagery fallback"), so a broken sharp source shows up in the logs.
    With `year`, only the sources that can pick an image by its capture date (fetch_year: NAIP, Esri Wayback,
    Sentinel-2) are tried, and a chip whose `captured` is not within models.year_window(year) counts as no imagery.

    The race (imagery_year_race_s > 0, a year, both Wayback and Sentinel-2 in the list): when Wayback's turn comes,
    the Sentinel-2 chip is started too; Wayback counts only if it answers within the race time (else it is cancelled
    and counts as a failed source, "imagery race lost" in the logs), and Sentinel-2's turn then takes the chip already
    under way. A Sentinel-2 chip nobody needed is cancelled."""
    sources = [s for s in route(lon, lat, active_names(ctx)) if year is None or s.fetch_year is not None]
    race_s = ctx.settings.imagery_year_race_s if year is not None else 0.0
    backup_src = next((s for s in sources if s.name == RACE_BACKUP), None) if race_s > 0 else None
    backup: asyncio.Task[Chip] | None = None
    best: Chip | None = None
    last: Chip | None = None
    reasons: list[str] = []
    errors: list[ToolError] = []
    try:
        for src in sources:
            try:
                if year is None:
                    c = await src.fetch(ctx, lon, lat, size_m, px)
                else:
                    assert src.fetch_year is not None
                    if src is backup_src and backup is not None:
                        c, backup = await backup, None
                    elif src.name == RACE_SOURCE and backup_src is not None:
                        backup = asyncio.ensure_future(_fetch_year(ctx, backup_src, lon, lat, size_m, px, year))
                        c = await _within(src.fetch_year(ctx, lon, lat, size_m, px, year), race_s, src.name)
                    else:
                        c = await src.fetch_year(ctx, lon, lat, size_m, px, year)
                    if c.ok and not in_year_window(c.captured, year):  # each source checks it; this is the backstop
                        c = c.model_copy(update={"png_bytes": None, "reason": f"{src.name}: photo of {c.captured}"})
            except ToolError as e:
                log.warning("imagery source failed", extra={"source": src.name, "error": str(e)[:300]})
                if e.status == 429 or (e.status == 403 and src is sources[0]) or _RATE_LIMITED.search(str(e)):
                    raise
                errors.append(e)
                reasons.append(f"{src.name}: {e}")
                continue
            if c.ok and c.coverage >= ctx.settings.imagery_min_coverage:
                if src is not sources[0]:
                    log.warning(
                        "imagery fallback",
                        extra={"source": src.name, "wanted": sources[0].name, "lon": lon, "lat": lat,
                               "why": reasons[:3]},
                    )  # fmt: skip
                return c
            if c.ok:
                if best is None or c.coverage > best.coverage:
                    best = c
                reasons.append(f"{src.name}: only {c.coverage:.0%} of the square")
            else:
                last = c
                reasons.append(c.reason or f"{src.name}: no imagery")
    finally:
        if backup is not None:
            _drop(backup)
    if best is not None:
        return best
    if last is None:
        if errors:
            raise errors[0]
        cid = key_hash(
            "none", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), ctx.settings.imagery_sources,
            *(() if year is None else (year,)),
        )  # fmt: skip
        names = ", ".join(source_names(ctx.settings.imagery_sources))
        why = f"none of the configured sources ({names}) covers this country"
        if year is not None:
            why = f"none of the configured sources ({names}) has dated images from around {year} here"
        return Chip(
            chip_id=cid,
            lon=lon,
            lat=lat,
            size_m=float(size_m),
            px=px,
            gsd_m=size_m / px,
            source="none",
            attribution="",
            reason=f"no imagery here: {why}",
        )
    return last.model_copy(update={"reason": "; ".join(reasons)})


async def _fetch_year(ctx: ToolContext, src: Source, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    assert src.fetch_year is not None
    return await src.fetch_year(ctx, lon, lat, size_m, px, year)


async def _within(aw: Awaitable[Chip], race_s: float, name: str) -> Chip:
    """The chip if it comes within race_s; else the fetch is cancelled and the source counts as failed."""
    task = asyncio.ensure_future(aw)
    done, _ = await asyncio.wait({task}, timeout=race_s)
    if not done:
        _drop(task)
        log.info("imagery race lost", extra={"source": name, "race_s": race_s})
        raise ToolError("imagery", f"{name}: no image within {race_s:g} s, Sentinel-2 raced it")
    return task.result()


def _drop(task: asyncio.Future[Chip]) -> None:
    """Cancel a fetch nobody waits for any more; an error it already raised is read, so asyncio does not log it."""
    if task.done():
        if not task.cancelled():
            task.exception()
    else:
        task.cancel()
