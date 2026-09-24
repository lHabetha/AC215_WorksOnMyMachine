"""Test 5: object-level 8-seed solar search, seed farms fully excluded, top 30 objects, leave-one-out recall.

Same 8 confirmed seeds, same 117 tiles (lon -121.5..-110.5, lat 32..37.5), same 80 m cells as test 4.
  score(cell) = cosine to the normalised mean of the 8 seed vectors (one 64-d dot product per cell).
Seed farms are excluded as OBJECTS: the connected group of cells scoring >= SEED_LEVEL against that seed's own
vector, with 500 m gaps bridged (panel blocks are separated by roads), padded by 1 km.
Hits are OBJECTS too: from the best remaining cell, the connected group of cells scoring within OBJ_LEVEL_DROP of
it (same gap bridging); the object padded by 1 km is then removed and the next best cell is taken.
Leave-one-out: for each seed i, search with the other 7 and record how many cells / distinct places score
above seed i's own farm.
Usage: uv run python -u test5_seed_objects.py
"""
import functools, json, time
import numpy as np
import geopandas as gpd
from shapely.geometry import box
from scipy import ndimage
import aef

print = functools.partial(print, flush=True)

SEEDS = [  # identical to test 4; every cell confirmed on Esri imagery 24 Sep 2026
    dict(name="Topaz Solar Farm, San Luis Obispo Co. CA", lat=35.3795, lon=-120.0607, known_ha=1900),
    dict(name="California Valley Solar Ranch, CA", lat=35.36875, lon=-120.03263, known_ha=800),
    dict(name="Antelope Valley / Solar Star area, Kern Co. CA", lat=34.8343, lon=-118.3926, known_ha=1300),
    dict(name="small array near Edwards AFB, Kern Co. CA", lat=35.02344, lon=-118.02206, known_ha=50),
    dict(name="Desert Sunlight, Riverside Co. CA", lat=33.82907, lon=-115.39675, known_ha=1600),
    dict(name="Copper Mountain, Boulder City NV", lat=35.77917, lon=-114.98947, known_ha=1600),
    dict(name="Mesquite Solar, Arlington AZ", lat=33.34250, lon=-112.92950, known_ha=900),
    dict(name="Agua Caliente, Dateland AZ", lat=32.96678, lon=-113.49126, known_ha=950),
]
BBOX = (-121.5, 32.0, -110.5, 37.5)
YEAR, FACTOR = 2024, 8
CELL_M = 10 * FACTOR
OBJ_LEVEL_DROP, SEED_LEVEL = 0.05, 0.85
CLOSE_M, PAD_M, BOX_KM = 500, 1000, 10
TOP_PER_TILE, KEEP, SHOW = 40, 200, 30
LOO_MAX_PLACES = 2000
CLOSE_C, PAD_C, BOX_C = CLOSE_M / CELL_M, int(PAD_M / CELL_M) + 1, int(BOX_KM * 1000 / CELL_M)
HA = CELL_M ** 2 / 1e4


def disc(radius_cells):
    r = int(np.ceil(radius_cells)); y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y) <= radius_cells ** 2


def grow_object(mask, r, c, close_cells=CLOSE_C, box_cells=BOX_C):
    """Connected object containing (r,c) in a boolean grid, after bridging gaps of `close_cells`.
    Returns (cells: bool window, (r0, c0) window offset); cells are the UNdilated mask cells of the component."""
    H, W = mask.shape
    r0, r1 = max(r - box_cells, 0), min(r + box_cells + 1, H)
    c0, c1 = max(c - box_cells, 0), min(c + box_cells + 1, W)
    win = mask[r0:r1, c0:c1]
    assert win[r - r0, c - c0], "start cell must be inside the mask"
    dil = ndimage.binary_dilation(win, structure=disc(close_cells))
    lab, _ = ndimage.label(dil, structure=np.ones((3, 3)))
    cells = win & (lab == lab[r - r0, c - c0])
    return cells, (r0, c0)


