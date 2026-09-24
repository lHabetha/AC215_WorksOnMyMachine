"""Test 1: click-to-find-similar inside one tile (Carrizo Plain, CA).

Query = the 80 m cell at Topaz Solar Farm (35.383, -120.064). Every cell of the
82 km tile gets a cosine similarity; cells above a threshold are grouped into
connected components and the components are ranked.
Pass: California Valley Solar Ranch (a few km east) is the top distinct hit and
most of the first 20 components are solar or large flat industrial surfaces.
Also prints the component count at several thresholds (first evaluation curve).

Usage: uv run test1_topaz_similar.py [--lat 34.20 --lon -119.18 --name oxnard]
"""
import argparse
import json
import numpy as np
import folium
import aef

p = argparse.ArgumentParser()
p.add_argument("--lat", type=float, default=35.383)
p.add_argument("--lon", type=float, default=-120.064)
p.add_argument("--name", default="topaz")
p.add_argument("--year", type=int, default=2024)
p.add_argument("--factor", type=int, default=8, help="overview factor: 8 -> 80 m cells, 4 -> 40 m")
p.add_argument("--thresh", type=float, default=0.85)
args = p.parse_args()

idx = aef.load_index()
tile = aef.find_tile(idx, args.lat, args.lon, args.year)
print("tile:", tile.url)
layer = aef.read_overview(tile, args.factor)
print(f"read {layer.H}x{layer.W} cells of {layer.pixel_m:.0f} m in {layer.seconds:.1f} s "
      f"({layer.mask.mean()*100:.1f}% masked)")

q = layer.vec(args.lat, args.lon)
assert np.linalg.norm(q) > 0, "query cell is masked"
sims = (layer.emb @ q).reshape(layer.H, layer.W)
sims[layer.mask] = -1

print("\nthreshold sweep (components / cells above threshold):")
for t in (0.95, 0.9, 0.85, 0.8, 0.75, 0.7):
    comps = aef.components(sims, t)
    print(f"  {t:.2f}: {len(comps):5d} components, {int((sims >= t).sum()):7d} cells")

comps = aef.components(sims, args.thresh)
ha = layer.pixel_m ** 2 / 1e4
print(f"\ntop 25 components at {args.thresh}:")
for i, d in enumerate(comps[:25]):
    lat, lon = layer.latlon(d["r"], d["c"])
    print(f"  {i+1:2d}. sim {d['maxsim']:.3f} (mean {d['meansim']:.3f}) {d['cells']:5d} cells "
          f"{d['cells']*ha:7.0f} ha  {lat:.4f}, {lon:.4f}")

aef.OUT.mkdir(exist_ok=True)
m = aef.satellite_map((args.lat, args.lon))
stem = f"test1_{args.name}_{args.year}_t{args.thresh}"
aef.add_heatmap(m, sims, layer, aef.OUT / f"{stem}_heat.png", "similarity heatmap")
folium.Marker([args.lat, args.lon], popup=aef.popup_html("QUERY " + args.name, args.lat, args.lon),
              icon=folium.Icon(color="blue")).add_to(m)
for i, d in enumerate(comps[:200]):
    lat, lon = layer.latlon(d["r"], d["c"])
    folium.CircleMarker([lat, lon], radius=4 + np.log1p(d["cells"]), color="red", fill=True,
                        popup=aef.popup_html(f"component #{i+1}", lat, lon,
                                             f"max sim {d['maxsim']:.3f}, mean {d['meansim']:.3f}, "
                                             f"{d['cells']} cells = {d['cells']*ha:.0f} ha")).add_to(m)
folium.LayerControl().add_to(m)
aef.add_legend(m)
out = aef.OUT / f"{stem}.html"
m.save(out)
json.dump(dict(test="test1", name=args.name, query=dict(lat=args.lat, lon=args.lon), tile=tile.url, year=args.year,
               thresh=args.thresh, cell_m=layer.pixel_m, masked_frac=float(layer.mask.mean()), read_s=layer.seconds,
               sweep={str(t): dict(components=len(aef.components(sims, t)), cells=int((sims >= t).sum()))
                      for t in (0.95, 0.9, 0.85, 0.8, 0.75, 0.7)},
               components=[dict(d, lat=layer.latlon(d["r"], d["c"])[0], lon=layer.latlon(d["r"], d["c"])[1],
                                ha=d["cells"] * ha) for d in comps[:200]]),
          open(out.with_suffix(".json"), "w"), indent=1)
print(f"\nmap: {out}\n{aef.ATTRIBUTION}")
