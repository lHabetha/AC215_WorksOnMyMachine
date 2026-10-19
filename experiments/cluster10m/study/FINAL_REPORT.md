# 10 m vs 20 m vs 40 m, and a converged k-means index: final report

Prefix `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/study/`. Updated 2026-10-17 00:50 UTC. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap contributors, ODbL.

## 1. Executive summary

We searched 178 tiles of the contiguous US (9.7 billion 10 m cells) for 17 kinds of objects that OpenStreetMap maps (airports, solar plants of three sizes, sports pitches, wind turbines, tanks, silos, greenhouses, wastewater plants, substations, pools, parking lots, golf courses). For each kind we started from five example objects and asked: how many of the 50 best-matching places found by the search are really such an object, at 10 m, 20 m and 40 m resolution, and with cheaper search shortcuts? Key findings (each derived from the tables below by the stated rule):

- **10 m vs 40 m.** 10 m beats 40 m by >= 0.10 precision@50 in 1 of 17 classes (parking); within 0.10 in 14. (Rule: median over seeds, B minus A.)
- **Size threshold.** The largest class (median polygon area) where 10 m still wins clearly is 0.10 ha; above that the two resolutions are close or 40 m is as good.
- **Hybrid.** On those classes the 40->10 m hybrid closes a median 40% of the gap between 40 m and 10 m at ~the cost of a 40 m scan plus a small 10 m re-rank.
- **Query construction.** The OSM concept vector beats a single seed in 9/17 classes at 10 m and 7/17 at 40 m (precision@50, TEST tiles).
- **Cluster search (k131072).** Scanning 0.1 % of the cells changes precision@50 by -0.001 on average (worst query -0.040) against exact search.
- **Cluster search (k65536).** Scanning 0.1 % of the cells changes precision@50 by -0.002 on average (worst query -0.080) against exact search.
- **Cluster search (l40k16384).** Scanning 0.1 % of the cells changes precision@50 by -0.002 on average (worst query -0.080) against exact search.

## 2. Methods

Shared definitions of the 10 m vs 20 m vs 40 m study (one procedure at every resolution).

Sites: the ranked result cells of a query are merged by single linkage within a class radius (SITE_RADIUS_M from the
class's median OSM object area: < 1 ha -> 50 m, 1-10 ha -> 150 m, > 10 ha -> 300 m) in each UTM zone; a site keeps
its best score and is ranked by it. Linkage runs on a coarse grid of LINK_CELL = max(resolution, radius / 4) metres
(each cell joins its coarse cell; positions move by <= LINK_CELL * 0.71, against the radius): pairwise linkage of
hundreds of thousands of dense 10 m cells would be ~10^9 pairs. Hit: a site's cell footprint (squares of the
resolution, in EPSG:5070) intersects an OSM object of the query's class (points were buffered by 10 m). Sites that
touch an excluded object (the seed's own) are dropped from the ranking. precision@N = share of the top N sites with a
hit; object recall@200 = share of the class's objects in the evaluation area (minus excluded) hit by the top 200.

Classes and object sizes (OSM, inside the subset; area in m2, points are 10 m circles):

| class | objects | points | p5 | p25 | p50 | p75 | p95 |
|---|---|---|---|---|---|---|---|
| airport | 2433 | 1543 | 306.100 | 306.100 | 306.100 | 114832.000 | 2284201.400 |
| golf_course | 2733 | 79 | 2674.000 | 217047.000 | 514470.100 | 715233.200 | 1291754.400 |
| greenhouse | 6379 | 3 | 27.300 | 135.000 | 238.100 | 482.900 | 5421.100 |
| parking | 282867 | 6074 | 85.700 | 324.100 | 956.900 | 2553.400 | 10441.000 |
| pitch | 122923 | 2399 | 66.000 | 260.300 | 396.900 | 3517.300 | 8586.700 |
| pitch_baseball | 24782 | 952 | 426.400 | 2835.400 | 4046.300 | 7565.400 | 11458.600 |
| pitch_soccer | 11078 | 10 | 556.100 | 2252.200 | 5039.100 | 6553.100 | 8982.800 |
| pitch_tennis | 35883 | 15 | 249.200 | 259.600 | 263.800 | 273.300 | 679.800 |
| silo | 19731 | 3130 | 11.600 | 25.500 | 53.500 | 162.500 | 306.100 |
| solar_1to10ha | 1183 | 0 | 11441.600 | 18805.700 | 33475.800 | 52970.400 | 87209.800 |
| solar_gt10ha | 692 | 0 | 105835.100 | 152425.600 | 499456.900 | 1743916.700 | 5685518.300 |
| solar_lt1ha | 681 | 0 | 291.200 | 1594.800 | 3663.300 | 6162.400 | 9033.400 |
| storage_tank | 25757 | 6191 | 6.200 | 15.600 | 178.200 | 306.100 | 1213.500 |
| substation | 12630 | 153 | 182.600 | 718.200 | 1917.400 | 4818.900 | 20092.600 |
| swimming_pool | 133296 | 8379 | 13.300 | 31.300 | 48.400 | 74.000 | 306.100 |
| wastewater_plant | 2723 | 10 | 294.900 | 1978.100 | 11689.100 | 48429.600 | 216570.200 |
| wind_turbine | 13744 | 13743 | 306.100 | 306.100 | 306.100 | 306.100 | 306.100 |

Per-class site radius and seeds: `seeds/groups.json`. Train/test split: tiles permuted with seed 42, first half train.

### Decisions and deviations from the plan

- **Queue.** The v2 queue (k = 131,072 chain, then the k = 65,536 / 25M chain, then a shutdown) was left to run rather
  than cut: a running step must not be killed and the driver has no way to drop queued steps without killing it; the
  k = 131,072 chain is exactly E4's procedure (c10.train2: explicit iterations, float64 check metric, relative change
  < 1e-4 twice, max 50, empty clusters re-seeded, all 100M points - FAISS's max_points_per_centroid does not apply),
  and the 25M chain is E7. v2's final shutdown hands over: Cloud Scheduler restarts the VM, the @reboot hook starts
  this study, which re-reads the 10 m subset (~15 min) and reuses v2's index results (c10.studyidx falls back to running
  the chains itself if v2 did not finish them).
