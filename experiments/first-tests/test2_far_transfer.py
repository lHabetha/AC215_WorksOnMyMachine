"""Test 2: does one click transfer across the Southwest? (cross-region similarity, no training)

Query = the Topaz Solar Farm cell (CA). Targets = large solar farms 200-900 km
away in other UTM zones, plus everything else those tiles contain. For each
target tile we read the 80 m overview, score every cell against the Topaz
vector and report (a) the best similarity within ~1.5 km of the known farm,
(b) its rank among the connected components above threshold, (c) how many
components the tile has at 0.9 / 0.85 / 0.8. If raw similarity survives the
distance, (a) is high and (b) is near the top; the rest of the components on
the map are the false-positive classes for the proposal's hard-cases list.

Second pass ("prototype", leave-one-out): the best cell near every target is a
seed; each target is then scored with the normalised mean of Topaz + all OTHER
seeds. This is the cheapest form of the "20 clicks" concept and shows whether a
handful of nationwide seeds fixes what a single click cannot.

Target coordinates are from memory and marked [verify]; a 1.5 km search
radius absorbs small errors. Add or replace targets freely.

Usage: uv run test2_far_transfer.py [--thresh 0.85] [--year 2024]
"""
import argparse
import json
import numpy as np
import folium
import aef

QUERY = dict(name="Topaz Solar Farm, CA", lat=35.383, lon=-120.064)
TARGETS = [  # [verify] approximate centroids of large utility-scale solar farms
    dict(name="Solar Star, Rosamond CA (~230 km)", lat=34.8253, lon=-118.3956),
    dict(name="Edwards & Sanborn, Mojave CA (~200 km)", lat=35.03, lon=-118.03),
    dict(name="Desert Sunlight, Desert Center CA (~460 km)", lat=33.8283, lon=-115.4011),
    dict(name="Copper Mountain, Boulder City NV (~470 km)", lat=35.7847, lon=-114.9903),
    dict(name="Mesquite Solar, Arlington AZ (~700 km)", lat=33.3350, lon=-112.9250),
    dict(name="Agua Caliente, Dateland AZ (~660 km)", lat=32.9539, lon=-113.4894),
]

p = argparse.ArgumentParser()
p.add_argument("--year", type=int, default=2024)
p.add_argument("--factor", type=int, default=8)
p.add_argument("--thresh", type=float, default=0.85)
p.add_argument("--radius_km", type=float, default=1.5)
args = p.parse_args()

idx = aef.load_index()
qtile = aef.find_tile(idx, QUERY["lat"], QUERY["lon"], args.year)
qlayer = aef.read_overview(qtile, args.factor)
q = qlayer.vec(QUERY["lat"], QUERY["lon"])
print(f"query vector from {qtile.url.rsplit('/',1)[1]} ({qlayer.seconds:.1f} s)")

# group targets by tile so each tile is read once
by_tile: dict[str, tuple[aef.Tile, list]] = {}
for t in TARGETS:
    tile = aef.find_tile(idx, t["lat"], t["lon"], args.year)
    by_tile.setdefault(tile.url, (tile, []))[1].append(t)

aef.OUT.mkdir(exist_ok=True)
m = aef.satellite_map((34.5, -116.5), zoom=6)
folium.Marker([QUERY["lat"], QUERY["lon"]], popup=aef.popup_html("QUERY " + QUERY["name"], QUERY["lat"], QUERY["lon"]),
              icon=folium.Icon(color="blue")).add_to(m)
stem = f"test2_far_transfer_{args.year}_t{args.thresh}"
results = []
layers: dict[str, aef.Layer] = {}
seeds: dict[str, np.ndarray] = {}
for url, (tile, targets) in by_tile.items():
    layer = aef.read_overview(tile, args.factor)
    layers[url] = layer
    sims = (layer.emb @ q).reshape(layer.H, layer.W)
    sims[layer.mask] = -1
    counts = {t: len(aef.components(sims, t)) for t in (0.9, 0.85, 0.8)}
    comps = aef.components(sims, args.thresh)
    from scipy import ndimage
    lab, _ = ndimage.label(sims >= args.thresh, structure=np.ones((3, 3)))
    aef.add_heatmap(m, sims, layer, aef.OUT / f"{stem}_heat_click_{tile.utm_zone}_{url.rsplit('/',1)[1][:8]}.png",
                    f"single-click heatmap {tile.utm_zone} {url.rsplit('/',1)[1][:8]}")
    print(f"\n{tile.utm_zone} {url.rsplit('/',1)[1]}  read {layer.seconds:.1f} s, "
          f"{layer.mask.mean()*100:.0f}% masked, components at 0.9/0.85/0.8 = "
          f"{counts[0.9]}/{counts[0.85]}/{counts[0.8]}")
    rad = int(round(args.radius_km * 1000 / layer.pixel_m))
    for t in targets:
        r, c = layer.rc(t["lat"], t["lon"])
        win = sims[max(r - rad, 0):r + rad + 1, max(c - rad, 0):c + rad + 1]
        best = float(win.max())
        rr, cc = np.unravel_index(int(win.argmax()), win.shape)
        rr += max(r - rad, 0); cc += max(c - rad, 0)
        comp_id = int(lab[rr, cc])
        seeds[t["name"]] = layer.emb[rr * layer.W + cc]
        rank = next((i + 1 for i, d in enumerate(comps) if d["id"] == comp_id), None) if comp_id else None
        cells = next((d["cells"] for d in comps if d["id"] == comp_id), 0) if comp_id else 0
        print(f"  {t['name']:<45s} best sim {best:.3f}  rank {rank if rank else '-':>4}/{len(comps)}"
              f"  {cells*layer.pixel_m**2/1e4:6.0f} ha")
        blat, blon = layer.latlon(rr, cc)
        results.append(dict(t, tile=url, best_sim=best, best_lat=blat, best_lon=blon, rank=rank,
                            n_components=len(comps), counts={str(k): v for k, v in counts.items()}))
        folium.Marker([t["lat"], t["lon"]], popup=aef.popup_html("TARGET " + t["name"], t["lat"], t["lon"],
                      f"single click: best sim {best:.3f} within {args.radius_km} km, rank {rank}"),
                      icon=folium.Icon(color="green")).add_to(m)
    ha = layer.pixel_m ** 2 / 1e4
    for i, d in enumerate(comps[:100]):
        lat, lon = layer.latlon(d["r"], d["c"])
        folium.CircleMarker([lat, lon], radius=3 + np.log1p(d["cells"]), color="red", fill=True,
                            popup=aef.popup_html(f"single-click {tile.utm_zone} #{i+1}", lat, lon,
                                                 f"max sim {d['maxsim']:.3f}, {d['cells']*ha:.0f} ha")).add_to(m)

