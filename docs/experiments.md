# Earthgrep experiments explained

As of 19 Oct 2026 · Linus Habetha

## Summary

Between 14 and 18 October 2026 we ran five rounds of experiments on Google Cloud machines (about 51 machine-hours for the last three rounds alone, roughly $90 for those). This document explains each one so that someone new to the project can follow what was tested, how, and what came out.

The short version:

- **Searching the whole US is fast enough.** A cluster index lets us look at only 0.1 to 0.4 percent of all locations per search and still get the same answers as checking every location.
- **Finding the right things is the hard part.** Large areas with a typical look (crops, forest, golf courses, solar farms, schools, quarries) are found well. Small objects (tennis courts, wind turbines, power poles) mostly are not.
- **Pixel size barely matters.** 10 m, 20 m and 40 m pixels give almost the same quality. 80 m and 160 m are worse. We propose 20 m for everything (see D12 in `docs/decisions.md`).
- **How you build the search query matters most.** A small model trained on many examples (a probe) beats a single example by about 1.7 times. Marking results right or wrong and retraining adds about 40 percent more.
- **Text alone does not work.** Turning a word straight into a search query, without any examples, gave almost nothing.
- **Detecting change between 2018 and 2024 by simple comparison did not work.**

## The basics: what data we search

Everything runs on one dataset: Google's **AlphaEarth Satellite Embedding V1**. For every 10 m by 10 m square of land, every year, Google's model outputs a list of **64 numbers** that summarises what that square looks like and how it behaves over the year.

- **Embedding (or vector):** that list of 64 numbers. Two squares that look alike get similar lists, so search means: find squares whose numbers are close to the numbers of an example.
- **Similarity:** a dot product (multiply the two lists number by number and add up). Higher means more alike. All vectors have length 1, so this equals cosine similarity.
- **Storage format:** each number is stored as one byte (-127 to 127), so one location costs 64 bytes. -128 marks missing data.
- **Cell:** one stored location. At full resolution a cell is a 10 m square.
- **Tile:** one data file of 8,192 by 8,192 cells (about 82 km by 82 km). Our count for the contiguous US (CONUS) is 1,532 tiles that touch US land; the 1,924 used in test 7 also count tiles that only touch the CONUS bounding box (D15 in `docs/decisions.md`).
- **Coarser resolutions:** the files also contain averaged versions: 20 m (2 by 2 cells), 40 m (4 by 4), 80 m and 160 m.

| Resolution | Cells with data, whole US | Size at 64 bytes per cell |
| --- | --- | --- |
| 10 m | about 86 billion | about 5.5 TB |
| 20 m | 21.5 billion | about 1.4 TB |
| 40 m | 5.4 billion | about 0.35 TB |

The data is public: Google Cloud Storage `gs://alphaearth_foundations/satellite_embedding/v1/annual/`, with a mirror on AWS. We used 2024 (and 2018 for one test).

## How a search works and how we measured it

A search takes a **query vector** (64 numbers describing what we want) and returns the cells whose vectors are most similar.

### Exact search versus fast search

- **Exact search (brute force):** compare the query with every cell. Always correct, but slow.
- **Fast search with a cluster index:** in advance, group all cells into clusters of similar cells (k-means) and store each cluster together. Each cluster has a **centroid**, its average vector. At search time:
    1. Compare the query with all centroids (tens of thousands, microseconds).
    2. Pick the clusters whose centroids are most similar.
    3. Compare the query only with the cells inside those clusters.
    4. Return the best cells.
- **Share scanned:** the fraction of all cells step 3 looks at, for example 0.1 percent.

### Measuring whether the shortcut loses anything: recall

**Recall@K:** of the K best cells exact search finds, how many does the fast search also find? 1.0 means identical. We used K = 50 and 1,000.

### Measuring real quality: precision against ground truth

**Ground truth** = known locations of things:

- **OpenStreetMap (OSM):** free crowd-made map; objects carry tags such as `leisure=golf_course`, mapped as an outline (polygon) or a single point.
- **US registries:** EIA-860 (power plants), USGS Wind Turbine Database, USDA Cropland Data Layer, NLCD land cover.

Then:

- **Site:** neighbouring result cells merged into one place, so 50 cells on one airport count once. Merge distance 50 to 300 m depending on typical object size.
- **Precision@50:** share of the top 50 sites that touch a ground-truth object of the right kind. Our main quality number.
- **Lower bound:** OSM is incomplete; a real but unmapped quarry counts as wrong.
- **Seed:** one example location used to build a query.

## Experiment 1: how fast can we search the whole US? (40 m, 14 to 15 Oct)

**Result: a cluster index searches all 5.4 billion US cells at 40 m in 22 to 87 ms per query with the same results as checking everything, about 21 times faster than exact search. Compression was not needed.**

**Setup.** One spot machine with 64 cores and 512 GB memory, all 40 m US cells in memory, hand-checked example queries of rare things.

**How compressible is the data (PCA)?**