def paint_padded(target, cells, off, value, pad_cells=PAD_C):
    """Set target[...] = value on `cells` dilated by pad_cells (handles window edges)."""
    r0, c0 = off; h, w = cells.shape; H, W = target.shape
    R0, C0 = max(r0 - pad_cells, 0), max(c0 - pad_cells, 0)
    R1, C1 = min(r0 + h + pad_cells, H), min(c0 + w + pad_cells, W)
    big = np.zeros((R1 - R0, C1 - C0), bool)
    big[r0 - R0:r0 - R0 + h, c0 - C0:c0 - C0 + w] = cells
    big = ndimage.binary_dilation(big, structure=disc(pad_cells))
    target[R0:R1, C0:C1][big] = value


def haversine_km(lat1, lon1, lat2, lon2):
    p = np.pi / 180
    a = np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(a))


def nms_count(grid, radius_cells, max_n):
    """Number of distinct places (>= radius apart) among finite cells of grid, greedy by score, capped at max_n."""
    flat = grid.ravel(); W = grid.shape[1]
    cand = np.flatnonzero(np.isfinite(flat))
    if cand.size == 0:
        return 0
    if cand.size > 50000:
        cand = cand[np.argpartition(-flat[cand], 49999)[:50000]]
    cand = cand[np.argsort(-flat[cand])]
    rr, cc = np.divmod(cand, W); alive = np.ones(cand.size, bool); n = 0
    for i in range(cand.size):
        if not alive[i]:
            continue
        n += 1
        if n >= max_n:
            break
        alive &= (rr - rr[i]) ** 2 + (cc - cc[i]) ** 2 > radius_cells ** 2
    return n


SEED_LAT = np.array([s["lat"] for s in SEEDS]); SEED_LON = np.array([s["lon"] for s in SEEDS])
idx = aef.load_index()
tiles = idx[(idx.year == YEAR) & idx.intersects(box(*BBOX))]
print(f"{len(tiles)} tiles in bbox {BBOX}; cells are {CELL_M} m")

# ---------------- phase 1: seed vectors, seed objects, exclusion masks, LOO reference scores --------------
layers, excl = {}, {}
for s in SEEDS:
    t = aef.find_tile(idx, s["lat"], s["lon"], YEAR)
    if t.url not in layers:
        layers[t.url] = aef.read_overview(t, FACTOR)
    s["tile"] = t.url
    s["rc"] = layers[t.url].rc(s["lat"], s["lon"])
S = np.stack([layers[s["tile"]].vec(s["lat"], s["lon"]) for s in SEEDS])   # (8, 64)
assert (np.linalg.norm(S, axis=1) > 0).all()
q = S.mean(0); q /= np.linalg.norm(q)
seed_to_q = S @ q
loo_sum = S.sum(0)[None, :] - S                                             # (8, 64) sums of the other 7
loo_norm = np.linalg.norm(loo_sum, axis=1)
Q_loo = loo_sum / loo_norm[:, None]                                         # (8, 64) unit LOO queries
print("seed x seed cosine matrix:")
for s, row in zip(SEEDS, S @ S.T):
    print(f"  {s['name'][:38]:<38s}", " ".join(f"{x:.2f}" for x in row))

for i, s in enumerate(SEEDS):
    L = layers[s["tile"]]
    self_sim = (L.emb @ S[i]).reshape(L.H, L.W)
    cells, off = grow_object(self_sim >= SEED_LEVEL, *s["rc"])
    rr, cc = np.nonzero(cells); rr = rr + off[0]; cc = cc + off[1]
    k = rr * L.W + cc
    sc_q = L.emb[k] @ q
    s.update(object_ha=float(cells.sum() * HA), object_cells=int(cells.sum()),
             centroid=L.latlon(rr.mean(), cc.mean()),
             bbox_latlon=[L.latlon(rr.max(), cc.min()), L.latlon(rr.min(), cc.max())],
             q_max=float(sc_q.max()), q_mean=float(sc_q.mean()), cos_to_q=float(seed_to_q[i]),
             loo_ref=float((L.emb[k] @ Q_loo[i]).max()))
    ex = excl.setdefault(s["tile"], np.zeros((L.H, L.W), bool))
    paint_padded(ex, cells, off, True)
    flag = "  <-- WARNING: implausible size" if not (5 <= s["object_ha"] <= 5000) else ""
    print(f"  seed {i+1} object {s['object_ha']:7.0f} ha (known ~{s['known_ha']} ha)  score under q max {s['q_max']:.3f} "
          f"mean {s['q_mean']:.3f}  cos(seed,q) {s['cos_to_q']:.3f}  LOO ref {s['loo_ref']:.3f}{flag}")

