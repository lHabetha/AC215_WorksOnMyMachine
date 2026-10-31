"""Command line for trying the tools by hand.

    python -m earthgrep_tools demo "golf courses in Massachusetts" [--out DIR] [--tags leisure=golf_course]
    python -m earthgrep_tools chip -71.06 42.36 [--size 400] [--out chip.jpg]
    python -m earthgrep_tools geocode "Worcester, MA"
    python -m earthgrep_tools build-regions path/to/regions.parquet
    python -m earthgrep_tools build-aliases [--raw wikidata.json]
    python -m earthgrep_tools region "New England" [--resolution 40]
    python -m earthgrep_tools build-outlines
    python -m earthgrep_tools build-naip-index --out naip-2018-2023-YYYYMMDD.parquet [--since 2018-01-01]
    python -m earthgrep_tools tag-sample BUILD_DIR --out tag-sample.parquet [--per-cluster 40] [--seed 0]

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
from datetime import date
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
            f = out / f"{p.osm_id.replace('/', '-')}.jpg"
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


def _build_naip_index(out: Path, since: str, download_dir: Path | None) -> int:
    import pyarrow.parquet as pq

    from earthgrep_tools import naip
    from earthgrep_tools.settings import ToolSettings

    t0 = time.time()
    day = date.fromisoformat(since)
    folder = download_dir or Path(tempfile.mkdtemp(prefix="naip-geoparquet-"))
    parts = naip.download_snapshot(folder, day.year, ToolSettings().ipv4_only)
    cols = ["id", "bbox", "datetime", "proj:epsg", "proj:transform", "assets"]
    table = naip.build_index((pq.read_table(p, columns=cols) for p in parts), day)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out, compression="zstd")
    years = sorted({d.year for d in table["captured"].to_pylist()})
    print(
        json.dumps(
            {
                "written": str(out),
                "items": table.num_rows,
                "partitions": [p.name for p in parts],
                "years": years,
                "bytes": out.stat().st_size,
                "s": round(time.time() - t0, 1),
            }
        )
    )
    return 0


def _tag_sample(build: Path, out: Path, per_cluster: int, sharp_gsd: float, seed: int) -> int:
    from collections import Counter

    import pyarrow.parquet as pq

    from earthgrep_tools.settings import ToolSettings
    from earthgrep_tools.sources import source_names
    from earthgrep_tools.tagsample import sample

    names = [n for n in source_names(ToolSettings().imagery_sources) if n != "esri"]  # never Esri in a batch
    t0 = time.time()
    table = sample(build, names, per_cluster=per_cluster, sharp_gsd_m=sharp_gsd, seed=seed)
    pq.write_table(table, out)
    print(
        json.dumps(
            {
                "written": str(out),
                "cells": table.num_rows,
                "clusters": len(set(table["cluster"].to_pylist())),
                "by_source": dict(Counter(table["source"].to_pylist())),
                "seconds": round(time.time() - t0, 1),
            }
        )
    )
    return 0


def _aliases(a: argparse.Namespace) -> int:
    from earthgrep_tools import aliases, aliases_build

    if a.cmd == "region":
        m = aliases.resolve(a.text)
        cells = aliases.cell_estimate(m.regions, a.resolution) if m.regions else 0
        print(json.dumps(m.model_dump() | {"cells": cells, "resolution_m": a.resolution}, ensure_ascii=False))
        return 0
    if a.raw and a.raw.exists():
        raw = json.loads(a.raw.read_text())
    else:
        raw = aliases_build.fetch()
        if a.raw:
            a.raw.write_text(json.dumps(raw))
    print(json.dumps({"written": str(aliases_build.build(raw))}))
    return 0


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
    c.add_argument("--out", type=Path, default=Path("chip.jpg"))
    g = sub.add_parser("geocode")
    g.add_argument("text")
    b = sub.add_parser("build-regions", help="rebuild data/regions.geojson.gz from the world build's regions.parquet")
    b.add_argument("parquet", type=Path, help="written by python -m earthgrep_index.clusters.regionsets (with names)")
    n = sub.add_parser(
        "build-naip-index",
        help="NAIP footprint index (newest item per quarter quad) from Planetary Computer's GeoParquet snapshot; "
        "upload it with: gcloud storage cp OUT gs://earthgrep-dev-layers/imagery/naip-index/",
    )
    n.add_argument("--out", type=Path, required=True)
    n.add_argument("--since", default="2018-01-01", help="oldest acquisition date kept (default 2018-01-01)")
    n.add_argument("--download-dir", type=Path, help="where the yearly partitions go (default: a temp folder)")
    al = sub.add_parser("build-aliases", help="rebuild data/region_aliases.json from Wikidata and the regions")
    al.add_argument("--raw", type=Path, help="a saved Wikidata answer (written there when missing)")
    sub.add_parser("build-outlines", help="rebuild data/region_outlines.json.gz from data/regions.geojson.gz")
    rr = sub.add_parser("region", help="resolve region words with the alias table")
    rr.add_argument("text")
    rr.add_argument("--resolution", type=int, default=40, choices=[40, 320])
    t = sub.add_parser("tag-sample", help="cells per cluster for cluster tagging, preferring sharp imagery")
    t.add_argument("build", type=Path, help="an index build directory on local disk (manifest.json, *.offsets, *.bin)")
    t.add_argument("--out", type=Path, required=True, help="parquet file")
    t.add_argument("--per-cluster", type=int, default=40)
    t.add_argument("--sharp-gsd", type=float, default=2.0, help="sources at or below this GSD (m) count as sharp")
    t.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "demo":
            return asyncio.run(demo(a.text, a.out, a.tags))
        if a.cmd == "chip":
            return asyncio.run(_chip(a.lon, a.lat, a.size, a.out))
        if a.cmd == "geocode":
            return asyncio.run(_geocode(a.text))
        if a.cmd == "tag-sample":
            return _tag_sample(a.build, a.out, a.per_cluster, a.sharp_gsd, a.seed)
        if a.cmd == "build-outlines":
            from earthgrep_tools import region_outlines

            print(json.dumps({"written": str(region_outlines.build())}))
            return 0
        if a.cmd in ("build-aliases", "region"):
            return _aliases(a)
        if a.cmd == "build-naip-index":
            return _build_naip_index(a.out, a.since, a.download_dir)
        print(json.dumps({"written": str(rg.build_regions_file(a.parquet))}))
        return 0
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
