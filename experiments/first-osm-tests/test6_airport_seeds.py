"""Test 6a: pick ~50 airport seeds from OpenStreetMap and compare three ways of turning an airport into a seed vector.

Seeds are aeroway=aerodrome ways/relations (so we have outlines) with an IATA code (largest per grid bin) plus
ICAO-only airports in every second bin, spread over a 7x7 lon/lat grid of the contiguous US; no heliports,
military or closed fields; outline area >= 0.5 km^2.
Strategies: S1 the 80 m cell at the OSM centroid; S2 mean of all cells inside the outline; S3 "outline core":
mean of the inside cells whose cosine to the S2 mean is above the median (drops grass, car parks, terminals).
(A runway/taxiway/apron variant exists in osm.fetch_airside but Overpass was overloaded on 24 Sep 2026.)
Judged by leave-one-out within-tile rank (query = the other seeds) and cohesion.
Usage: uv run python -u test6_airport_seeds.py
"""
import sys, json, time, functools
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, "../first-tests")
import numpy as np, pandas as pd, geopandas as gpd
from shapely import wkt
import aef, osm, objects as ob

print = functools.partial(print, flush=True)
YEAR, FACTOR = 2024, 8
NBINS, TARGET = 7, 50
MIN_KM2 = 0.5
OUT = aef.HERE.parent / "first-osm-tests" / "out"; OUT.mkdir(exist_ok=True)
DATA = aef.HERE.parent / "first-osm-tests" / "data"

# ---------------- 1. all aerodromes, candidate filter ----------------
g = osm.fetch_all_aerodromes(verbose=False)
g.to_parquet(DATA / "aerodromes.parquet")
print(f"{len(g)} aerodromes in the CONUS box: {g.osm_type.value_counts().to_dict()}, iata {g.iata.notna().sum()}, icao {g.icao.notna().sum()}")
bad_type = g.aerodrome_type.fillna("").str.contains("heli|military|seaplane|water|balloon|glider", case=False)
bad_name = g.name.fillna("").str.contains("heli|seaplane|balloon|glider|ultralight", case=False)
ne_path = DATA / "ne_us.parquet"
if not ne_path.exists():
    ne = gpd.read_file("https://naturalearth.s3.amazonaws.com/110m_cultural/ne_110m_admin_0_countries.zip")
    ne[ne.ADMIN == "United States of America"][["geometry"]].to_parquet(ne_path)
us_poly = gpd.read_parquet(ne_path).geometry.iloc[0]
in_us = g.within(us_poly)
cand = g[(g.osm_type != "node") & ~g.closed & (g.military.isna()) & ~bad_type & ~bad_name & in_us].copy()
print(f"{len(cand)} polygon candidates after filters ({int((~in_us).sum())} aerodromes in the box lie outside the US outline)")

# ---------------- 2. stratified pick (rule-based, no hand selection) ----------------
# 7x7 lon/lat bins over the CONUS box. Per bin: up to 4 IATA(+ICAO) candidates and, in every second bin, up to 4
# ICAO-only candidates go on a shortlist; outlines are fetched for the shortlist; the largest IATA airport and the
# median-size ICAO-only airport (area >= MIN_KM2) of each bin become seeds; the list is capped at TARGET.
s, w, n, e = osm.CONUS
cand["bx"] = ((cand.lon - w) / (e - w) * NBINS).clip(0, NBINS - 1).astype(int)
cand["by"] = ((cand.lat - s) / (n - s) * NBINS).clip(0, NBINS - 1).astype(int)
cand["has_iata"] = cand.iata.notna(); cand["has_icao"] = cand.icao.notna()
shortlist = []
for (bx, by), grp in cand.groupby(["bx", "by"]):
    ia = grp[grp.has_iata & grp.has_icao]
    if len(ia) == 0: ia = grp[grp.has_iata]
    shortlist += [(bx, by, "iata", r) for _, r in ia.head(4).iterrows()]
    if (bx + by) % 2 == 0:
        ic = grp[grp.has_icao & ~grp.has_iata]
        shortlist += [(bx, by, "icao", r) for _, r in ic.head(4).iterrows()]