# ---------------- phase 2: stream all tiles ------------------------------------------------------------
objects = []
bins = np.linspace(-1, 1, 201); hist = np.zeros(200, np.int64)
fbins = np.linspace(0.8, 1.0, 201); fhist = np.zeros(200, np.int64); n_below_08 = 0
loo_cells = np.zeros(len(SEEDS), np.int64); loo_places = np.zeros(len(SEEDS), np.int64)
n_cells = 0; t_start = time.time()
for ti, (_, row) in enumerate(tiles.iterrows()):
    url = aef.s3_to_https(row.path)
    tile = aef.Tile(url, row.crs, row.utm_zone, YEAR, (row.wgs84_west, row.wgs84_south, row.wgs84_east, row.wgs84_north))
    L = layers.pop(url, None) or aef.read_overview(tile, FACTOR)
    ex = excl.get(url, np.zeros((L.H, L.W), bool))
    valid = ~L.mask & ~ex
    vflat = valid.ravel()
    per_seed = (L.emb @ S.T).astype(np.float32)                              # (N, 8)
    score = (L.emb @ q).astype(np.float32)
    n_cells += int(vflat.sum())
    hist += np.histogram(score[vflat], bins=bins)[0]
    fhist += np.histogram(score[vflat], bins=fbins)[0]; n_below_08 += int((score[vflat] < 0.8).sum())
    # leave-one-out: score under the other-7 query is a linear combination of the per-seed cosines
    for i in range(len(SEEDS)):
        sc_i = (per_seed.sum(1) - per_seed[:, i]) / loo_norm[i]
        above = vflat & (sc_i > SEEDS[i]["loo_ref"])
        loo_cells[i] += int(above.sum())
        if above.any() and loo_places[i] < LOO_MAX_PLACES:
            g = np.full(L.H * L.W, -np.inf, np.float32); g[above] = sc_i[above]
            loo_places[i] += nms_count(g.reshape(L.H, L.W), 1000 / CELL_M, LOO_MAX_PLACES - int(loo_places[i]))
    # hit objects
    grid = score.reshape(L.H, L.W).copy(); grid[~valid] = -np.inf
    found = 0
    for _ in range(TOP_PER_TILE):
        k = int(grid.argmax()); v = float(grid.flat[k])
        if not np.isfinite(v):
            break
        r, c = divmod(k, L.W)
        cells, off = grow_object(grid >= v - OBJ_LEVEL_DROP, r, c)
        rr, cc = np.nonzero(cells); rr = rr + off[0]; cc = cc + off[1]
        kk = rr * L.W + cc
        lat, lon = L.latlon(rr.mean(), cc.mean()); mlat, mlon = L.latlon(r, c)
        dists = haversine_km(lat, lon, SEED_LAT, SEED_LON); j = int(dists.argmin())
        objects.append(dict(max=v, mean=float(score[kk].mean()), cells=int(kk.size), ha=float(kk.size * HA),
                            lat=lat, lon=lon, max_lat=mlat, max_lon=mlon, zone=row.utm_zone, tile=url.rsplit("/", 1)[1],
                            per_seed=[float(x) for x in per_seed[k]], nearest_seed=SEEDS[j]["name"], nearest_seed_km=float(dists[j])))
        paint_padded(grid, cells, off, -np.inf)
        found += 1
    print(f"[{ti+1:3d}/{len(tiles)}] {row.utm_zone} {url.rsplit('/',1)[1][:17]}  read {L.seconds:4.1f}s  masked {L.mask.mean()*100:3.0f}%  "
          f"excluded {ex.sum()*HA:6.0f} ha  best {score[vflat].max() if vflat.any() else float('nan'):.3f}  objects {found:2d}  "
          f"elapsed {time.time()-t_start:5.0f}s")

