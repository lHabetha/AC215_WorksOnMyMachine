# cluster10m run (v2: converged k-means)

Prefix: `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/` (v1 results at the root, v2 under `v2/`; the v1 report is kept as `REPORT-v1-early-centroids.md`). Updated 2026-10-16 22:22 UTC. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap contributors, ODbL.

## Status (v2 steps)

| step | status | start (UTC) | end (UTC) | minutes |
|---|---|---|---|---|
| assign_k131072 | ok | 10-16 18:15 | 10-16 20:03 | 108.0 |
| assign_k65536-sub25000000 | ok | 10-16 20:38 | 10-16 21:50 | 72.5 |
| assign_k65536 | ok | 10-16 16:18 | 10-16 17:31 | 73.6 |
| eval_k131072 | ok | 10-16 20:33 | 10-16 20:36 | 3.4 |
| eval_k65536-sub25000000 | ok | 10-16 22:19 | 10-16 22:22 | 3.0 |
| eval_k65536 | ok | 10-16 18:01 | 10-16 18:04 | 3.0 |
| inputs | ok | 10-16 15:56 | 10-16 15:56 | 0.0 |
| layout_k131072 | ok | 10-16 20:04 | 10-16 20:33 | 29.1 |
| layout_k65536-sub25000000 | ok | 10-16 21:50 | 10-16 22:19 | 28.7 |
| layout_k65536 | ok | 10-16 17:32 | 10-16 18:01 | 29.1 |
| osm | ok | 10-16 18:04 | 10-16 18:11 | 7.2 |
| subset | ok | 10-16 15:56 | 10-16 16:12 | 15.2 |
| train_k131072 | ok | 10-16 18:11 | 10-16 18:15 | 4.3 |
| train_k65536-sub25000000 | ok | 10-16 20:36 | 10-16 20:38 | 1.5 |
| train_k65536 | ok | 10-16 16:12 | 10-16 16:18 | 5.9 |

## Decisions (v2)

- **Why v2.** v1 trained with FAISS, which sums its objective in float32: with 100M points of cosine ~0.96 the sum
  stalled at 2^24 = 16,777,216, FAISS reported "objective did not change" and stopped after 3 iterations (k = 65,536,
  and the 25M run) or 5 (k = 131,072). v1 results stay untouched under the prefix root; v2 writes to `v2/`.