| Share of variation kept | Numbers needed (of 64) |
| --- | --- |
| 80 percent | 15 |
| 90 percent | 24 |
| 95 percent | 32 |
| 99 percent | 48 or 49 |

Same at 20 m. Dropping to 16 numbers loses about a fifth of the information, rare targets first.

| Method | Speed per query | Quality |
| --- | --- | --- |
| Exact search, full 64 bytes | 1,893 ms (365 GB memory) | Reference |
| PCA to 48 numbers, 8 bits, exact | 1,250 to 1,800 ms | Same as reference |
| 4-bit codes, then exact re-check | Faster | Loses some rare targets (about 0.96 recall at best) |
| **Cluster index, 16,384 clusters, scan 0.4 percent** | **87 ms** | **Identical to exact** |
| Cluster index, scan 0.1 percent | 22 ms | Recall 0.98 to 1.0 |

Storing each cell in two clusters, or skipping clusters by a distance bound, did not help.

Results: `experiments/bench-40m/RESULTS.md`.

## Experiment 2: the showdown, first real-world quality check (40 m, 15 Oct)

**Result: only about 1 in 4 of the top 50 results was really an airport or solar farm (precision@50 0.26), and every search method scored the same. The bottleneck is the query, not the search engine.**

Whole US at 40 m; single-example queries for airports and solar farms in different landscapes; ground truth 1,744 OSM airports with an official code and 10,479 OSM solar plants. Best query (solar, desert Southwest) 0.79; worst (airports Southeast, solar mountain West) 0.06.

Report: `experiments/bench-40m/results/showdown-20261015T173607Z/showdown-report.md`.

## Experiment 3: building the cluster index at 10 m (16 Oct)

**Result: a 10 m index with 65,536 clusters matches exact search (recall 0.996 at 0.1 percent scanned) in about 0.18 s per query on the test area, projecting to about 1.5 s for the whole US. A whole-US build: about 10 to 12 h on one machine, roughly $20.**

**Setup.** 100 million training cells from all 1,532 tiles; k-means with 65,536 and 131,072 clusters; test area of 178 tiles (9.69 billion cells, 620 GB); 38 example queries, fast versus exact.

**Bug found and fixed.** The clustering library summed its progress measure in 32-bit floats; with 100 million cells the sum froze at 16,777,216 (2^24) and training stopped after 3 rounds. Rewritten with 64-bit progress tracking: converged after 6 rounds; quality barely changed (0.963 to 0.964 average cell-to-centroid similarity).

| Share scanned | Recall@50 | Recall@1000 | Time per query |
| --- | --- | --- | --- |
| 0.05 percent | 0.984 (0.987) | 0.965 (0.972) | 170 ms (211 ms) |
| 0.1 percent | 0.996 (0.998) | 0.987 (0.989) | 177 ms (193 ms) |
| 0.4 percent | 1.000 (1.000) | 0.998 (0.999) | 535 ms (688 ms) |
| 1 percent | 1.000 (1.000) | 1.000 (1.000) | 1,167 ms (1,382 ms) |

65,536 clusters; 131,072 in brackets. More clusters and more training data (25 vs 100 million cells) barely helped. The largest 1 percent of clusters hold 9 percent of cells. Assignment ran at 2.3 million cells per second. Cloud-storage reads peaked at 1.47 GB/s per machine.

## Experiment 4: does finer resolution find more? (10 vs 20 vs 40 m, 16 to 17 Oct)

**Result: 10 m clearly beat 40 m for only 1 of 17 kinds of object (parking). Very small objects were found poorly at every resolution. Averaging several examples helped far more than resolution.**

17 OSM object kinds from swimming pools to golf courses, 5 random examples each, every query at 10, 20 and 40 m with exact search, plus hybrid (40 or 20 m first, re-score 10 m cells inside the top 1,000 sites).

| Kind of object | Typical size | 40 m | 20 m | 10 m |
| --- | --- | --- | --- | --- |
| Swimming pool | 50 m² | 0.22 | 0.28 | 0.24 |
| Tennis court | 260 m² | 0.02 | 0.02 | 0.08 |
| Wind turbine | a point | 0.38 | 0.30 | 0.22 |
| Parking lot | 0.1 ha | 0.70 | 0.72 | 0.80 |
| Solar plant, 1 to 10 ha | 3.3 ha | 0.30 | 0.24 | 0.18 |
| Solar plant, over 10 ha | 46 ha | 0.12 | 0.10 | 0.04 |
| Golf course | 53 ha | 0.40 | 0.40 | 0.36 |

Median precision@50 of single-example queries. 1 hectare = 10,000 m².

- Averaging the 5 examples: wind turbines 0.22 to 0.88, golf 0.38 to 0.76, storage tanks 0.02 to 0.16.
- Average of all known OSM objects: golf 0.82, but wind turbines 0.04 and airports 0.02, because both are mostly OSM points and the cell around a point is mostly field.
- Hybrid recovered about 40 percent of the gap where 10 m was better; the cluster index cost 0.002 precision.

