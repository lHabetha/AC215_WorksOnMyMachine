"""Test 4: multi-seed solar search over 117 tiles (southern CA, NV, AZ), no threshold.

Seeds: 8 utility-scale solar farms whose 80 m cell was confirmed on satellite
imagery (chips in the report). Every 80 m cell of every 2024 tile intersecting
the box lon -121.5..-110.5, lat 32..37.5 is scored three ways:
  A  "avg-seed":  cosine to the normalised mean of the 8 seed vectors
  B  "avg-sims":  mean of the 8 per-seed cosines  (mathematically the same
                  ranking as A up to a constant factor; computed anyway to check)
  C  "max-sim":   the best of the 8 per-seed cosines (nearest seed wins)  [extra]
Cells within 1 km of any seed are excluded. Hits are made distinct by greedy
non-maximum suppression: take the best remaining cell, drop everything within
1 km of it, repeat. Top 20 per method are kept, plus the top 200 for plots.
Usage: uv run python -u test4_seed_search.py
"""
import functools, json, time
import numpy as np
import geopandas as gpd
from shapely.geometry import box
from scipy import ndimage
import aef

print = functools.partial(print, flush=True)

SEEDS = [  # confirmed on Esri imagery 24 Sep 2026 (see report chips)
    dict(name="Topaz Solar Farm, San Luis Obispo Co. CA", lat=35.3795, lon=-120.0607),
    dict(name="California Valley Solar Ranch, CA", lat=35.36875, lon=-120.03263),
    dict(name="Antelope Valley / Solar Star area, Kern Co. CA", lat=34.8343, lon=-118.3926),
    dict(name="small array near Edwards AFB, Kern Co. CA", lat=35.02344, lon=-118.02206),
    dict(name="Desert Sunlight, Riverside Co. CA", lat=33.82907, lon=-115.39675),
    dict(name="Copper Mountain, Boulder City NV", lat=35.77917, lon=-114.98947),
    dict(name="Mesquite Solar, Arlington AZ", lat=33.34250, lon=-112.92950),
    dict(name="Agua Caliente, Dateland AZ", lat=32.96678, lon=-113.49126),
]
BBOX = (-121.5, 32.0, -110.5, 37.5)
YEAR, FACTOR = 2024, 8
EXCL_M, NMS_M = 1000.0, 1000.0
TOP_PER_TILE, KEEP = 40, 200
METHODS = ["avg_seed", "avg_sims", "max_sim"]

idx = aef.load_index()
tiles = idx[(idx.year == YEAR) & idx.intersects(box(*BBOX))]
print(f"{len(tiles)} tiles in bbox {BBOX}")

# --- phase 1: seed vectors --------------------------------------------------
layers = {}
seed_vecs = []
for s in SEEDS:
    t = aef.find_tile(idx, s["lat"], s["lon"], YEAR)
    if t.url not in layers:
        layers[t.url] = aef.read_overview(t, FACTOR)
    L = layers[t.url]
    v = L.vec(s["lat"], s["lon"])
    assert np.linalg.norm(v) > 0, f"seed {s['name']} is masked"
    s["tile"] = t.url
    seed_vecs.append(v)
S = np.stack(seed_vecs)                      # (8, 64)
q_avg = S.mean(0); q_avg /= np.linalg.norm(q_avg)
seed_sim = S @ S.T
print("seed x seed cosine matrix:")
for s, row in zip(SEEDS, seed_sim):
    print(f"  {s['name'][:38]:<38s}", " ".join(f"{x:.2f}" for x in row))
print(f"seeds' cosine to avg-seed vector: {np.round(S @ q_avg, 3).tolist()}")


def haversine_km(lat1, lon1, lat2, lon2):
    p = np.pi / 180
    a = np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(a))


def nms(score, L, n, radius_cells):
    """Greedy non-maximum suppression on a (H,W) score grid. Returns list of (r, c, score)."""
    flat = score.ravel()
    k = min(flat.size, 20000)
    cand = np.argpartition(-flat, k - 1)[:k]
    cand = cand[np.argsort(-flat[cand])]
    taken = []
    rr, cc = np.divmod(cand, L.W)
    alive = np.ones(k, bool)
    for i in range(k):
        if not alive[i] or not np.isfinite(flat[cand[i]]):
            continue
        taken.append((int(rr[i]), int(cc[i]), float(flat[cand[i]])))
        if len(taken) >= n:
            break
        d2 = (rr - rr[i]) ** 2 + (cc - cc[i]) ** 2
        alive &= d2 > radius_cells ** 2
    return taken


def blob_ha(score, r, c, L, drop=0.05, half=40):
    """Hectares of the connected group of cells around (r,c) scoring >= score[r,c]-drop, inside a 6.4 km box."""
    r0, c0 = max(r - half, 0), max(c - half, 0)
    win = score[r0:r + half + 1, c0:c + half + 1]
    lab, _ = ndimage.label(win >= score[r, c] - drop, structure=np.ones((3, 3)))
    return float((lab == lab[r - r0, c - c0]).sum() * L.pixel_m ** 2 / 1e4)