- **Training (c10.train2).** Explicit iterations warm-started from the v1 centroids: HNSW assignment (efSearch 32, as
  in v1; brute force is memory-bound at ~40k points/s, step 0), centroid = normalised float64 sum of its points,
  empty clusters re-seeded by splitting the largest (FAISS's rule), quality = mean cosine of the same 1M check points
  as v1 to their nearest centroid (HNSW ef 128), in float64. Stop: relative change < 1e-4 in 2 consecutive
  iterations, at most 50.
- **Same subset, same exact reference.** The VM stopped after v1 (its self-shutdown could not be held back), which
  wiped the local SSD: v2 re-reads exactly the v1 subset tiles (checked: same tile list and valid-cell count) and
  reuses the v1 exact top-20,000 lists (exact search does not depend on the centroids).
- **Latency percentiles.** v1 stored median and p90 only; v2 stores every query's time, so p50/p95 for v2 and
  p50/p90 for v1 are compared (no v1 p95 exists).
- **OSM 10 m vs 40 m.** Queries: the seeds-v2 airport and solar-farm queries (the concepts with an OSM reference),
  seeds valid at both levels. Showdown rules (objects within 500 m, hit = cell within 100 m of the polygon). Same
  ground area: top 10,000 cells at 40 m vs top 160,000 at 10 m (also top 10,000 at 10 m). 10 m objects are linked
  on their 40 m parent cells (pairwise linkage of 160,000 dense 10 m cells is ~10^9 pairs); details in
  c10/osmcompare.py.
- **Order.** k = 65,536 chain, then OSM, then k = 131,072, then the 25M variant (owner's priority).


### Training k65536

Centroids: `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/train-k65536/centroids-k65536.npy`

```json
{
 "k": 65536,
 "n": 100000000,
 "init": "/mnt/data/c10v2/v1/train-k65536/centroids-k65536.npy",
 "iterations_run": 6,
 "stopped": "converged",
 "tol": 0.0001,
 "max_iter": 50,
 "train_ef": 32,
 "train_s": 329.1,
 "check_mean_cos_final": 0.9639236762943864,
 "check_hnsw128_agreement_with_brute": 0.99996,
 "empty_clusters_final": 0,
 "largest_share_final": 5.606e-05,
 "gini_final": 0.18762,
 "done": true
}
```

| iter | check mean cos | rel. change | empty re-seeded | largest share | Gini | s |
|---|---|---|---|---|---|---|
| 0 (v1) | 0.962983 | | | | | |
| 1 | 0.963302 | 3.31e-04 | 1 | 6.23e-05 | 0.19967 | 21.6 |
| 2 | 0.963512 | 2.18e-04 | 0 | 5.78e-05 | 0.19286 | 21.7 |
| 3 | 0.963659 | 1.53e-04 | 1 | 5.87e-05 | 0.18953 | 20.4 |
| 4 | 0.963770 | 1.15e-04 | 0 | 5.37e-05 | 0.18795 | 21.6 |
| 5 | 0.963856 | 8.86e-05 | 0 | 5.52e-05 | 0.18736 | 29.1 |
| 6 | 0.963924 | 7.07e-05 | 1 | 5.60e-05 | 0.18738 | 27.8 |

### k65536: v1 (early centroids) vs v2 (converged)

Recall = mean over 38 queries (tie-aware, exact int8 re-rank of every scanned cell); latency = one query at a time, page cache dropped once per share.

| share | recall@50 v1 → v2 | recall@1000 v1 → v2 | clusters v1 → v2 | latency v1 p50/p90 | v2 p50/p95 ms |
|---|---|---|---|---|---|
| 0.05 % | 0.9863 → 0.9837 | 0.9647 → 0.9654 | 26 → 24 | 180/245 | 170/255 |
| 0.1 % | 0.9953 → 0.9963 | 0.9854 → 0.9873 | 52 → 50 | 171/220 | 177/262 |
| 0.2 % | 0.9995 → 0.9984 | 0.994 → 0.9943 | 99 → 103 | 289/422 | 289/462 |
| 0.4 % | 1.0 → 0.9995 | 0.9981 → 0.9983 | 199 → 195 | 532/776 | 535/833 |
| 1 % | 1.0 → 1.0 | 0.9998 → 0.9996 | 499 → 493 | 1178/1896 | 1167/1926 |

| cluster sizes | gini | share_in_largest_1pct | max | median | empty |
|---|---|---|---|---|---|
| v1 | 0.6016 | 0.0894 | 4816859 | 85965.5 | 2365 |
| v2 | 0.6065 | 0.0905 | 4469088 | 84048.0 | 2360 |

Worst query recall@1000 (v2) per share: {'0.0005': 0.797, '0.001': 0.894, '0.002': 0.927, '0.004': 0.973, '0.01': 0.986}

Assignment k65536: ef 24, 2,325,441 cells/s wall (69 min); grids `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/assign-k65536/grids/`.

### Training k131072

Centroids: `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/train-k131072/centroids-k131072.npy`

```json
{
 "k": 131072,
 "n": 100000000,
 "init": "/mnt/data/c10v2/v1/train-k131072/centroids-k131072.npy",
 "iterations_run": 3,
 "stopped": "converged",
 "tol": 0.0001,
 "max_iter": 50,
 "train_ef": 32,
 "train_s": 227.7,
 "check_mean_cos_final": 0.9673988139263392,
 "check_hnsw128_agreement_with_brute": 0.99992,
 "empty_clusters_final": 7,
 "largest_share_final": 4.521e-05,
 "gini_final": 0.184,
 "done": true
}
```

| iter | check mean cos | rel. change | empty re-seeded | largest share | Gini | s |
|---|---|---|---|---|---|---|
| 0 (v1) | 0.967089 | | | | | |
| 1 | 0.967241 | 1.57e-04 | 9 | 5.49e-05 | 0.18674 | 28.2 |
| 2 | 0.967317 | 7.89e-05 | 7 | 2.70e-05 | 0.18494 | 28.2 |
| 3 | 0.967399 | 8.43e-05 | 2 | 5.16e-05 | 0.18412 | 28.6 |

### k131072: v1 (early centroids) vs v2 (converged)

Recall = mean over 38 queries (tie-aware, exact int8 re-rank of every scanned cell); latency = one query at a time, page cache dropped once per share.

| share | recall@50 v1 → v2 | recall@1000 v1 → v2 | clusters v1 → v2 | latency v1 p50/p90 | v2 p50/p95 ms |
|---|---|---|---|---|---|
| 0.05 % | 0.9884 → 0.9868 | 0.9737 → 0.9723 | 49 → 50 | 205/354 | 211/355 |
| 0.1 % | 0.9984 → 0.9979 | 0.9903 → 0.989 | 95 → 99 | 206/310 | 193/322 |
| 0.2 % | 0.9995 → 0.9995 | 0.9974 → 0.9971 | 202 → 203 | 376/608 | 373/636 |
| 0.4 % | 0.9995 → 0.9995 | 0.9989 → 0.9989 | 403 → 401 | 718/1011 | 688/1078 |
| 1 % | 1.0 → 0.9995 | 0.9999 → 0.9998 | 977 → 967 | 1390/2456 | 1382/2524 |

| cluster sizes | gini | share_in_largest_1pct | max | median | empty |
|---|---|---|---|---|---|
| v1 | 0.6312 | 0.0967 | 2854502 | 38204.5 | 6129 |
| v2 | 0.6336 | 0.0966 | 2908110 | 37699.0 | 6302 |

Worst query recall@1000 (v2) per share: {'0.0005': 0.813, '0.001': 0.909, '0.002': 0.959, '0.004': 0.976, '0.01': 0.995}

Assignment k131072: ef 32, 1,637,553 cells/s wall (99 min); grids `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/assign-k131072/grids/`.

### Training k65536-sub25000000

Centroids: `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/train-k65536-sub25000000/centroids-k65536.npy`

```json
{
 "k": 65536,
 "n": 25000000,
 "init": "/mnt/data/c10v2/v1/train-k65536-sub25000000/centroids-k65536.npy",
 "iterations_run": 6,
 "stopped": "converged",
 "tol": 0.0001,
 "max_iter": 50,
 "train_ef": 32,
 "train_s": 80.2,
 "check_mean_cos_final": 0.9637291820726097,
 "check_hnsw128_agreement_with_brute": 0.99997,
 "empty_clusters_final": 0,
 "largest_share_final": 5.34e-05,
 "gini_final": 0.18942,
 "done": true
}
```

| iter | check mean cos | rel. change | empty re-seeded | largest share | Gini | s |
|---|---|---|---|---|---|---|
| 0 (v1) | 0.962872 | | | | | |
| 1 | 0.963166 | 3.06e-04 | 9 | 7.50e-05 | 0.20254 | 6.8 |
| 2 | 0.963356 | 1.97e-04 | 0 | 5.58e-05 | 0.1956 | 6.4 |
| 3 | 0.963489 | 1.39e-04 | 1 | 5.56e-05 | 0.19222 | 6.3 |
| 4 | 0.963591 | 1.05e-04 | 1 | 5.48e-05 | 0.1905 | 6.3 |
| 5 | 0.963667 | 7.90e-05 | 0 | 5.55e-05 | 0.18972 | 6.4 |
| 6 | 0.963729 | 6.48e-05 | 3 | 5.62e-05 | 0.18954 | 6.5 |

### k65536-sub25000000: v1 (early centroids) vs v2 (converged)

Recall = mean over 38 queries (tie-aware, exact int8 re-rank of every scanned cell); latency = one query at a time, page cache dropped once per share.

| share | recall@50 v1 → v2 | recall@1000 v1 → v2 | clusters v1 → v2 | latency v1 p50/p90 | v2 p50/p95 ms |
|---|---|---|---|---|---|
| 0.05 % | 0.9832 → 0.9832 | 0.9718 → 0.966 | 24 → 25 | 178/251 | 172/272 |
| 0.1 % | 0.9921 → 0.9937 | 0.9878 → 0.9873 | 49 → 49 | 173/236 | 181/262 |
| 0.2 % | 0.9989 → 1.0 | 0.9963 → 0.9961 | 96 → 103 | 278/409 | 305/452 |
| 0.4 % | 0.9995 → 1.0 | 0.9994 → 0.9993 | 195 → 201 | 535/777 | 563/820 |
| 1 % | 1.0 → 1.0 | 0.9998 → 0.9998 | 497 → 492 | 1191/1831 | 1233/1993 |

| cluster sizes | gini | share_in_largest_1pct | max | median | empty |
|---|---|---|---|---|---|
| v1 | 0.6007 | 0.0895 | 3712315 | 85674.0 | 2355 |
| v2 | 0.605 | 0.0899 | 3336343 | 83934.0 | 2328 |

Worst query recall@1000 (v2) per share: {'0.0005': 0.796, '0.001': 0.923, '0.002': 0.951, '0.004': 0.994, '0.01': 0.996}

Assignment k65536-sub25000000: ef 24, 2,367,684 cells/s wall (68 min); grids `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2/assign-k65536-sub25000000/grids/`.

## Is 10 m better than 40 m? (OSM, exact search over the subset area)

8 queries; OSM features in the subset area: {'airport': 296, 'solar_farm': 2559}.

| variant | precision@50 mean / median | precision@200 mean / median |
|---|---|---|
| 40m | 0.25 / 0.2 | 0.1779 / 0.11 |
| 10m_same_area | 0.2425 / 0.19 | 0.1344 / 0.105 |
| 10m_same_count | 0.5188 / 0.4982 | 0.4817 / 0.4352 |

| query | concept | p@50 40m | p@50 10m area | p@50 10m count | p@200 40m | p@200 10m area | found: 10m only / 40m only / both |
|---|---|---|---|---|---|---|---|
| solar_farm-mean | solar_farm | 0.42 | 0.44 | 0.7143 | 0.3579 | 0.24 | 22 / 0 / 29 |
| solar_farm-cell-0 | solar_farm | 0.18 | 0.18 | 1.0 | 0.1 | 0.1 | 12 / 0 / 18 |
| solar_farm-cell-1 | solar_farm | 0.14 | 0.16 | 1.0 | 0.09 | 0.09 | 8 / 7 / 13 |
| solar_farm-mean-loo | solar_farm | 0.42 | 0.36 | 0.6364 | 0.4507 | 0.2552 | 14 / 0 / 31 |
| airport-mean | airport | 0.22 | 0.2 | 0.22 | 0.12 | 0.11 | 1 / 3 / 20 |
| airport-cell-0 | airport | 0.12 | 0.12 | 0.12 | 0.05 | 0.04 | 0 / 2 / 9 |
| airport-cell-1 | airport | 0.1 | 0.12 | 0.1 | 0.05 | 0.045 | 1 / 0 / 7 |
| airport-mean-loo | airport | 0.4 | 0.36 | 0.36 | 0.205 | 0.195 | 3 / 2 / 34 |

OSM features hit by the top 200 objects at 10 m (same area) but not at 40 m, and the reverse:

- **solar_farm-mean**: 10 m only: Solar Star 1 (relation/6028090), Atwell Island West Solar (way/719907430), White River Solar (relation/15866807), Techren Solar II (way/806638290), Hecate Energy Beacon Solar 3 (way/824750184), RE Rosamond One (way/863345403), RE Kent South (way/924810949), Westside Solar Power PV1 (way/924810950), Techren Solar I (relation/14180427), RE Columbia 3 LLC (relation/17393821), Beacon Solar Plant Site 5 (way/1073105585), North Rosamond Solar (relation/11789708), Mustang Two Solar (relation/17388905), American Kings Solar (relation/14292453), Lost Hills/Blackwell (relation/14354381), (unnamed) (way/1095533826), Springbok 3 (relation/19943919), Bellefield Solar (relation/19103961), (unnamed) (way/1442146456), (unnamed) (way/1446998275), (unnamed) (way/1457956678), Harquahala Sun 2 (relation/20593558); 40 m only: none
- **solar_farm-cell-0**: 10 m only: Solar Star 2 (relation/11789709), RE Kent South (way/924810949), Westside Solar Power PV1 (way/924810950), RE Mustang Solar Project (relation/13405579), Mustang Two Solar (relation/17388905), (unnamed) (way/1096836914), Hanford 1 and 2 (way/1153914050), Porterville 6 and 7 (way/1159038853), (unnamed) (way/1159038854), Wonderful Kings (way/1174570825), (unnamed) (way/1427780786), (unnamed) (way/1527995951); 40 m only: none
- **solar_farm-cell-1**: 10 m only: Henrietta Solar Project (relation/10945435), Blackwell Solar Park (relation/17393815), Hanford 1 and 2 (way/1153914050), Java Solar (way/1169656278), (unnamed) (way/1173206340), (unnamed) (way/1225045238), (unnamed) (way/1242011316), (unnamed) (way/1427780771); 40 m only: Alpine Solar (way/597419583), (unnamed) (way/653002908), (unnamed) (way/691069355), CED Ducor 2 (way/1150059556), SCCCD - Clovis Community College (relation/15684300), Catalina Solar Project (Phase 1) (relation/6235169), Catalina Solar Project (Phase 2) (relation/15866775)
- **solar_farm-mean-loo**: 10 m only: Nevada Solar One (way/131782580), Solar Star 1 (relation/6028090), Copper Mountain Solar 3 (way/592900691), Boulder Solar I (relation/11125919), Hecate Energy Beacon Solar 3 (way/824750184), (unnamed) (way/896302925), Techren Solar V (way/1063443341), Techren Solar IV (way/1063443342), Techren Solar III (way/1063443343), Beacon Solar Plant Site 5 (way/1073105585), Golden Field Solar III (relation/14291100), Valentine Solar (relation/11789714), Bellefield Solar (relation/19103961), (unnamed) (way/1457956678); 40 m only: none
- **airport-mean**: 10 m only: Tinker Air Force Base (way/523031498); 40 m only: Findlay Airport (way/231758008), Whiteman Air Force Base (way/474894666), Lawrenceville-Vincennes International Airport (way/847370462)
- **airport-cell-0**: 10 m only: none; 40 m only: Porterville Municipal Airport (way/44581268), Yuba County Airport (way/1453728421)
- **airport-cell-1**: 10 m only: Birmingham-Shuttlesworth International Airport (way/224422644); 40 m only: none
- **airport-mean-loo**: 10 m only: Easton Municipal Airport (way/315402857), McConnell Air Force Base (relation/8247248), Vermilion Regional Airport (way/879946392); 40 m only: Owensboro-Daviess County Regional Airport (way/172027079), Lawrenceville-Vincennes International Airport (way/847370462)

## Extrapolation to the full US (k = 65,536 layout, v2)

~86B cells (the plan's figure; our l320-based over-estimate: 86,041,602,048). Bytes = 64 per scanned cell (int8 vectors; ids only for the returned top K). NVMe: the effective scan rate measured on the 9,689,540,824-cell subset at the same share, scaled linearly in bytes [calc]; object storage: bytes / bandwidth + 0.1 s first-byte latency for one wave of parallel range reads (one per probed cluster, contiguous) **[assumption]**. With k fixed, a cluster of the full US holds ~9x more cells than on the subset, so the same share means the same number of (larger) clusters.

| share | cells / query | bytes / query | NVMe (this VM) | object storage 2 GB/s | 4 GB/s |
|---|---|---|---|---|---|
| 0.05 % | 43 M | 2.8 GB | 1.5 s (measured 1.9 GB/s) | 1.5 s | 0.8 s |
| 0.1 % | 86 M | 5.5 GB | 1.5 s (measured 3.6 GB/s) | 2.9 s | 1.5 s |
| 0.4 % | 344 M | 22.0 GB | 4.7 s (measured 4.7 GB/s) | 11.1 s | 5.6 s |

## Assigning all CONUS cells (k = 65,536, v2 centroids)

86,041,602,048 cells (l320 estimate): read 13,054,222 cells/s (v1 subset read), HNSW 2,355,313 cells/s -> ~10.1 h on this VM (~$18 spot [calc]); a 192-vCPU machine ~3.4 h [assumption: linear in cores and parallel reads].

v1 step 0 (sanity check) is in `REPORT-v1-early-centroids.md`.