print(f"{len(shortlist)} shortlisted elements in {cand.groupby(['bx','by']).ngroups} occupied bins; fetching outlines")
geoms = osm.fetch_geometry([(r.osm_type, int(r.osm_id)) for _, _, _, r in shortlist])
area = {}
for key, geom in geoms.items():
    area[key] = float(gpd.GeoSeries([geom], crs="EPSG:4326").to_crs("EPSG:5070").area.iloc[0] / 1e6)
seeds = []
for (bx, by), grp in pd.DataFrame([dict(bx=bx, by=by, kind=k, key=(r.osm_type, int(r.osm_id)), row=r) for bx, by, k, r in shortlist]).groupby(["bx", "by"]):
    for kind in ("iata", "icao"):
        sub = [(area.get(x.key, 0), x) for _, x in grp[grp.kind == kind].iterrows() if area.get(x.key, 0) >= MIN_KM2]
        if not sub: continue
        sub.sort(key=lambda t: -t[0])
        pick = sub[0] if kind == "iata" else sub[len(sub) // 2]
        r = pick[1].row
        seeds.append(dict(name=r["name"], iata=r.iata, icao=r.icao, osm_type=r.osm_type, osm_id=int(r.osm_id), kind=kind,
                          lat=float(r.lat), lon=float(r.lon), area_km2=pick[0], wkt=geoms[pick[1].key].wkt, bin=[int(bx), int(by)]))
seeds.sort(key=lambda d: (d["kind"] != "iata", -d["area_km2"]))
seeds = seeds[:TARGET]
print(f"\n{len(seeds)} seeds:")
for i, sd in enumerate(seeds):
    print(f"  {i+1:2d}. {str(sd['name'])[:44]:<44s} {str(sd['iata'] or ''):<4s} {str(sd['icao'] or ''):<5s} {sd['area_km2']:5.1f} km2  {sd['lat']:.4f}, {sd['lon']:.4f}")

# ---------------- 3. read seed tiles (threaded), build vectors ----------------
idx = aef.load_index()
for sd in seeds:
    t = aef.find_tile(idx, sd["lat"], sd["lon"], YEAR); sd["tile"] = t.url; sd["_tile"] = t
urls = sorted({sd["tile"] for sd in seeds})
print(f"\nreading {len(urls)} seed tiles ...")
t0 = time.time()
layers = {}
def read_retry(u, tries=4):
    for a in range(tries):
        try:
            return aef.read_overview(next(sd["_tile"] for sd in seeds if sd["tile"] == u), FACTOR)
        except Exception as e:
            err = e; print(f"  read failed ({type(e).__name__}), retry {a+1}: {u.rsplit('/',1)[1][:17]}"); time.sleep(10 * (a + 1))
    raise err
with ThreadPoolExecutor(4) as ex:
    for url, L in zip(urls, ex.map(read_retry, urls)):
        L.emb = L.emb.astype(np.float16); layers[url] = L
print(f"  done in {time.time()-t0:.0f}s")

def unit(v):
    v = np.asarray(v, np.float32); n = np.linalg.norm(v); return v / n if n > 0 else v

STRATS = ["S1_centroid", "S2_outline_mean", "S3_outline_core"]
for sd in seeds:
    L = layers[sd["tile"]]; poly = wkt.loads(sd["wkt"])
    inside = ob.rasterize_geoms([poly], L) & ~L.mask
    r, c = L.rc(sd["lat"], sd["lon"])
    if not inside.any():                       # tiny outline: fall back to the centroid cell
        inside[r, c] = True
    E = L.emb.astype(np.float32).reshape(L.H, L.W, 64)
    inside_vecs = E[inside]
    s2 = unit(inside_vecs.mean(0))
    sims = inside_vecs @ s2
    core = inside_vecs[sims >= np.median(sims)] if len(inside_vecs) >= 4 else inside_vecs
    sd["vec"] = {"S1_centroid": unit(E[r, c]).tolist(), "S2_outline_mean": s2.tolist(), "S3_outline_core": unit(core.mean(0)).tolist()}
    sd["cells_inside"], sd["cells_core"] = int(inside.sum()), int(len(core))
    sd["inside_rc"] = np.flatnonzero(inside.ravel()).tolist()
print("seed vectors built; cells inside outline per seed:", [sd["cells_inside"] for sd in seeds])

# ---------------- 4. compare strategies: cohesion + leave-one-out within-tile rank ----------------
# For each seed i and strategy: query = normalised sum of the OTHER seeds' vectors; score the seed's own tile;
# exclude other seeds' outlines in that tile; rank objects greedily; the rank of the first object that overlaps
# seed i's outline is its LOO rank (41 = not in the tile's top 40). Chosen strategy = lowest median LOO rank,
# tie-break more top-5 hits, then higher cohesion. This rule was fixed before the numbers were seen.
comparison = {}
for st in STRATS:
    V = np.stack([sd["vec"][st] for sd in seeds]).astype(np.float32)
    M = V @ V.T; coh = float((M.sum() - len(V)) / (len(V) * (len(V) - 1)))
    q_all = unit(V.mean(0)); to_q = V @ q_all
    ranks = []
    for i, sd in enumerate(seeds):
        L = layers[sd["tile"]]
        q_i = unit(V.sum(0) - V[i])
        score = (L.emb.astype(np.float32) @ q_i).reshape(L.H, L.W)
        others = [wkt.loads(o["wkt"]) for j, o in enumerate(seeds) if j != i and o["tile"] == sd["tile"]]
        excl = ob.pad_mask(ob.rasterize_geoms(others, L)) if others else np.zeros((L.H, L.W), bool)
        grid = score.copy(); grid[L.mask | excl] = -np.inf
        own = np.zeros(L.H * L.W, bool); own[sd["inside_rc"]] = True; own = own.reshape(L.H, L.W)
        rank = None
        for k, o in enumerate(ob.iter_objects(grid, 40)):
            if own[o["rows"], o["cols"]].any():
                rank = k + 1; break
        ranks.append(rank if rank else 41)
        sd.setdefault("loo_rank", {})[st] = rank
    comparison[st] = dict(cohesion=coh, min_to_q=float(to_q.min()), mean_to_q=float(to_q.mean()),
                          loo_median=float(np.median(ranks)), loo_top1=int(sum(r == 1 for r in ranks)),
                          loo_top5=int(sum(r <= 5 for r in ranks)), loo_unfound=int(sum(r > 40 for r in ranks)))
    print(f"  {st:<16s} cohesion {coh:.3f}  cos-to-mean min/mean {to_q.min():.3f}/{to_q.mean():.3f}  "
          f"LOO rank median {np.median(ranks):.0f}  top1 {comparison[st]['loo_top1']}  top5 {comparison[st]['loo_top5']}  not in top 40: {comparison[st]['loo_unfound']}")
best = sorted(STRATS, key=lambda st: (comparison[st]["loo_median"], -comparison[st]["loo_top5"], -comparison[st]["cohesion"]))[0]
print(f"\nchosen strategy: {best}")
q = unit(np.stack([sd["vec"][best] for sd in seeds]).mean(0))
for sd in seeds:
    sd.pop("_tile"); sd.pop("inside_rc")
json.dump(dict(test="test6_seeds", year=YEAR, n_aerodromes=int(len(g)), n_candidates=int(len(cand)), strategies=STRATS,
               comparison=comparison, chosen=best, q=q.tolist(), seeds=seeds), open(OUT / "test6_seeds.json", "w"), indent=1)
print(f"wrote out/test6_seeds.json\n{aef.ATTRIBUTION}\n{osm.OSM_ATTRIBUTION}")
