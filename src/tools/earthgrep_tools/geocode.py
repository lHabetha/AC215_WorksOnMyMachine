"""geocode: place name -> coordinates, bbox and state region, via Nominatim (OpenStreetMap).

Nominatim usage policy (https://operations.osmfoundation.org/policies/nominatim/): at most 1 request per second
for the whole application, an identifying User-Agent, results cached, no bulk geocoding. The 1 request/s slot is
shared through Redis by every worker; answers are cached 24 h.
"""

from typing import Any

from earthgrep_tools import states as rg
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import GeocodeResult


def _result(d: dict[str, Any]) -> GeocodeResult:
    lon, lat = float(d["lon"]), float(d["lat"])
    s, n, w, e = (float(v) for v in d["boundingbox"])  # Nominatim order: south, north, west, east
    iso = (d.get("address") or {}).get("ISO3166-2-lvl4", "")
    region = iso if iso.startswith("US-") and len(iso) == 5 else rg.region_of(lon, lat)
    osm_type = d.get("osm_type")
    return GeocodeResult(
        name=d.get("name") or d["display_name"].split(",")[0],
        display_name=d["display_name"],
        lon=lon,
        lat=lat,
        bbox=(w, s, e, n),
        region_id=region,
        osm_id=f"{osm_type}/{d['osm_id']}" if osm_type and d.get("osm_id") else None,
        category=f"{d.get('category') or d.get('class')}/{d.get('type')}" if d.get("type") else None,
    )


async def _search(ctx: ToolContext, params: dict[str, Any]) -> list[dict[str, Any]]:
    s = ctx.settings
    key = key_hash("nominatim", {k: (str(v).lower() if k == "q" else v) for k, v in params.items()})
    hit = await ctx.cache.get_json("geocode", key)
    if hit is None:
        r = await ctx.request(
            "nominatim",
            "GET",
            f"{s.nominatim_url}/search",
            params=params | {"format": "jsonv2", "addressdetails": 1},
            timeout_s=s.nominatim_timeout_s,
            min_interval_s=s.nominatim_min_interval_s,
        )
        hit = r.json()
        await ctx.cache.set_json("geocode", key, hit)
    return hit


def _query(text: str) -> str:
    q = " ".join(text.split())
    if not q:
        raise ToolError("geocode", "empty query")
    return q


async def geocode(text: str, country: str | None = "us", ctx: ToolContext | None = None) -> GeocodeResult | None:
    """The best Nominatim match for `text` (restricted to `country`, ISO 3166-1 alpha-2; None = worldwide),
    or None when nothing matches."""
    ctx = resolve(ctx)
    params: dict[str, Any] = {"q": _query(text), "limit": 1}
    if country:
        params["countrycodes"] = country
    hit = await _search(ctx, params)
    return _result(hit[0]) if hit else None


# Nominatim ranks a named bus stop or road above the feature itself ("Moraine Park Campground": a highway/bus_stop
# first, the tourism/camp_site second), so a feature search skips these classes when anything else matches.
NOT_FEATURES = {"highway", "place", "boundary", "railway", "public_transport"}


async def geocode_feature(
    text: str,
    viewbox: tuple[float, float, float, float] | None = None,
    bounded: bool = False,
    country: str | None = None,
    ctx: ToolContext | None = None,
) -> GeocodeResult | None:
    """A named feature (a campground, a solar farm, a dam) rather than an address: the first of Nominatim's top 5
    whose class is not a road, stop, settlement or boundary (else the top hit). `viewbox` (west, south, east, north)
    biases the ranking to an area; with `bounded` only results inside it count."""
    ctx = resolve(ctx)
    params: dict[str, Any] = {"q": _query(text), "limit": 5}
    if country:
        params["countrycodes"] = country.lower()
    if viewbox:
        w, so, e, n = viewbox
        params["viewbox"] = f"{w:.4f},{n:.4f},{e:.4f},{so:.4f}"
        if bounded:
            params["bounded"] = 1
    hits = await _search(ctx, params)
    if not hits:
        return None
    best = next((h for h in hits if (h.get("category") or h.get("class")) not in NOT_FEATURES), hits[0])
    return _result(best)