# ---------------- merge ------------------------------------------------------------------------------
objects.sort(key=lambda d: -d["max"])
kept = []
for o in objects:
    if all(haversine_km(o["lat"], o["lon"], k["lat"], k["lon"]) > 1.0 for k in kept):
        kept.append(o)
    if len(kept) >= KEEP:
        break
for i, o in enumerate(kept):
    o["rank"] = i + 1
fcum = np.cumsum(fhist[::-1])[::-1]   # cells with score >= fbins[i]
def frac_above(x):
    i = int(np.searchsorted(fbins, x, side="right") - 1)
    return float(fcum[min(max(i, 0), 199)] / n_cells) if x >= 0.8 else float((n_cells - n_below_08 + 0) / n_cells)
above = {str(n): dict(score=kept[n - 1]["max"], frac_cells=frac_above(kept[n - 1]["max"])) for n in (10, 30, 100) if len(kept) >= n}

print(f"\n=== top {SHOW} objects (seed farms excluded as objects + 1 km; objects >= 1 km apart) ===")
for o in kept[:SHOW]:
    print(f"  {o['rank']:2d}. max {o['max']:.3f} mean {o['mean']:.3f}  {o['ha']:6.0f} ha  {o['lat']:.4f}, {o['lon']:.4f}  {o['zone']}  "
          f"nearest seed {o['nearest_seed_km']:6.1f} km ({o['nearest_seed'][:26]})")
print("\n=== leave-one-out: search with the other 7 seeds, where does this seed's own farm land? ===")
for i, s in enumerate(SEEDS):
    print(f"  {s['name'][:40]:<40s} own-farm score {s['loo_ref']:.3f}  cells above {loo_cells[i]:8d} ({loo_cells[i]*HA:9.0f} ha)  "
          f"distinct places above {loo_places[i]:5d}{'+' if loo_places[i] >= LOO_MAX_PLACES else ''}  -> rank {loo_places[i]+1}")
for n, v in above.items():
    print(f"  fraction of all {n_cells:,} cells scoring above object #{n} ({v['score']:.3f}): {v['frac_cells']*100:.4f}%")

aef.OUT.mkdir(exist_ok=True)
json.dump(dict(test="test5", year=YEAR, cell_m=CELL_M, bbox=BBOX, n_tiles=len(tiles), n_cells=n_cells,
               params=dict(obj_level_drop=OBJ_LEVEL_DROP, seed_level=SEED_LEVEL, close_m=CLOSE_M, pad_m=PAD_M, box_km=BOX_KM,
                           top_per_tile=TOP_PER_TILE, keep=KEEP, show=SHOW, loo_max_places=LOO_MAX_PLACES),
               seeds=[{k: v for k, v in s.items() if k != "rc"} for s in SEEDS],
               seed_matrix=(S @ S.T).tolist(), seed_to_q=seed_to_q.tolist(),
               loo=[dict(name=s["name"], ref=s["loo_ref"], cells_above=int(loo_cells[i]), ha_above=float(loo_cells[i] * HA),
                         places_above=int(loo_places[i]), capped=bool(loo_places[i] >= LOO_MAX_PLACES)) for i, s in enumerate(SEEDS)],
               hist_bins=bins.tolist(), hist=hist.tolist(), fine_bins=fbins.tolist(), fine_hist=fhist.tolist(), n_below_08=n_below_08,
               frac_above=above, objects=kept, elapsed_s=time.time() - t_start),
          open(aef.OUT / "test5_seed_objects.json", "w"), indent=1)
print(f"\nwrote out/test5_seed_objects.json in {time.time()-t_start:.0f}s\n{aef.ATTRIBUTION}")