- **Robustness.** Cloud Scheduler job earthgrep-c4d-autostart (us-central1, every 5 min) calls instances.start as
  service account earthgrep-c4d-starter, which holds roles/compute.instanceAdmin.v1 on this one instance only (not
  the project). The VM pauses the job before every intentional shutdown (its default service account has Editor);
  tested: a run returned HTTP 200 and Compute logged a start by the service account; pause/resume from the VM worked.
- **Classes.** Every class has >= 30 objects in the subset, none dropped. Airports = every aeroway=aerodrome (only 19
  have an IATA code in the subset; 63 % are mapped as points, i.e. small airfields). Solar plants split at 1 and 10 ha.
  Pitches: all, and tennis / baseball / soccer by the sport tag. Wind turbines are points only (10 m circles).
- **Class size and site radius** come from the median POLYGON area (points would make airports look 300 m2 large).
- **Seeds** at the representative point (always inside the polygon) instead of the centroid; drawn among polygon
  objects (all objects for wind turbines); the three resolutions use the same seed points.
- **E2 on the held-out half** uses separate exact passes over the TEST tiles only (filtering the global top list to
  the test tiles left some queries with no test cells).
- **Equal ground area.** Exact lists keep 20,000 cells at 40 m, 80,000 at 20 m and 320,000 at 10 m (32 km2 each).
- **Hybrids** re-rank every 10 m cell inside the top 1,000 sites of the 40 m (20 m) exact list.
- **Latency.** An exact method's latency is one full scan of the subset at its level (all queries batched in that
  pass); single-query latency from RAM is not measurable at 10 m (620 GB > RAM). Cluster-search latency: v2's
  measured scans (E4/E5).
