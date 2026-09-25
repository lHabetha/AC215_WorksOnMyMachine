"""Test 6b: search the contiguous US (2024, 80 m cells) for airport-like objects with the OSM-derived seed vector.

Reads out/test6_seeds.json (seed vector + outlines), streams every 2024 tile that touches US land, ranks objects
exactly as test 5 (no threshold), checkpoints every 50 tiles, and finally matches the top objects against every
OSM aerodrome to report precision@K and recall@K.   Usage: uv run python -u test6_airport_search.py [--resume]
"""
import sys, json, time, functools, argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, "../first-tests")
import numpy as np, pandas as pd, geopandas as gpd
from shapely import wkt
from shapely.geometry import box
from scipy.spatial import cKDTree
import aef, osm, objects as ob

print = functools.partial(print, flush=True)
p = argparse.ArgumentParser(); p.add_argument("--resume", action="store_true"); p.add_argument("--limit", type=int, default=0)
args = p.parse_args()
YEAR, FACTOR = 2024, 8
TOP_PER_TILE, KEEP, CHECK_EVERY, READERS = 40, 3000, 50, 3
MATCH_KM = 3.0
OUT = aef.HERE.parent / "first-osm-tests" / "out"; DATA = aef.HERE.parent / "first-osm-tests" / "data"
CKPT = OUT / "test6_checkpoint.json"

S = json.load(open(OUT / "test6_seeds.json"))
q = np.asarray(S["q"], np.float32)
seed_polys = [wkt.loads(sd["wkt"]) for sd in S["seeds"]]
seed_pts = np.array([[sd["lat"], sd["lon"]] for sd in S["seeds"]])

# ---------------- tiles: 2024 tiles touching US land ----------------
idx = aef.load_index()
ne_path = DATA / "ne_us.parquet"
if not ne_path.exists():
    ne = gpd.read_file("https://naturalearth.s3.amazonaws.com/110m_cultural/ne_110m_admin_0_countries.zip")
    ne[ne.ADMIN == "United States of America"][["geometry"]].to_parquet(ne_path)
us = gpd.read_parquet(ne_path).geometry.iloc[0].intersection(box(osm.CONUS[1], osm.CONUS[0], osm.CONUS[3], osm.CONUS[2]))
tiles = idx[(idx.year == YEAR) & idx.intersects(us)].copy()
tiles["url"] = tiles.path.map(aef.s3_to_https)
tiles = tiles.sort_values(["utm_zone", "path"])
if args.limit: tiles = tiles.head(args.limit)
print(f"{len(tiles)} tiles touch the contiguous US")

# ---------------- state (fresh or resumed) ----------------
bins = np.linspace(-1, 1, 201); fbins = np.linspace(0.8, 1.0, 201)
state = dict(done=[], objects=[], hist=[0] * 200, fhist=[0] * 200, n_below_08=0, n_cells=0, n_excluded=0, elapsed=0.0)
if args.resume and CKPT.exists():
    state = json.load(open(CKPT)); print(f"resuming: {len(state['done'])} tiles done, {len(state['objects'])} objects so far")
done = set(state["done"])
todo = [row for _, row in tiles.iterrows() if row.url not in done]
hist = np.array(state["hist"], np.int64); fhist = np.array(state["fhist"], np.int64)


BASE_ELAPSED = state["elapsed"]


def save_ckpt():
    state.update(hist=hist.tolist(), fhist=fhist.tolist(), elapsed=BASE_ELAPSED + (time.time() - t_start))
    json.dump(state, open(CKPT, "w"))


def tile_of(row):
    return aef.Tile(row.url, row.crs, row.utm_zone, YEAR, (row.wgs84_west, row.wgs84_south, row.wgs84_east, row.wgs84_north))


def read_with_retry(row, tries=3):
    for a in range(tries):
        try:
            return aef.read_overview(tile_of(row), FACTOR)
        except Exception as e:
            err = e; time.sleep(5 * (a + 1))
    raise err


# ---------------- main loop with bounded prefetch ----------------
# READERS threads download tiles ahead of the main thread (at most READERS+1 in flight, ~256 MB each in RAM);
# all scoring and object ranking happens in the main thread, in tile order, so the checkpoint is deterministic.
t_start = time.time()
ex = ThreadPoolExecutor(READERS)
queue = deque(); it = iter(todo)
for _ in range(READERS + 1):
    row = next(it, None)
    if row is not None: queue.append((row, ex.submit(read_with_retry, row)))
