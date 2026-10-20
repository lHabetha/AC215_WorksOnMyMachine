"""Command line for trying the tools by hand.

    python -m earthgrep_tools demo "golf courses in Massachusetts" [--out DIR] [--tags leisure=golf_course]
    python -m earthgrep_tools chip -71.06 42.36 [--size 400] [--out chip.png]
    python -m earthgrep_tools geocode "Worcester, MA"
    python -m earthgrep_tools build-regions path/to/cb_2024_us_state_5m.zip

`demo` has no language model: it knows a few concept words (CONCEPTS) and splits "<concept> in <place>".
"""

import argparse
import asyncio
import json
import math
import re
import sys
import tempfile
import time
from pathlib import Path

from earthgrep_tools import states as rg
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.geocode import geocode
from earthgrep_tools.imagery import imagery_chip
from earthgrep_tools.models import NAIP_ATTRIBUTION
from earthgrep_tools.osm import osm_find

CONCEPTS: dict[str, list[str]] = {
    r"golf (course|club)s?": ["leisure=golf_course"],
    r"airports?|airfields?|aerodromes?": ["aeroway=aerodrome"],
    r"solar (farm|plant|park)s?": ["power=plant,plant:source=solar"],
    r"wind (farm|turbine)s?": ["power=generator,generator:source=wind"],
    r"quarr(y|ies)|open[- ]pit mines?": ["landuse=quarry"],
    r"stadiums?": ["leisure=stadium"],
    r"landfills?": ["landuse=landfill"],
    r"reservoirs?": ["water=reservoir"],
    r"marinas?": ["leisure=marina"],
    r"vineyards?": ["landuse=vineyard"],
    r"prisons?": ["amenity=prison"],
    r"cemeter(y|ies)": ["landuse=cemetery"],
    r"race ?tracks?|raceways?": ["highway=raceway", "leisure=track,sport=motor"],
    r"data cent(er|re)s?": ["telecom=data_center", "building=data_center"],
    r"(wastewater|sewage) (treatment )?plants?": ["man_made=wastewater_plant"],
}


def concept_tags(text: str) -> list[str] | None:
    t = text.strip().lower()
    for pat, tags in CONCEPTS.items():
        if re.fullmatch(pat, t):
            return tags
    return None


async def _area(place: str, ctx: ToolContext) -> tuple[str | None, list[float] | None, str]:
    """(region, bbox, label) for the place: a state name/id directly, anything else through Nominatim."""
    if place.strip().lower() in ("us", "usa", "the us", "conus", "the united states", "united states"):
        return None, None, "CONUS"
    try:
        r = rg.get_region(place)
        return r.id, None, r.name
    except KeyError:
        pass
    g = await geocode(place, ctx=ctx)
    if g is None:
        raise ToolError("demo", f"could not geocode {place!r}")
    if (
        g.category == "boundary/administrative"
        and g.region_id
        and g.name.lower() == rg.get_region(g.region_id).name.lower()
    ):
        return g.region_id, None, g.name
    return None, list(g.bbox), g.display_name


async def demo(text: str, out: Path | None, tags: list[str] | None, n: int = 10, n_chips: int = 3) -> int:
    ctx = ToolContext()
    try:
        m = re.match(r"^\s*(.+?)\s+(?:in|near|around)\s+(.+?)\s*$", text, re.IGNORECASE)
        what, where = (m[1], m[2]) if m else (text, "US")
        tags = tags or concept_tags(what)
        if not tags:
            print(f"unknown concept {what!r}: pass --tags (known: {', '.join(CONCEPTS)})", file=sys.stderr)
            return 2
        t0 = time.monotonic()
        region, bbox, label = await _area(where, ctx)
        res = await osm_find(tags, region=region, bbox=bbox, limit=max(n, 20), ctx=ctx)
        print(f"{res.summary()}  [{label}; {', '.join(res.filters)}; {res.ms / 1000:.1f} s]")
        for note in res.notes:
            print(f"  note: {note}")
        for p in res.places[:n]:
            area = f"{p.area_m2 / 1e4:8.1f} ha" if p.area_m2 else "     -    "
            print(
                f"  {p.osm_id:<20} {p.kind:<7} {area}  {p.lat:9.5f} {p.lon:10.5f}  {p.region or '-':<6} {p.name or ''}"
            )
        out = out or Path(tempfile.mkdtemp(prefix="earthgrep-chips-"))
        out.mkdir(parents=True, exist_ok=True)
        polys = [p for p in res.places if p.kind == "polygon"] or res.places
        for p in polys[:n_chips]:
            size = min(2000.0, max(200.0, 1.3 * math.sqrt(p.area_m2))) if p.area_m2 else 400.0
            t1 = time.monotonic()
            chip = await imagery_chip(p.lon, p.lat, size_m=round(size), px=512, ctx=ctx)
            if not chip.ok:
                print(f"  chip {p.osm_id}: none ({chip.reason})")
                continue
            f = out / f"{p.osm_id.replace('/', '-')}.png"
            f.write_bytes(chip.png_bytes or b"")
            print(
                f"  chip {f}  {chip.size_m:.0f} m, NAIP {chip.captured} ({chip.native_gsd_m} m), "
                f"coverage {chip.coverage:.2f}, {time.monotonic() - t1:.1f} s"
            )
        print(f"total {time.monotonic() - t0:.1f} s. {res.attribution}. {NAIP_ATTRIBUTION}.")
        return 0
    finally:
        await ctx.aclose()


async def _chip(lon: float, lat: float, size: float, out: Path) -> int:
    ctx = ToolContext()
    try:
        chip = await imagery_chip(lon, lat, size_m=size, ctx=ctx)
        print(chip.model_dump_json(exclude={"png_bytes"}, indent=1))
        if chip.png_bytes:
            out.write_bytes(chip.png_bytes)
            print(out)
        return 0 if chip.ok else 1
    finally:
        await ctx.aclose()


async def _geocode(text: str) -> int:
    ctx = ToolContext()
    try:
        g = await geocode(text, ctx=ctx)
        print(g.model_dump_json(indent=1) if g else "no match")
        return 0 if g else 1
    finally:
        await ctx.aclose()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m earthgrep_tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help='OSM places + 3 NAIP chips for e.g. "golf courses in Massachusetts"')
    d.add_argument("text")
    d.add_argument("--out", type=Path, help="chip folder (default: a new temp folder)")
    d.add_argument("--tags", nargs="+", help="OSM tag filters instead of the built-in concept words")
    c = sub.add_parser("chip", help="one NAIP chip")
    c.add_argument("lon", type=float)
    c.add_argument("lat", type=float)
    c.add_argument("--size", type=float, default=400)
    c.add_argument("--out", type=Path, default=Path("chip.png"))
    g = sub.add_parser("geocode")
    g.add_argument("text")
    b = sub.add_parser("build-regions", help="rebuild data/states_2024.geojson.gz from the Census zip")
    b.add_argument("zip", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "demo":
            return asyncio.run(demo(a.text, a.out, a.tags))
        if a.cmd == "chip":
            return asyncio.run(_chip(a.lon, a.lat, a.size, a.out))
        if a.cmd == "geocode":
            return asyncio.run(_geocode(a.text))
        print(json.dumps({"written": str(rg.build_states_file(a.zip))}))
        return 0
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
