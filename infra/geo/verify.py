"""Timed osm_find queries against the Geo database, run ON eg-geo by infra/geo/verify.sh (needs EARTHGREP_OSM_DSN).

Every query goes through the real PostGIS backend (earthgrep_tools.osm_pg) three times (the first after verify.sh
dropped the caches, unless --warm), then EXPLAIN ANALYZE of its step-1 SQL. Prints a plain-text report.
"""

import argparse
import asyncio
import os
import time

import psycopg

from earthgrep_tools import osm_find
from earthgrep_tools.cache import Cache, key_hash
from earthgrep_tools.context import ToolContext
from earthgrep_tools.osm import check_tags, parse_conditions, resolve_area
from earthgrep_tools.osm_pg import candidates_sql
from earthgrep_tools.settings import ToolSettings

QUERIES: list[tuple[str, list[str], dict]] = [
    ("golf courses in US-MA", ["leisure=golf_course"], {"region": "US-MA", "limit": 50}),
    ("solar plants in US-TX", ["power=plant,plant:source=solar"], {"region": "US-TX", "limit": 50}),
    ("quarries across CONUS", ["landuse=quarry"], {"limit": 50}),
    ("random sample: wind turbines across CONUS, LIMIT 50", ["power=generator,generator:source=wind"], {"limit": 50}),
    ("bare key (partial key index): any leisure=* in US-MA", ["leisure"], {"region": "US-MA", "limit": 50}),
]


def explain(dsn: str, tags: list[str], kw: dict, cap: int) -> str:
    notes: list[str] = []
    area, keep, box = resolve_area(kw.get("region"), kw.get("bbox"), notes)
    seed = key_hash(check_tags(tags), area, box)
    q = candidates_sql([parse_conditions(t) for t in tags], area, keep, box, seed, cap, count=True)
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(psycopg.sql.SQL("EXPLAIN (ANALYZE, BUFFERS, COSTS false) {}").format(q)).fetchall()
    return "\n".join(r[0] for r in rows)


async def main(runs: int, plans: bool) -> None:
    dsn = os.environ["EARTHGREP_OSM_DSN"]
    s = ToolSettings(_env_file=None, redis_url=None, osm_backend="postgis", osm_dsn=dsn, osm_pg_timeout_s=60)
    ctx = ToolContext(s, cache=Cache(None))
    for title, tags, kw in QUERIES:
        print(f"\n=== {title}: osm_find({tags}, {kw})")
        for i in range(runs):
            t0 = time.monotonic()
            r = await osm_find(tags, ctx=ctx, **kw)
            wall = 1000 * (time.monotonic() - t0)
            kinds = {k: sum(p.kind == k for p in r.places) for k in ("polygon", "line", "point")}
            print(
                f"run {i + 1}: {wall:.0f} ms (result.ms {r.ms}) backend={r.backend} total={r.total} "
                f"returned={len(r.places)} sampled={r.sampled} complete={r.complete} kinds={kinds} notes={r.notes}"
            )
        print("  " + r.summary())
        for p in r.places[:5]:
            print(f"    {p.osm_id:22s} {p.kind:7s} {p.region} {p.area_m2} {p.name}")
        if plans:
            print("  EXPLAIN ANALYZE (step 1, warm):")
            print("    " + explain(dsn, tags, kw, s.osm_pg_max_candidates).replace("\n", "\n    "))
    await ctx.aclose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--no-plans", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.runs, not a.no_plans))