i = 0
while queue:
    row, fut = queue.popleft()
    nxt = next(it, None)
    if nxt is not None: queue.append((nxt, ex.submit(read_with_retry, nxt)))
    try:
        L = fut.result()
    except Exception as e:
        print(f"  !! skipping {row.url.rsplit('/',1)[1]}: {e}"); state.setdefault("failed", []).append(row.url); continue
    i += 1
    # exclusion: seed outlines that touch this tile, padded 1 km
    tb = box(row.wgs84_west, row.wgs84_south, row.wgs84_east, row.wgs84_north)
    here = [pg for pg in seed_polys if pg.intersects(tb)]
    excl = ob.pad_mask(ob.rasterize_geoms(here, L)) if here else np.zeros((L.H, L.W), bool)
    valid = ~L.mask & ~excl; vflat = valid.ravel()
    score = (L.emb @ q).astype(np.float32)
    state["n_cells"] += int(vflat.sum()); state["n_excluded"] += int((excl & ~L.mask).sum())
    sv = score[vflat]
    hist += np.histogram(sv, bins=bins)[0]; fhist += np.histogram(sv, bins=fbins)[0]; state["n_below_08"] += int((sv < 0.8).sum())
    grid = score.reshape(L.H, L.W).copy(); grid[~valid] = -np.inf
    found = 0
    for o in ob.iter_objects(grid, TOP_PER_TILE):
        kk = o["rows"] * L.W + o["cols"]
        lat, lon = L.latlon(o["rows"].mean(), o["cols"].mean())
        state["objects"].append(dict(max=o["max"], mean=float(score[kk].mean()), cells=int(kk.size), ha=float(kk.size * ob.HA),
                                     lat=float(lat), lon=float(lon), zone=row.utm_zone, tile=row.url.rsplit("/", 1)[1]))
        found += 1
    state["done"].append(row.url)
    run = time.time() - t_start; rate = run / i
    print(f"[{len(state['done']):4d}/{len(tiles)}] {row.utm_zone} {row.url.rsplit('/',1)[1][:17]} read {L.seconds:4.1f}s masked {L.mask.mean()*100:3.0f}% "
          f"best {sv.max() if sv.size else float('nan'):.3f} objects {found:2d}  elapsed {(BASE_ELAPSED + run)/60:5.1f} min  ETA {rate*(len(todo)-i)/60:5.1f} min")
    if i % CHECK_EVERY == 0: save_ckpt()
ex.shutdown()
save_ckpt()

# ---------------- merge, match to OSM, metrics ----------------
# Global ranking by max score with a 1 km dedupe (tiles overlap at UTM-zone edges). Each object is matched to its
# nearest OSM aerodrome (all 16k, incl. heliports and closed fields) by great-circle distance on a KD-tree of unit
# vectors; <= MATCH_KM counts as a match. Precision@K = matched share of the top K; recall@K = share of the
# non-seed IATA / ICAO-only airports that have a top-K object within MATCH_KM. No visual check enters these numbers.
objs = sorted(state["objects"], key=lambda d: -d["max"])
kept = []
for o in objs:
    if all(ob.haversine_km(o["lat"], o["lon"], k["lat"], k["lon"]) > 1.0 for k in kept[-400:]) and \
       all(ob.haversine_km(o["lat"], o["lon"], k["lat"], k["lon"]) > 1.0 for k in kept[:-400]):
        kept.append(o)
    if len(kept) >= KEEP: break
for r_, o in enumerate(kept): o["rank"] = r_ + 1

aer = gpd.read_parquet(DATA / "aerodromes.parquet")
seed_keys = {(sd["osm_type"], sd["osm_id"]) for sd in S["seeds"]}
aer["is_seed"] = [(t, int(i)) in seed_keys for t, i in zip(aer.osm_type, aer.osm_id)]
def cls(row):
    if row.closed or "heli" in str(row.aerodrome_type).lower() or "heli" in str(row["name"]).lower(): return "heliport/closed"
    if pd.notna(row.iata): return "IATA"
    if pd.notna(row.icao): return "ICAO-only"
    return "other aerodrome"