Report: `experiments/cluster10m/study/FINAL_REPORT.md`.

## Experiment 5: the concept atlas, 370 kinds of things (17 to 18 Oct)

**Result: a probe trained on examples is the best way to build a query. About 1 in 7 of the 370 kinds of things reach 0.7 precision or more, mostly crops and land cover. Feedback helps even when some is wrong. Text alone, change detection and coarser pixels do not work.**

**Concept atlas** = the results table: for each of 370 concepts (an OSM tag, a crop, a land cover class), how well each way of building a query finds it.

**Test area: 178 tiles** (about 12 percent of CONUS, roughly 1 million km², about Texas plus California; 9.69 billion 10 m cells), split by location into 60/20/20 percent training, tuning and test so no method is graded on areas it learned from. Labels: OSM (US extract 14 Oct 2026), USDA CDL 2024, NLCD 2024, USWTDB, EIA-860 (Aug 2026). Training only from outlines, not points. The exact search was first sped up about 12 times.

**What a probe is.** Collect thousands of "yes" cells inside known examples and millions of random "no" cells; train a logistic regression that learns 64 weights scoring "yes" high and "no" low. An average says what a typical example looks like; a probe learns what separates it from everything else. The 64 weights are themselves a query vector, so the existing index searches them unchanged.

| Way of building the query | Mean precision@50 (10 m, test area) |
| --- | --- |
| Probe, retrained on its own mistakes | 0.171 |
| Probe | 0.163 |
| Average of 50 examples | 0.147 |
| Average of all known examples | 0.145 |
| Average of 20 examples | 0.140 |
| Average of 5 examples | 0.129 |
| Four sub-averages, best match | 0.129 |
| One example | 0.098 |
| Text only, no examples (best variant) | 0.073 |

- **By concept:** 53 of 370 reach 0.7 or more (corn, soybeans, winter wheat, shrubland, evergreen forest); 23 between 0.4 and 0.7 (power generators, solar, parking, wetlands); 294 below 0.4 (mostly small or point-only objects).
- **By size (median, best probe):** under 0.1 ha 0.02; 0.1 to 1 ha 0.04; 1 to 10 ha 0.08; over 10 ha 0.36.
- **Resolution (mean, best probe):** 10 m 0.171, 20 m 0.167, 40 m 0.163; 80 and 160 m clearly worse. Per-concept differences between 10 and 20 m look like noise (27 better, 17 worse).
- **Feedback (5 rounds of 20 marked sites):** 0.145 to 0.20 at 10 m with correct marks, 0.18 with 10 percent wrong marks; from a text-only start 0.062 to 0.12.
- **East/west transfer:** −0.007. **Neural re-ranking:** +0.01 to 0.016. **Cluster index at 0.4 percent:** −0.002 to −0.004.
- **Combining conditions:** "solar in shrubland" as search then land-cover filter 0.50, as summed vectors 0.04.
- **Change 2018 to 2024:** generic change score found none of 733 new EIA solar and wind plants; targeted crop/grass-to-solar score 0.06.
- **Gallery (1,522 NAIP aerial photos of top results):** solar as OSM outlines 11 of 12 right, as EIA points 1 of 12 (the probe learned "warehouse"); "tennis court" returns wealthy suburbs without visible courts; some "misses" are real but unmapped quarries.

Report: `experiments/cluster10m/atlas/ATLAS_REPORT.md`; gallery in the bucket.

## Conclusions

Proposed (D12): one 20 m int8 cluster index for all queries, about 1.5 TB for CONUS, sub-second search; one pipeline for every query:

1. Language model splits the request into what to look for and conditions.
2. Examples from a concept list with stored probes, from maps/registries as outlines, or from a user click.
3. Train a probe in seconds.
4. Search the 20 m cluster index.
5. Apply conditions as spatial filters.
6. Check candidates with an image-reading model on aerial photos (not yet tested).
7. Feedback: right/wrong marks retrain the probe.

## Next experiments

1. Image check by AI on the top 1,000 candidates (landfills, solar).
2. Clean the concept list (outlines only, drop confusing tags).
3. Build the full 20 m CONUS index (about $20 to $40).
4. Text without examples with millions of text–location pairs.
5. End-to-end demo: unregistered waste sites.

## Where everything is

| What | Location |
| --- | --- |
| Raw data | `gs://alphaearth_foundations/satellite_embedding/v1/annual/` |
| Our bucket | `gs://earthgrep-dev-layers/` (project `earthgrep-dev`, us-central1) |
| Experiments 1–2 | `experiments/bench-40m/`, `results/showdown-20261015T173607Z/` |
| Experiments 3–5 outputs | `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/` (`v2/`, `study/`, `atlas/`) |
| Experiments 3–5 code and reports | `experiments/cluster10m/` |

Approximate compute cost of all five rounds: about $117 of the $300 GCP credit (estimate from machine hours, not billing).
