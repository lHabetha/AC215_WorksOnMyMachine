"""Totals of the same osm_find queries from both backends, for docs/ms2/logs/geo-compare-*.txt.

EARTHGREP_TOOLS_IPV4_ONLY=1 python infra/geo/compare.py overpass        (a laptop: public Overpass)
EARTHGREP_OSM_DSN=... python infra/geo/compare.py postgis              (on eg-geo, inside verify.sh's container)
"""

import asyncio
import sys
import time
from datetime import UTC, datetime

from earthgrep_tools.cache import Cache
from earthgrep_tools.context import ToolContext
from earthgrep_tools.osm import osm_find_overpass
from earthgrep_tools.osm_pg import osm_find_postgis
from earthgrep_tools.settings import ToolSettings

QUERIES: list[tuple[list[str], str]] = [
    (["leisure=golf_course"], "US-RI"),
    (["leisure=golf_course"], "US-MA"),
    (["landuse=quarry"], "US-PA"),
    (["power=plant,plant:source=solar"], "US-TX"),
]


async def main(backend: str) -> None:
    s = ToolSettings(redis_url=None, overpass_timeout_s=180)
    ctx = ToolContext(s, cache=Cache(None))
    fn = osm_find_overpass if backend == "overpass" else osm_find_postgis
    print(f"# {backend} totals, {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}")
    for tags, region in QUERIES:
        t0 = time.monotonic()
        try:
            r = await fn(tags, region=region, limit=500, ctx=ctx)
            by = {k: sum(p.osm_type == k for p in r.places) for k in ("node", "way", "relation")}
            print(
                f"{region} {','.join(tags)}: total={r.total} complete={r.complete} returned_by_type={by} "
                f"{time.monotonic() - t0:.1f} s endpoint={r.endpoint}"
            )
        except Exception as e:  # report and go on: one slow Overpass state must not hide the others
            took = time.monotonic() - t0
            print(f"{region} {','.join(tags)}: ERROR {type(e).__name__}: {str(e)[:200]} after {took:.1f} s")
    await ctx.aclose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
