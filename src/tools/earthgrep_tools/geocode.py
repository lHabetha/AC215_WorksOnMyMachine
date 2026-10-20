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


async def geocode(text: str, country: str | None = "us", ctx: ToolContext | None = None) -> GeocodeResult | None:
    """The best Nominatim match for `text` (restricted to `country`, ISO 3166-1 alpha-2; None = worldwide),
    or None when nothing matches."""
    ctx = resolve(ctx)
    s = ctx.settings
    q = " ".join(text.split())
    if not q:
        raise ToolError("geocode", "empty query")
    key = key_hash("nominatim", q.lower(), country)
    hit = await ctx.cache.get_json("geocode", key)
    if hit is None:
        params = {"q": q, "format": "jsonv2", "addressdetails": 1, "limit": 1}
        if country:
            params["countrycodes"] = country
        r = await ctx.request(
            "nominatim",
            "GET",
            f"{s.nominatim_url}/search",
            params=params,
            timeout_s=s.nominatim_timeout_s,
            min_interval_s=s.nominatim_min_interval_s,
        )
        hit = r.json()
        await ctx.cache.set_json("geocode", key, hit)
    return _result(hit[0]) if hit else None
