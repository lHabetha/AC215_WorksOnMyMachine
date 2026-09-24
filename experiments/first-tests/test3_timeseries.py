"""Test 3: annual change signal + cost of a native 10 m range read.

For each point, range-read a 32x32 px window (320 m) at native 10 m for every
year 2017-2025 (NB: the COGs have 1024x1024 px band-interleaved blocks, so any
window costs 64 block reads, ~15 s per point-year over HTTPS), average the unit vectors and print (a) cosine to the previous
year, (b) cosine to 2017, (c) similarity to the 2024 Topaz query vector, and
the wall time of each read. A site built in the middle of the series should
show one big drop in year-over-year cosine and a jump in the Topaz similarity;
a stable solar farm and a stable field should stay near 1; a drought-affected
grassland shows how much weather alone moves the vector.

Points are [verify] guesses; replace with EIA-860 commissioning records.
Usage: uv run test3_timeseries.py [--half 16]
"""
import argparse
import functools
import numpy as np
import aef

print = functools.partial(print, flush=True)

POINTS = [
    dict(name="Topaz Solar Farm (built 2013-14, stable)", lat=35.383, lon=-120.064),
    dict(name="Edwards & Sanborn Solar (built ~2021-23) [verify]", lat=35.03, lon=-118.03),
    dict(name="Carrizo Plain grassland (drought-sensitive)", lat=35.19, lon=-119.86),
    dict(name="Irrigated field near Wasco, CA", lat=35.60, lon=-119.40),
]
YEARS = list(range(2017, 2026))

p = argparse.ArgumentParser()
p.add_argument("--half", type=int, default=16, help="half window in 10 m pixels")
args = p.parse_args()

idx = aef.load_index()
qtile = aef.find_tile(idx, 35.383, -120.064, 2024)
qvec, _ = aef.read_window(qtile, 35.383, -120.064, args.half)
q = qvec.mean(0); q /= np.linalg.norm(q)

import json
records = []
for pt in POINTS:
    print(f"\n{pt['name']}  ({pt['lat']}, {pt['lon']})  {aef.gmaps_link(pt['lat'], pt['lon'])}")
    print("  year  cos(prev)  cos(2017)  sim(Topaz24)  pixels  read_s")
    prev = first = None
    for y in YEARS:
        try:
            tile = aef.find_tile(idx, pt["lat"], pt["lon"], y)
            emb, secs = aef.read_window(tile, pt["lat"], pt["lon"], args.half)
        except Exception as e:
            print(f"  {y}  --  {type(e).__name__}: {e}")
            continue
        if len(emb) == 0:
            print(f"  {y}  all masked"); continue
        v = emb.mean(0); v /= np.linalg.norm(v)
        if first is None: first = v
        cp = "   -  " if prev is None else f"{float(v @ prev):.3f} "
        print(f"  {y}  {cp:>9}  {float(v @ first):9.3f}  {float(v @ q):12.3f}  {len(emb):6d}  {secs:6.2f}")
        records.append(dict(pt, year=y, cos_prev=None if prev is None else float(v @ prev), cos_2017=float(v @ first),
                            sim_topaz24=float(v @ q), pixels=len(emb), read_s=secs, tile=tile.url))
        prev = v
aef.OUT.mkdir(exist_ok=True)
json.dump(dict(test="test3", half=args.half, window_m=2 * args.half * 10, points=POINTS, records=records),
          open(aef.OUT / "test3_timeseries.json", "w"), indent=1)
print(f"\n{aef.ATTRIBUTION}")
