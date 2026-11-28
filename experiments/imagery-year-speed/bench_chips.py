"""Image-fetch timing for the Ontario deforestation chat (7297d69b), as the agent's checker fetches them.

    AGENT_CHECK_ESRI=1 uv run python bench_chips.py places.json --label esri --out esri.json   # dev today
    AGENT_CHECK_ESRI=0 uv run python bench_chips.py places.json --label s2 --out s2.json      # Sentinel-2 only

Phase "examples": the 30 OSM forests, one image each for 2020 (find_examples checks a "lost" search's examples in
the earlier year). Phase "results": the 100 round-1 results, a before/after pair each (2020 and the newest image,
fetched together, as the change check does). Same image width and pixels as the checker (checker.chip_width,
chip_pixels), same fetch (ToolsChipSource.outlined_chip), 16 fetches at a time (AGENT_VISION_CONCURRENCY). No
REDIS_URL, so each process starts with an empty cache. Each source's calls are timed by wrapping sources.SOURCES.
"""

import argparse
import asyncio
import dataclasses
import json
import os
import statistics
import time
import uuid
from collections import Counter, defaultdict
from typing import Any

os.environ.pop("REDIS_URL", None)

from earthgrep.agent_schemas import ConceptCard  # noqa: E402
from earthgrep_agents.settings import AgentSettings  # noqa: E402
from earthgrep_agents.v2.api import CheckItem  # noqa: E402
from earthgrep_agents.v2.checker import ChipUnavailable, ToolsChipSource, chip_pixels, chip_width  # noqa: E402
from earthgrep_tools import esri, sources  # noqa: E402

CALLS: dict[str, list[float]] = defaultdict(list)  # source name -> ms per call
META = {"n": 0, "ms": 0.0}


def timed(name: str, fn: Any) -> Any:
    async def wrap(*a: Any) -> Any:
        t = time.monotonic()
        try:
            return await fn(*a)
        finally:
            CALLS[name].append((time.monotonic() - t) * 1000)

    return wrap


for n, s in list(sources.SOURCES.items()):
    sources.SOURCES[n] = dataclasses.replace(
        s, fetch=timed(f"{n}", s.fetch), fetch_year=timed(f"{n}:year", s.fetch_year) if s.fetch_year else None
    )
_meta = esri._meta_get


async def _meta_timed(*a: Any, **kw: Any) -> Any:
    t = time.monotonic()
    try:
        return await _meta(*a, **kw)
    finally:
        META["n"] += 1
        META["ms"] += (time.monotonic() - t) * 1000


esri._meta_get = _meta_timed


def item(row: list[float], result: bool) -> CheckItem:
    lon, lat, w, s, e, n = row
    ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
    return CheckItem(place_id=uuid.uuid4(), lon=lon, lat=lat, geometry={"type": "Polygon", "coordinates": [ring]},
                     result=result)  # fmt: skip


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("places")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    d = json.load(open(a.places))
    card = ConceptCard.model_validate(d["card"])
    st = AgentSettings()
    chips = ToolsChipSource()
    sem = asyncio.Semaphore(st.vision_concurrency)
    t0 = time.monotonic()

    async def fetch(it: CheckItem, size: int, px: int, year: int | None) -> dict[str, Any]:
        t = time.monotonic()
        async with sem:
            waited = time.monotonic() - t
            try:
                c = await chips.outlined_chip(it.lon, it.lat, it.geometry, size, px, year)
                out = {"source": c.get("source"), "gsd": c.get("native_gsd_m") or c.get("gsd_m"),
                       "captured": str(c.get("captured"))[:10] if c.get("captured") else None}  # fmt: skip
            except ChipUnavailable as e:
                out = {"source": None, "error": f"unavailable: {e}"[:160]}
            except Exception as e:
                out = {"source": None, "error": f"{type(e).__name__}: {e}"[:160]}
        return out | {"year": year, "ms": round((time.monotonic() - t) * 1000), "queue_ms": round(waited * 1000),
                      "done_s": round(time.monotonic() - t0, 1)}  # fmt: skip

    phases = {}
    for phase, rows, years in (("examples", d["examples"], [d["year_from"]]), ("results", d["results"], [d["year_from"], None])):
        start = time.monotonic()

        async def one(row: list[float], years: list[int | None] = years, phase: str = phase) -> dict[str, Any]:
            it = item(row, phase == "results")
            size = chip_width(it, card)
            px = chip_pixels(size, st)
            t = time.monotonic()
            got = await asyncio.gather(*(fetch(it, size, px, y) for y in years))
            return {"lon": it.lon, "lat": it.lat, "size_m": size, "px": px, "ms": round((time.monotonic() - t) * 1000),
                    "images": got}  # fmt: skip

        items = await asyncio.gather(*(one(r) for r in rows))
        wall = time.monotonic() - start
        ms = [i["ms"] for i in items]
        imgs = [g for i in items for g in i["images"]]
        phases[phase] = {
            "wall_s": round(wall, 1), "items": len(items),
            "item_ms_median": statistics.median(ms), "item_ms_p90": sorted(ms)[int(0.9 * len(ms)) - 1],
            "item_ms_max": max(ms),
            "sources": dict(Counter(f"{g['year'] or 'newest'}:{g['source']}" for g in imgs)),
            "errors": [g["error"] for g in imgs if g.get("error")][:5], "items_detail": items,
        }  # fmt: skip
        print(f"{a.label} {phase}: {wall:.1f} s for {len(items)}; median {statistics.median(ms) / 1000:.1f} s, "
              f"max {max(ms) / 1000:.1f} s; {phases[phase]['sources']}", flush=True)  # fmt: skip
    calls = {k: {"n": len(v), "median_ms": round(statistics.median(v)), "total_s": round(sum(v) / 1000, 1),
                 "max_ms": round(max(v))} for k, v in CALLS.items()}  # fmt: skip
    out = {"label": a.label, "check_esri": os.environ.get("AGENT_CHECK_ESRI"), "phases": phases, "source_calls": calls,
           "wayback_metadata": {"n": META["n"], "total_s": round(META["ms"] / 1000, 1)},
           "breaker_open_at_end": esri.BREAKER.is_open(), "breaker_failed": esri.BREAKER.failed}  # fmt: skip
    json.dump(out, open(a.out, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in out.items() if k != "phases"}, indent=1), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