aer["cls"] = aer.apply(cls, axis=1)
def xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon); return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]
tree = cKDTree(xyz(aer.lat.values, aer.lon.values))
d, j = tree.query(xyz(np.array([o["lat"] for o in kept]), np.array([o["lon"] for o in kept])))
dkm = 2 * 6371 * np.arcsin(np.clip(d / 2, 0, 1))
for o, dist, jj in zip(kept, dkm, j):
    a = aer.iloc[jj]
    o.update(match=bool(dist <= MATCH_KM), match_km=float(dist), match_name=a["name"], match_cls=a.cls if dist <= MATCH_KM else "no match",
             match_iata=a.iata, match_icao=a.icao, match_is_seed=bool(a.is_seed))
Ks = [k for k in (30, 100, 300, 1000, 3000) if k <= len(kept)]
precision = {str(K): {c: int(sum(o["match_cls"] == c for o in kept[:K])) / K for c in ["IATA", "ICAO-only", "other aerodrome", "heliport/closed", "no match"]} for K in Ks}
recall = {}
for c in ["IATA", "ICAO-only"]:
    tgt = aer[(aer.cls == c) & ~aer.is_seed]
    t2 = cKDTree(xyz(np.array([o["lat"] for o in kept]), np.array([o["lon"] for o in kept])))
    dd, jj = t2.query(xyz(tgt.lat.values, tgt.lon.values))
    ddkm = 2 * 6371 * np.arcsin(np.clip(dd / 2, 0, 1))
    best_rank = np.where(ddkm <= MATCH_KM, np.array([kept[x]["rank"] for x in jj]), 10**9)
    recall[c] = dict(n=int(len(tgt)), at={str(K): float((best_rank <= K).mean()) for K in [100, 300, 1000, 3000] if K <= len(kept)})
fcum = np.cumsum(fhist[::-1])[::-1]
def frac_above(x):
    if x < 0.8: return 1.0
    i_ = int(np.searchsorted(fbins, x, side="right") - 1); return float(fcum[min(max(i_, 0), 199)] / state["n_cells"])
above = {str(n): dict(score=kept[n - 1]["max"], frac_cells=frac_above(kept[n - 1]["max"])) for n in (30, 100, 1000) if len(kept) >= n}

print(f"\n=== top 30 objects ===")
for o in kept[:30]:
    m = f"OSM: {str(o['match_name'])[:30]} ({o['match_cls']}, {o['match_km']:.1f} km)" if o["match"] else "no OSM aerodrome within 3 km"
    print(f"  {o['rank']:2d}. {o['max']:.3f} mean {o['mean']:.3f} {o['ha']:6.0f} ha  {o['lat']:.4f}, {o['lon']:.4f} {o['zone']}  {m}")
print("\nprecision@K by matched class:"); [print(f"  K={K}: " + ", ".join(f"{c} {v*100:.0f}%" for c, v in precision[str(K)].items())) for K in Ks]
print("recall@K:"); [print(f"  {c} (n={v['n']}): " + ", ".join(f"@{K} {r*100:.1f}%" for K, r in v['at'].items())) for c, v in recall.items()]
for n, v in above.items(): print(f"  fraction of {state['n_cells']:,} cells above object #{n} ({v['score']:.3f}): {v['frac_cells']*100:.5f}%")
json.dump(dict(test="test6", year=YEAR, cell_m=80, n_tiles=int(len(tiles)), n_done=len(state["done"]), failed=state.get("failed", []),
               n_cells=state["n_cells"], n_excluded=state["n_excluded"], elapsed_s=BASE_ELAPSED + (time.time() - t_start),
               match_km=MATCH_KM, hist_bins=bins.tolist(), hist=hist.tolist(), fine_bins=fbins.tolist(), fine_hist=fhist.tolist(),
               frac_above=above, precision=precision, recall=recall,
               aerodrome_counts=aer.cls.value_counts().to_dict(), objects=kept),
          open(OUT / "test6_airports.json", "w"), indent=1)
print(f"\nwrote out/test6_airports.json\n{aef.ATTRIBUTION}\n{osm.OSM_ATTRIBUTION}")