- **E3** evaluates cluster search on the exact lists restricted to the scanned clusters (every scanned cell is scored
  exactly, so this equals the scan's own ranking down to the list depth).
- **Caveat, E4 assignment time.** The study's smoke tests ran on the VM (lowest CPU priority, nice 19) from 18:14 to
  18:58 UTC on 16 Oct, overlapping the first ~45 min of v2's k = 131,072 assignment (started 18:16): its wall time and
  cells/s are probably somewhat pessimistic against k = 65,536's. Recall and cluster statistics are unaffected.
- **E5** reads existing l40 tiles (~268 MB objects) in ranged chunks; no new uploads.


## 3. Results

## E1: resolution vs object size

Median over the 5 single-seed queries of each class; sites and hits as defined in Methods. Methods: A = 40 m exact; A2 = 20 m exact; B = 10 m exact; C = hybrid 40->10 m; C2 = hybrid 20->10 m.

| class | median area ha | site radius m | A p@50 | A p@200 | A2 p@50 | A2 p@200 | B p@50 | B p@200 | C p@50 | C p@200 | C2 p@50 | C2 p@200 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| silo | 0.004 | 50.000 | 0.060 | 0.040 | 0.080 | 0.080 | 0.100 | 0.055 | 0.100 | 0.085 | 0.080 | 0.065 |
| swimming_pool | 0.005 | 50.000 | 0.220 | 0.140 | 0.280 | 0.215 | 0.240 | 0.180 | 0.220 | 0.175 | 0.240 | 0.200 |
| storage_tank | 0.006 | 50.000 | 0.060 | 0.035 | 0.040 | 0.035 | 0.060 | 0.040 | 0.060 | 0.035 | 0.060 | 0.030 |
| greenhouse | 0.024 | 50.000 | 0.040 | 0.040 | 0.040 | 0.045 | 0.020 | 0.045 | 0.040 | 0.040 | 0.020 | 0.045 |
| pitch_tennis | 0.026 | 50.000 | 0.020 | 0.020 | 0.020 | 0.020 | 0.080 | 0.030 | 0.020 | 0.030 | 0.020 | 0.035 |
| pitch | 0.041 | 50.000 | 0.100 | 0.145 | 0.160 | 0.130 | 0.100 | 0.185 | 0.060 | 0.165 | 0.080 | 0.160 |
| wind_turbine | 0.056 | 50.000 | 0.380 | 0.175 | 0.300 | 0.145 | 0.220 | 0.130 | 0.340 | 0.165 | 0.280 | 0.150 |
| parking | 0.100 | 50.000 | 0.700 | 0.635 | 0.720 | 0.660 | 0.800 | 0.665 | 0.740 | 0.660 | 0.760 | 0.670 |
| substation | 0.188 | 50.000 | 0.040 | 0.040 | 0.040 | 0.050 | 0.040 | 0.030 | 0.040 | 0.050 | 0.040 | 0.030 |
| solar_lt1ha | 0.355 | 50.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| pitch_baseball | 0.411 | 50.000 | 0.320 | 0.250 | 0.320 | 0.225 | 0.360 | 0.235 | 0.340 | 0.225 | 0.340 | 0.235 |
| pitch_soccer | 0.504 | 50.000 | 0.080 | 0.050 | 0.100 | 0.090 | 0.080 | 0.105 | 0.120 | 0.085 | 0.080 | 0.105 |
| wastewater_plant | 1.034 | 150.000 | 0.020 | 0.010 | 0.020 | 0.020 | 0.020 | 0.020 | 0.020 | 0.010 | 0.020 | 0.025 |
| solar_1to10ha | 3.274 | 150.000 | 0.300 | 0.120 | 0.240 | 0.120 | 0.180 | 0.105 | 0.180 | 0.095 | 0.200 | 0.105 |
| airport | 30.805 | 300.000 | 0.040 | 0.025 | 0.080 | 0.045 | 0.060 | 0.035 | 0.060 | 0.035 | 0.060 | 0.035 |
| solar_gt10ha | 45.655 | 300.000 | 0.120 | 0.035 | 0.100 | 0.040 | 0.040 | 0.040 | 0.060 | 0.035 | 0.080 | 0.045 |
| golf_course | 52.692 | 300.000 | 0.400 | 0.230 | 0.400 | 0.235 | 0.360 | 0.245 | 0.360 | 0.250 | 0.360 | 0.240 |

Object recall@200 (median over seeds):

| class | A | A2 | B | C | C2 |
|---|---|---|---|---|---|
| silo | 0.003 | 0.003 | 0.004 | 0.003 | 0.003 |
| swimming_pool | 0.001 | 0.001 | 0.001 | 0.001 | 0.001 |
| storage_tank | 0.001 | 0.001 | 0.002 | 0.002 | 0.001 |
| greenhouse | 0.005 | 0.007 | 0.007 | 0.005 | 0.006 |
| pitch_tennis | 0.000 | 0.000 | 0.000 | 0.001 | 0.000 |
| pitch | 0.001 | 0.001 | 0.001 | 0.001 | 0.001 |
| wind_turbine | 0.007 | 0.010 | 0.006 | 0.008 | 0.010 |
| parking | 0.001 | 0.001 | 0.001 | 0.001 | 0.001 |
| substation | 0.001 | 0.001 | 0.001 | 0.001 | 0.001 |
| solar_lt1ha | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| pitch_baseball | 0.005 | 0.006 | 0.006 | 0.006 | 0.006 |
| pitch_soccer | 0.001 | 0.002 | 0.002 | 0.002 | 0.002 |
| wastewater_plant | 0.001 | 0.002 | 0.002 | 0.001 | 0.002 |
| solar_1to10ha | 0.025 | 0.025 | 0.022 | 0.019 | 0.021 |
| airport | 0.002 | 0.004 | 0.003 | 0.003 | 0.003 |
| solar_gt10ha | 0.012 | 0.017 | 0.010 | 0.012 | 0.017 |
| golf_course | 0.022 | 0.024 | 0.025 | 0.024 | 0.024 |

Latency per query (median, s; exact = one full scan of the subset at that level, hybrids add the 10 m re-rank):

| method | name | s |
|---|---|---|
| A | 40 m exact | 173.400 |
| A2 | 20 m exact | 589.100 |
| B | 10 m exact | 3397.000 |
| C | hybrid 40->10 m | 174.920 |
| C2 | hybrid 20->10 m | 590.530 |

![precision vs object size](e1_precision_vs_size.png)

## E2: query construction (TEST tiles)

precision@50 sites; single = median over the 5 seeds; concept = mean of per-object mean vectors over the class's OSM objects in the TRAIN tiles.

| class | 10 m single | 10 m mean5 | 10 m concept | 20 m single | 20 m mean5 | 20 m concept | 40 m single | 40 m mean5 | 40 m concept |
|---|---|---|---|---|---|---|---|---|---|
| airport | 0.060 | 0.140 | 0.020 | 0.040 | 0.140 | 0.040 | 0.040 | 0.120 | 0.020 |
| golf_course | 0.380 | 0.760 | 0.820 | 0.420 | 0.700 | 0.780 | 0.380 | 0.700 | 0.700 |
| greenhouse | 0.040 | 0.000 | 0.060 | 0.040 | 0.000 | 0.040 | 0.040 | 0.000 | 0.040 |
| parking | 0.660 | 0.440 | 0.600 | 0.680 | 0.460 | 0.520 | 0.680 | 0.540 | 0.320 |
| pitch | 0.100 | 0.220 | 0.180 | 0.160 | 0.300 | 0.140 | 0.120 | 0.280 | 0.160 |
| pitch_baseball | 0.240 | 0.440 | 0.200 | 0.220 | 0.300 | 0.140 | 0.300 | 0.200 | 0.100 |
| pitch_soccer | 0.100 | 0.220 | 0.200 | 0.120 | 0.200 | 0.120 | 0.100 | 0.180 | 0.140 |
| pitch_tennis | 0.120 | 0.100 | 0.040 | 0.040 | 0.100 | 0.000 | 0.060 | 0.000 | 0.020 |
| silo | 0.100 | 0.100 | 0.120 | 0.060 | 0.100 | 0.120 | 0.060 | 0.140 | 0.080 |
| solar_1to10ha | 0.160 | 0.260 | 0.260 | 0.160 | 0.280 | 0.240 | 0.140 | 0.300 | 0.260 |
| solar_gt10ha | 0.040 | 0.160 | 0.120 | 0.060 | 0.140 | 0.120 | 0.080 | 0.140 | 0.120 |
| solar_lt1ha | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| storage_tank | 0.020 | 0.160 | 0.020 | 0.020 | 0.160 | 0.020 | 0.000 | 0.120 | 0.000 |
| substation | 0.040 | 0.060 | 0.080 | 0.040 | 0.020 | 0.040 | 0.060 | 0.060 | 0.040 |
| swimming_pool | 0.220 | 0.100 | 0.080 | 0.200 | 0.200 | 0.080 | 0.160 | 0.180 | 0.080 |
| wastewater_plant | 0.020 | 0.040 | 0.040 | 0.020 | 0.040 | 0.020 | 0.020 | 0.020 | 0.060 |
| wind_turbine | 0.220 | 0.880 | 0.040 | 0.300 | 0.900 | 0.020 | 0.380 | 0.900 | 0.000 |

Concept vector beats the median single seed in 9/17 classes at 10 m and 7/17 at 40 m.

## E3: fast cluster search vs exact

Difference (cluster search minus exact, same query, same level); 0 = no loss. Exact reference: E1 (single seeds, whole subset) and E2 (mean5, concept, TEST tiles).

### k65536 (10 m)

| share | scanned (median) | mean dp@50 | worst dp@50 | mean dp@200 | mean d recall@200 |
|---|---|---|---|---|---|
| 0.05 % | 0.001 | -0.006 | -0.120 | -0.004 | -0.001 |
| 0.1 % | 0.001 | -0.002 | -0.080 | -0.001 | -0.001 |
| 0.4 % | 0.004 | 0.000 | -0.020 | 0.000 | -0.000 |

### k131072 (10 m)

| share | scanned (median) | mean dp@50 | worst dp@50 | mean dp@200 | mean d recall@200 |
|---|---|---|---|---|---|
| 0.05 % | 0.001 | -0.002 | -0.060 | -0.002 | -0.001 |
| 0.1 % | 0.001 | -0.001 | -0.040 | -0.001 | -0.000 |
| 0.4 % | 0.004 | 0.000 | -0.020 | -0.000 | -0.000 |

### l40k16384 (40 m)

| share | scanned (median) | mean dp@50 | worst dp@50 | mean dp@200 | mean d recall@200 |
|---|---|---|---|---|---|
| 0.05 % | 0.001 | -0.009 | -0.240 | -0.006 | -0.002 |
| 0.1 % | 0.001 | -0.002 | -0.080 | -0.002 | -0.001 |
| 0.4 % | 0.004 | -0.001 | -0.040 | -0.000 | -0.000 |

## E4: k = 65,536 vs 131,072 (converged)

k = 131,072 results from `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/v2`.

Recall over the 38 seeds-v2 queries (exact int8 re-rank of every scanned cell, tie-aware):

| share | r@50 65k | r@50 131k | r@1000 65k | r@1000 131k | p50/p95 ms 65k | p50/p95 ms 131k |
|---|---|---|---|---|---|---|
| 0.05 % | 0.984 | 0.987 | 0.965 | 0.972 | 170/255 | 211/355 |
| 0.1 % | 0.996 | 0.998 | 0.987 | 0.989 | 177/262 | 193/322 |
| 0.2 % | 0.998 | 1.000 | 0.994 | 0.997 | 289/462 | 373/636 |
| 0.4 % | 1.000 | 1.000 | 0.998 | 0.999 | 535/833 | 688/1078 |
| 1 % | 1.000 | 1.000 | 1.000 | 1.000 | 1167/1926 | 1382/2524 |

Cluster sizes on the subset:

| k | Gini | share in largest 1 % | max | median | empty |
|---|---|---|---|---|---|
| 65k | 0.607 | 0.090 | 4469088 | 84048.000 | 2360 |
| 131k | 0.634 | 0.097 | 2908110 | 37699.000 | 6302 |

Training and assignment:

| k | iterations | stopped | check mean cos | train s | ef | assign min | cells/s |
|---|---|---|---|---|---|---|---|
| 65k | 6 | converged | 0.964 | 329.100 | 24 | 69.400 | 2325441 |
| 131k | 3 | converged | 0.967 | 227.700 | 32 | 98.600 | 1637553 |

### E7: k = 65,536 trained on 25M vs 100M sample points

Check-set mean cosine: 100M 0.963924, 25M 0.963729.

| share | recall@1000 100M | recall@1000 25M |
|---|---|---|
| 0.05 % | 0.965 | 0.966 |
| 0.1 % | 0.987 | 0.987 |
| 0.2 % | 0.994 | 0.996 |
| 0.4 % | 0.998 | 0.999 |
| 1 % | 1.000 | 1.000 |

## E5: serving numbers

Object-storage streaming from this VM (parallel range reads of existing l40 tiles):

| chunk MB | streams | GB/s | first byte ms |
|---|---|---|---|
| 64 | 16 | 0.480 | 409 |
| 64 | 64 | 0.740 | 1060 |
| 64 | 128 | 1.170 | 2162 |
| 128 | 16 | 0.570 | 330 |
| 128 | 64 | 0.910 | 1034 |
| 128 | 128 | 1.010 | 2153 |
| 256 | 16 | 1.470 | 320 |
| 256 | 64 | 1.220 | 1065 |
| 256 | 128 | 1.210 | 2159 |

Full US at 10 m (~86B cells, 64 B per scanned cell): NVMe = the effective scan rate measured on the subset at that share (cold page cache), object storage = bytes / best measured rate + first-byte latency [calc]:

| index | share | GB / query | NVMe GB/s (measured) | NVMe s | object storage s (1.47 GB/s) |
|---|---|---|---|---|---|
| 65k | 0.05 % | 2.800 | 1.900 | 1.460 | 2.190 |
| 65k | 0.1 % | 5.500 | 3.600 | 1.550 | 4.060 |
| 65k | 0.4 % | 22.000 | 4.700 | 4.730 | 15.300 |
| 131k | 0.05 % | 2.800 | 1.500 | 1.850 | 2.190 |
| 131k | 0.1 % | 5.500 | 3.200 | 1.700 | 4.060 |
| 131k | 0.4 % | 22.000 | 3.600 | 6.100 | 15.300 |

Full US at 40 m (~5.4B cells): GB per query

| share | GB |
|---|---|
| 0.05 % | 0.170 |
| 0.1 % | 0.340 |
| 0.4 % | 1.370 |

Full-US build at 10 m (k = 65,536): read 13.2 M cells/s (whole-tile reads, 24 workers) -> 1.8 h; HNSW assignment 2.36 M cells/s -> 10.1 h; overlapped ~10.1 h, sequential 12.0 h, i.e. $18-21 on this VM [calc]. A 192-vCPU machine **[assumption: assignment x3, reads x2 with its larger network]**: ~3.4 h at ~3x the hourly price.

## E6: what the false positives are

mean-of-5 query, top 50 sites, sites without an object of the class; share of those FP sites whose bounding box touches each OSM context tag:

| class | m | FP of 50 | nothing mapped | most common context (share of FPs) |
|---|---|---|---|---|
| airport | 10 | 44 | 0.068 | natural=water (57%); amenity=parking (46%); power=pole (46%); landuse=industrial (39%) |
| airport | 40 | 46 | 0.13 | natural=water (35%); power=pole (33%); natural=wood (28%); landuse=residential (26%) |
| golf_course | 10 | 7 | 0.571 | amenity=parking (43%); natural=water (29%); amenity=pub (14%); power=pole (14%) |
| golf_course | 40 | 10 | 0.5 | amenity=parking (30%); amenity=school (30%); leisure=pitch (30%); natural=water (20%) |
| greenhouse | 10 | 49 | 0.061 | landuse=residential (33%); landuse=industrial (26%); power=pole (26%); amenity=parking (24%) |
| greenhouse | 40 | 49 | 0.02 | power=pole (33%); landuse=industrial (29%); landuse=residential (29%); amenity=parking (24%) |
| parking | 10 | 21 | 0.0 | landuse=industrial (52%); landuse=commercial (24%); amenity=restaurant (24%); building=yes (24%) |
| parking | 40 | 23 | 0.087 | landuse=industrial (44%); building=yes (22%); amenity=fast_food (22%); landuse=commercial (17%) |
| pitch | 10 | 39 | 0.128 | amenity=parking (38%); landuse=residential (28%); landuse=industrial (20%); natural=wood (18%) |
| pitch | 40 | 36 | 0.194 | natural=wood (19%); leisure=park (14%); building=commercial (11%); landuse=residential (11%) |
| pitch_baseball | 10 | 33 | 0.061 | amenity=parking (58%); landuse=residential (52%); amenity=school (36%); building=yes (36%) |
| pitch_baseball | 40 | 39 | 0.026 | amenity=parking (51%); landuse=residential (33%); amenity=school (31%); leisure=pitch (18%) |
| pitch_soccer | 10 | 45 | 0.022 | landuse=residential (47%); amenity=parking (33%); power=pole (29%); landuse=industrial (20%) |
| pitch_soccer | 40 | 45 | 0.022 | landuse=residential (38%); power=pole (29%); amenity=parking (27%); leisure=park (24%) |
| pitch_tennis | 10 | 50 | 0.06 | landuse=residential (68%); amenity=parking (56%); landuse=retail (32%); power=pole (32%) |
| pitch_tennis | 40 | 50 | 0.12 | landuse=residential (64%); amenity=parking (42%); landuse=retail (34%); building=yes (22%) |
| silo | 10 | 45 | 0.156 | power=pole (67%); landuse=residential (20%); natural=tree (13%); landuse=farmland (11%) |
| silo | 40 | 43 | 0.279 | power=pole (65%); landuse=residential (12%); natural=wood (12%); amenity=post_office (9%) |
| solar_1to10ha | 10 | 30 | 0.367 | power=plant (47%); natural=wood (40%); landuse=farmland (20%); power=substation (13%) |
| solar_1to10ha | 40 | 29 | 0.207 | power=plant (59%); natural=wood (55%); power=pole (21%); landuse=farmland (21%) |
| solar_gt10ha | 10 | 41 | 0.341 | natural=water (27%); power=tower (22%); man_made=mast (12%); landuse=farmland (10%) |
| solar_gt10ha | 40 | 42 | 0.571 | natural=water (17%); power=tower (14%); landuse=farmland (12%); natural=grassland (7%) |
| solar_lt1ha | 10 | 50 | 0.12 | landuse=residential (50%); amenity=parking (48%); amenity=place_of_worship (44%); landuse=industrial (44%) |
| solar_lt1ha | 40 | 50 | 0.1 | building=yes (32%); building=commercial (32%); landuse=residential (30%); building=retail (26%) |
| storage_tank | 10 | 45 | 0.111 | landuse=industrial (64%); power=pole (24%); building=industrial (24%); amenity=parking (22%) |
| storage_tank | 40 | 44 | 0.136 | landuse=industrial (50%); landuse=residential (20%); power=pole (18%); building=yes (14%) |
| substation | 10 | 46 | 0.152 | amenity=parking (41%); landuse=industrial (33%); landuse=residential (17%); landuse=retail (13%) |
| substation | 40 | 47 | 0.149 | amenity=parking (40%); landuse=industrial (28%); building=retail (17%); landuse=residential (15%) |
| swimming_pool | 10 | 49 | 0.122 | landuse=residential (65%); amenity=parking (53%); landuse=grass (45%); leisure=park (43%) |
| swimming_pool | 40 | 47 | 0.064 | landuse=residential (66%); landuse=grass (36%); amenity=parking (34%); landuse=industrial (26%) |
| wastewater_plant | 10 | 49 | 0.02 | landuse=residential (80%); landuse=farmland (55%); landuse=orchard (51%); landuse=commercial (51%) |
| wastewater_plant | 40 | 49 | 0.02 | landuse=residential (88%); landuse=farmland (43%); landuse=commercial (37%); landuse=orchard (35%) |
| wind_turbine | 10 | 6 | 0.167 | power=generator (50%); power=pole (33%); power=transformer (17%); power=substation (17%) |
| wind_turbine | 40 | 5 | 0.8 | power=generator (20%) |

## Examples: objects 10 m finds that 40 m misses, and the reverse

Among the top 200 sites of the same single-seed query (E1 B vs A).

10 m only:

| query | object | OSM | ha | lat, lon | map |
|---|---|---|---|---|---|
| airport|single|3 | San Luis Obispo Regional Airport | way/43702309 | 107.265 | 35.23752, -120.64331 | [map](https://www.google.com/maps/@35.23752,-120.64331,500m/data=!3m1!1e3) |
| airport|single|4 | Alpine-Casparis Municipal Airport | relation/2706430 | 95.307 | 30.38280, -103.69073 | [map](https://www.google.com/maps/@30.38280,-103.69073,500m/data=!3m1!1e3) |
| airport|single|4 | Payson Airport | way/265627183 | 40.788 | 34.25658, -111.33883 | [map](https://www.google.com/maps/@34.25658,-111.33883,500m/data=!3m1!1e3) |
| golf_course|single|0 | Canyon Hills Golf Course | way/225480355 | 23.059 | 39.71535, -111.81137 | [map](https://www.google.com/maps/@39.71535,-111.81137,500m/data=!3m1!1e3) |
| golf_course|single|0 | (unnamed) | way/311051076 | 41.003 | 39.61037, -107.77534 | [map](https://www.google.com/maps/@39.61037,-107.77534,500m/data=!3m1!1e3) |
| golf_course|single|1 | Erskine Golf Course | way/38896230 | 46.134 | 41.63312, -86.23955 | [map](https://www.google.com/maps/@41.63312,-86.23955,500m/data=!3m1!1e3) |
| golf_course|single|1 | Warren Golf Course | way/89597492 | 92.237 | 41.71323, -86.22284 | [map](https://www.google.com/maps/@41.71323,-86.22284,500m/data=!3m1!1e3) |
| golf_course|single|2 | Hominy Hill Golf Course | way/40144959 | 70.146 | 40.27447, -74.19955 | [map](https://www.google.com/maps/@40.27447,-74.19955,500m/data=!3m1!1e3) |
| golf_course|single|2 | (unnamed) | way/40149863 | 74.780 | 40.22223, -74.37680 | [map](https://www.google.com/maps/@40.22223,-74.37680,500m/data=!3m1!1e3) |
| golf_course|single|3 | Edgewood Tahoe Golf Course | way/63521167 | 94.037 | 38.96800, -119.94298 | [map](https://www.google.com/maps/@38.96800,-119.94298,500m/data=!3m1!1e3) |

40 m only:

| query | object | OSM | ha | lat, lon | map |
|---|---|---|---|---|---|
| airport|single|1 | Richard B Russell Airport | way/31381761 | 206.170 | 34.35165, -85.15980 | [map](https://www.google.com/maps/@34.35165,-85.15980,500m/data=!3m1!1e3) |
| airport|single|2 | Whiteman Air Force Base | way/474894666 | 1850.276 | 38.73026, -93.55449 | [map](https://www.google.com/maps/@38.73026,-93.55449,500m/data=!3m1!1e3) |
| golf_course|single|1 | (unnamed) | way/40162040 | 23.133 | 40.18671, -74.15338 | [map](https://www.google.com/maps/@40.18671,-74.15338,500m/data=!3m1!1e3) |
| golf_course|single|2 | (unnamed) | way/40419138 | 49.745 | 40.61699, -74.70843 | [map](https://www.google.com/maps/@40.61699,-74.70843,500m/data=!3m1!1e3) |
| golf_course|single|4 | Angels Crossing Golf Course | way/294778884 | 94.617 | 42.10754, -85.54349 | [map](https://www.google.com/maps/@42.10754,-85.54349,500m/data=!3m1!1e3) |
| greenhouse|single|0 | GE22 | way/864194582 | 0.030 | 29.63366, -82.36676 | [map](https://www.google.com/maps/@29.63366,-82.36676,500m/data=!3m1!1e3) |
| greenhouse|single|1 | Terra Nova Nurseries, Inc. | way/111894666 | 1.270 | 45.21428, -122.66028 | [map](https://www.google.com/maps/@45.21428,-122.66028,500m/data=!3m1!1e3) |
| greenhouse|single|3 | (unnamed) | way/329967945 | 0.087 | 35.00748, -120.45894 | [map](https://www.google.com/maps/@35.00748,-120.45894,500m/data=!3m1!1e3) |
| greenhouse|single|4 | (unnamed) | way/180750395 | 0.353 | 35.06001, -120.59284 | [map](https://www.google.com/maps/@35.06001,-120.59284,500m/data=!3m1!1e3) |
| parking|single|0 | North Parking Deck | way/41279612 | 0.612 | 42.51652, -83.19098 | [map](https://www.google.com/maps/@42.51652,-83.19098,500m/data=!3m1!1e3) |

## 5. Limitations

- OSM is incomplete: an unmapped real object counts as a false positive, so precision is a lower bound, and recall@200 is tiny for classes with tens of thousands of objects (it compares methods, not an absolute).
- 178 of 1,532 CONUS tiles (seed tiles of the earlier query set plus tiles spread west to east).
- 5 seeds per class (fixed random draw); results per class are medians over 5 queries.
- Exact latency is one full scan of the subset with all queries batched; single-query latency from RAM was not measured at 10 m (the 10 m subset, 620 GB, does not fit in RAM).
- Cluster search is evaluated on the exact top lists (depth st.TOP_N): exact below that depth.
- See the status table for anything that failed or was skipped.

## 6. Runtime and cost

Study steps so far: 2.4 h of step time on earthgrep-bench-c4d (~$4 at $1.74/h spot [calc]); v1 + v2 before it: 16 Oct 08:12-15:31 and from 15:44 UTC. Status of every step: `PROGRESS.md`.