# --- phase 2: stream all tiles --------------------------------------------
hits = {m: [] for m in METHODS}
bins = np.linspace(-1, 1, 201)
hist = {m: np.zeros(200, np.int64) for m in METHODS}
n_cells = 0
t_start = time.time()
for i, (_, row) in enumerate(tiles.iterrows()):
    url = aef.s3_to_https(row.path)
    tile = aef.Tile(url, row.crs, row.utm_zone, YEAR, (row.wgs84_west, row.wgs84_south, row.wgs84_east, row.wgs84_north))
    L = layers.pop(url, None) or aef.read_overview(tile, FACTOR)
    valid = ~L.mask.ravel()
    per_seed = L.emb @ S.T                                        # (N, 8)
    scores = {"avg_seed": L.emb @ q_avg, "avg_sims": per_seed.mean(1), "max_sim": per_seed.max(1)}
    # exclusion: 1 km around every seed (in this tile's grid; seeds outside the tile simply fall outside)
    excl = np.zeros((L.H, L.W), bool)
    rad = EXCL_M / L.pixel_m
    for s in SEEDS:
        r, c = L.rc(s["lat"], s["lon"])
        if -rad <= r < L.H + rad and -rad <= c < L.W + rad:
            rr, cc = np.ogrid[:L.H, :L.W]
            excl |= (rr - r) ** 2 + (cc - c) ** 2 <= rad ** 2
    n_cells += int(valid.sum())
    for m in METHODS:
        sc = scores[m].astype(np.float32)
        hist[m] += np.histogram(sc[valid], bins=bins)[0]
        grid = sc.reshape(L.H, L.W).copy()
        grid[L.mask | excl] = -np.inf
        for r, c, v in nms(grid, L, TOP_PER_TILE, NMS_M / L.pixel_m):
            lat, lon = L.latlon(r, c)
            k = r * L.W + c
            dists = haversine_km(lat, lon, np.array([s["lat"] for s in SEEDS]), np.array([s["lon"] for s in SEEDS]))
            j = int(dists.argmin())
            hits[m].append(dict(lat=lat, lon=lon, score=v, tile=url.rsplit("/", 1)[1], zone=row.utm_zone,
                                per_seed=[float(x) for x in per_seed[k]], blob_ha=blob_ha(grid, r, c, L),
                                nearest_seed=SEEDS[j]["name"], nearest_seed_km=float(dists[j])))
    print(f"[{i+1:3d}/{len(tiles)}] {row.utm_zone} {url.rsplit('/',1)[1][:17]}  read {L.seconds:4.1f}s  "
          f"masked {L.mask.mean()*100:3.0f}%  best avg_seed {scores['avg_seed'][valid].max():.3f}  "
          f"elapsed {time.time()-t_start:5.0f}s")

# --- merge across tiles: global NMS at 1 km, keep top KEEP ------------------
final = {}
for m in METHODS:
    cand = sorted(hits[m], key=lambda d: -d["score"])
    kept = []
    for h in cand:
        if all(haversine_km(h["lat"], h["lon"], k["lat"], k["lon"]) > NMS_M / 1000 for k in kept):
            kept.append(h)
        if len(kept) >= KEEP:
            break
    final[m] = kept
same = [(round(a["lat"], 4), round(a["lon"], 4)) for a in final["avg_seed"][:KEEP]] == \
       [(round(b["lat"], 4), round(b["lon"], 4)) for b in final["avg_sims"][:KEEP]]
print(f"\navg_seed and avg_sims give the same top-{KEEP} locations in the same order: {same}")
for m in METHODS:
    print(f"\n=== {m}: top 20 (>= 1 km from every seed and from each other) ===")
    for i, h in enumerate(final[m][:20]):
        print(f"  {i+1:2d}. {h['score']:.3f}  {h['lat']:.4f}, {h['lon']:.4f}  {h['zone']}  blob {h['blob_ha']:6.0f} ha  "
              f"nearest seed {h['nearest_seed_km']:6.1f} km ({h['nearest_seed'][:28]})")

aef.OUT.mkdir(exist_ok=True)
json.dump(dict(test="test4", year=YEAR, cell_m=80, bbox=BBOX, n_tiles=len(tiles), n_cells=n_cells,
               exclusion_m=EXCL_M, nms_m=NMS_M, seeds=SEEDS, seed_matrix=seed_sim.tolist(),
               seed_to_avg=(S @ q_avg).tolist(), avg_seed_equals_avg_sims=same,
               hist_bins=bins.tolist(), hist={m: hist[m].tolist() for m in METHODS},
               results={m: final[m] for m in METHODS}, elapsed_s=time.time() - t_start),
          open(aef.OUT / "test4_seed_search.json", "w"), indent=1)
print(f"\nwrote out/test4_seed_search.json in {time.time()-t_start:.0f}s\n{aef.ATTRIBUTION}")