print(f"\n=== pass 2: leave-one-out prototype (Topaz + {len(seeds)-1} other seeds) ===")
for url, (tile, targets) in by_tile.items():
    layer = layers[url]
    for t in targets:
        proto = q + sum(v for k, v in seeds.items() if k != t["name"])
        proto /= np.linalg.norm(proto)
        sims = (layer.emb @ proto).reshape(layer.H, layer.W)
        sims[layer.mask] = -1
        comps = aef.components(sims, args.thresh)
        from scipy import ndimage
        lab, _ = ndimage.label(sims >= args.thresh, structure=np.ones((3, 3)))
        rad = int(round(args.radius_km * 1000 / layer.pixel_m))
        r, c = layer.rc(t["lat"], t["lon"])
        win = sims[max(r - rad, 0):r + rad + 1, max(c - rad, 0):c + rad + 1]
        best = float(win.max())
        rr, cc = np.unravel_index(int(win.argmax()), win.shape)
        rr += max(r - rad, 0); cc += max(c - rad, 0)
        comp_id = int(lab[rr, cc])
        rank = next((i + 1 for i, d in enumerate(comps) if d["id"] == comp_id), None) if comp_id else None
        cells = next((d["cells"] for d in comps if d["id"] == comp_id), 0) if comp_id else 0
        counts = {th: len(aef.components(sims, th)) for th in (0.9, 0.85, 0.8)}
        print(f"  {t['name']:<45s} best sim {best:.3f}  rank {rank if rank else '-':>4}/{len(comps)}"
              f"  {cells*layer.pixel_m**2/1e4:6.0f} ha   tile components 0.9/0.85/0.8 = "
              f"{counts[0.9]}/{counts[0.85]}/{counts[0.8]}")
        blat, blon = layer.latlon(rr, cc)
        for rec in results:
            if rec["name"] == t["name"]:
                rec.update(proto_best_sim=best, proto_best_lat=blat, proto_best_lon=blon, proto_rank=rank,
                           proto_n_components=len(comps), proto_counts={str(k): v for k, v in counts.items()},
                           proto_top=[dict(d, lat=layer.latlon(d["r"], d["c"])[0], lon=layer.latlon(d["r"], d["c"])[1],
                                           ha=d["cells"] * layer.pixel_m ** 2 / 1e4) for d in comps[:30]])
        aef.add_heatmap(m, sims, layer, aef.OUT / f"{stem}_heat_proto_{tile.utm_zone}_{t['name'][:12].replace(' ', '_')}.png",
                        f"prototype heatmap (held out: {t['name'][:25]})")
        ha = layer.pixel_m ** 2 / 1e4
        for i, d in enumerate(comps[:50]):
            lat, lon = layer.latlon(d["r"], d["c"])
            folium.CircleMarker([lat, lon], radius=3 + np.log1p(d["cells"]), color="orange", fill=True,
                                popup=aef.popup_html(f"prototype {tile.utm_zone} #{i+1} (held out {t['name'][:20]})", lat, lon,
                                                     f"max sim {d['maxsim']:.3f}, {d['cells']*ha:.0f} ha")).add_to(m)

folium.LayerControl(collapsed=False).add_to(m)
aef.add_legend(m)
out = aef.OUT / f"{stem}.html"
m.save(out)
json.dump(dict(test="test2", query=QUERY, year=args.year, thresh=args.thresh, radius_km=args.radius_km, targets=results),
          open(out.with_suffix(".json"), "w"), indent=1)
print(f"\nmap: {out}\n{aef.ATTRIBUTION}")
