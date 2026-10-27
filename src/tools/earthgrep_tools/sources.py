"""The imagery router: which imagery source answers `imagery_chip` at a point.

Every caller of imagery (the agent's image checks, the chips the app shows, the cluster-tagging batch) goes through
`imagery_chip`, so the choice of source lives in one place. A source is a function that cuts a Chip, plus the
countries it can cover and its typical resolution. For a point the router:

1. looks up the region (states.region_of, the index's 590 regions) and keeps the configured sources
   (`EARTHGREP_IMAGERY_SOURCES`) that cover its country, or every global source at sea / outside our regions;
2. tries them sharpest first; a source answers when its chip covers at least `imagery_min_coverage` of the square;
3. otherwise goes on to the next one (no data there, a blank tile, a failed read), keeping the best partial chip;
   the last resort is Sentinel-2 (10 m, global).

Each Chip says which source, resolution, capture date and attribution it has, so the vision model can be told how
sharp the image is and the app shows the right credit. Sources and licences: docs/imagery.md (all allow commercial
use, keeping chips and sending them to an LLM).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from earthgrep.runlog import get_logger
from earthgrep_tools import sentinel2
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import Chip

log = get_logger("tools")

Fetch = Callable[[ToolContext, float, float, float, int], Awaitable[Chip]]


@dataclass(frozen=True)
class Source:
    name: str
    countries: frozenset[str] | None  # ISO2 country codes of region ids it covers; None = everywhere
    gsd_m: float  # typical native resolution, for the order
    fetch: Fetch


async def _naip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    from earthgrep_tools.imagery import naip_chip

    return await naip_chip(ctx, lon, lat, size_m, px)


SOURCES: dict[str, Source] = {
    s.name: s
    for s in (
        Source("naip", frozenset({"US"}), 0.6, _naip),
        Source("sentinel2", None, sentinel2.RES, sentinel2.chip),
    )
}


def source_names(setting: str) -> list[str]:
    """The configured source names in order; unknown names are a configuration error."""
    names = [n.strip() for n in setting.split(",") if n.strip()]
    bad = [n for n in names if n not in SOURCES]
    if bad or not names:
        raise ToolError("imagery", f"unknown imagery sources {bad or setting!r}; known: {', '.join(SOURCES)}")
    return names


def country_of(lon: float, lat: float) -> str | None:
    from earthgrep_tools.states import region_of

    region = region_of(lon, lat)
    return region.split("-")[0] if region else None


def route(lon: float, lat: float, names: list[str]) -> list[Source]:
    """The sources to try at the point, sharpest first."""
    country = country_of(lon, lat)
    cands = [SOURCES[n] for n in names if SOURCES[n].countries is None or country in (SOURCES[n].countries or ())]
    return sorted(cands, key=lambda s: s.gsd_m)


async def routed_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    """The first chip that covers enough of the square, else the best partial chip, else a Chip whose reason lists
    why each source had nothing. A source that fails (ToolError) is skipped; if every source failed, the first
    error is raised (so rate limits still reach the caller's retry)."""
    sources = route(lon, lat, source_names(ctx.settings.imagery_sources))
    best: Chip | None = None
    last: Chip | None = None
    reasons: list[str] = []
    errors: list[ToolError] = []
    for src in sources:
        try:
            c = await src.fetch(ctx, lon, lat, size_m, px)
        except ToolError as e:
            log.warning("imagery source failed", extra={"source": src.name, "error": str(e)[:300]})
            errors.append(e)
            reasons.append(f"{src.name}: {e}")
            continue
        if c.ok and c.coverage >= ctx.settings.imagery_min_coverage:
            return c
        if c.ok:
            if best is None or c.coverage > best.coverage:
                best = c
            reasons.append(f"{src.name}: only {c.coverage:.0%} of the square")
        else:
            last = c
            reasons.append(c.reason or f"{src.name}: no imagery")
    if best is not None:
        return best
    if last is None:
        if errors:
            raise errors[0]
        cid = key_hash(
            "none", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), ctx.settings.imagery_sources
        )
        names = ", ".join(source_names(ctx.settings.imagery_sources))
        return Chip(
            chip_id=cid,
            lon=lon,
            lat=lat,
            size_m=float(size_m),
            px=px,
            gsd_m=size_m / px,
            source="none",
            attribution="",
            reason=f"no imagery here: none of the configured sources ({names}) covers this country",
        )
    return last.model_copy(update={"reason": "; ".join(reasons)})
