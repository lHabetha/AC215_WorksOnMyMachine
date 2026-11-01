# Multiyear search on New England: plan

**Status:** proposed 27 Oct 2026 (Anthony), team to confirm; decision record D22 in [`decisions.md`](decisions.md).
**Target:** MS3 (12 Nov 2026). Legend as in [`CONTEXT.md`](CONTEXT.md): **[fact] / [calc] / [decision] / [open] / [verify]**.

## 1. Decision in short

The first region for searching more than one year, and for change queries ("solar farms built in Maine since 2020"), is
**New England** (US-ME, US-NH, US-VT, US-MA, US-RI, US-CT), not Germany. Germany stays a later, index-only extension.

Change queries are core MS1 scope (CONTEXT §8 "In": change queries; §5.7 defines them). Europe is stretch scope and
"only if US is serving by early November" (CONTEXT §8). This plan delivers the core item on the region where every
other part of the pipeline already works.

## 2. Why New England, not Germany

| Need | New England | Germany |
|---|---|---|
| Seeds from OSM | all US OSM is in PostGIS on the data box (ground truth §15, decision 19) **[fact]** | not loaded; Geofabrik import, tag mapping checks |
| Image check of seeds and results | NAIP aerial photos, 0.6 m, read directly from public COGs (`src/tools`) **[fact]** | **no NAIP**; Sentinel-2 (10 m) is too coarse for a 3 ha solar farm, state orthophoto services (DOP) differ per Land |
| Before/after imagery | NAIP campaigns 2016, 2018, 2021 and 2023 cover every New England state (Maine from 2018) **[fact]**, §5.1; our footprint index keeps only the newest, so it needs a rebuild (step 5) | none of the above |
| Dated ground truth | USPVDB v4: 879 New England solar facilities with polygon and first year of operation (table in §6) **[fact]** | would need Marktstammdatenregister matching to outlines |
| Index layers | the world build (#37) made 40 m and 320 m layers for 2017–2025 including the US states; New England is 107.3 M cells, 7.7 GB per year at 40 m (§5.1) **[fact]** | in the same build: 16 Länder, 223.4 M cells, 16.1 GB per year at 40 m **[fact]** |

The deciding row is imagery: without NAIP the agent can neither check its seeds nor verify its results, so a German
demo would test a different system. What does not depend on the region (year plumbing, the change method, the
frontend) has to be built either way, and is built here once.

**Size [fact, build manifests]:** New England is 107.3 M cells at 40 m (ME 53.5 M, VT 15.6 M, NH 15.0 M, MA 13.3 M,
CT 8.1 M, RI 1.8 M), 72 bytes per cell, 7.73 GB per year, **69.6 GB for all nine years** [calc].

## 3. Scope

**In:**
- Search any single year 2017–2025 at 40 m in New England (the agent picks the year from the query; default stays the
  current year).
- Change queries "became X between year A and year B" for objects of roughly ≥ 1 ha, evaluated on solar farms.
- Losses too: "areas in New England that have become deforested since 2020" (X in year A, not in year B), evaluated on
  Hansen Global Forest Change loss years (§6.6). Added 28 Oct.
- A keyframe copy of the layers (2025 in full, older years only where a cell changed, §4.1) next to the full layers,
  so storage, speed and quality of the two can be compared on the same queries.
- Year-matched NAIP chips: the image check uses the NAIP campaign nearest the layer year, and change results show a
  before/after pair.
- An offline evaluation (no LLM) against USPVDB with fixed seeds on the research VM, joining years cell by cell, plus
  a handful of live agent queries.

**Out (for this plan):**
- Germany or any non-US region; OSM loading outside the US.
- Change types without a concept ("what changed here?"): the generic change score failed (§4).
- Trajectory clustering over all nine years (CONTEXT §8 stretch).
- Probes. MS2 decision 8 (no ML training) still holds; the method in §4 uses the agent's seed-mean vector.

## 4. Change method

### Why the earlier attempt failed

Atlas P7 (`experiments/cluster10m/atlas/ATLAS_REPORT.md`, `scripts/c10/atlasp7.py`) found **0 of 733** new EIA plants
with a generic change score and reached p@50 0.06 with a targeted crop/grass → solar score **[fact]**. The reasons:

1. **Generic change is dominated by weather and farming.** Feasibility test 3: unchanged places drift to a
   year-over-year cosine of 0.8–0.95 (droughts, crop rotation); a raw-distance ranking surfaces those first.
2. **Uncalibrated scores were combined:** `min(max(v18·w_crop, v18·w_grass), v24·w_solar)` mixes dot products of
   different probes on different scales.
3. **Point truth:** EIA plants are points buffered to sites; point labels sit on offices and substations (ground truth
   decision 24), so even right answers could score as misses.
4. **Coverage:** 178 subset tiles, 10 m, one pair of years.

Generic change is also large in absolute terms: on US-RI, 2017 vs 2025, the per-cell cosine has p1 / p5 / p50 / p95 =
0.755 / 0.898 / 0.968 / 0.988 (`infra/aws/research/AGENTS.md`) **[fact]**. The lowest 1 % alone is ≈ 18,000 cells
in the smallest state, far more than its 71 solar farms cover.

### Years join by cell id

Every year's build has the **same cells with the same ids** in a region: checked on US-RI 2017 vs 2025 (1,785,994 ids,
100 % shared), and New England's per-state cell counts are identical in all nine manifests (§5.1) **[fact]**. Only
the order differs: each year has its own k-means, and a shard is sorted by cluster. So a region read whole and sorted
by cell id (`load_region` in `infra/aws/research/AGENTS.md`, or `earthgrep_index.clusters.shard.Shard`) lines up
with any other year by `np.intersect1d` on the ids. No COG reads and no top-N limit are needed: every cell gets a
score in every year.

**RAM [calc]:** New England is 107.3 M cells, so one year is 6.9 GB as int8 plus 0.86 GB of ids; a pair of years
fits easily in the research VM's 64 GB. A year's scores `q · v` are 0.43 GB as float32, so keeping **the scores of all
nine years** (3.9 GB) costs less than one year of vectors: read a year, score it in chunks, drop its vectors.

### What we do instead (CONTEXT §5.7, signal 1 only)

Gate on the concept first, then compare years on the same query vector, cell by cell:

1. **Query vector.** `q` = unit mean of the seeds' cell vectors in year B. Seeds are sites that existed before
   year A, so they look like the concept in both years.
2. **Score every year.** `s_Y(cell) = q · v_Y(cell)` for every New England cell and every year Y = 2017 … 2025,
   joined by cell id. This is a score trajectory per cell, at no extra cost after the join.
3. **Calibrate on the seeds.** The seeds' own cells give the "is the concept" distribution in each year (the same
   `q`, so the scale is the same). A cell **is X in year Y** if `s_Y` is above a low percentile of the seeds' `s_Y`. It
   **became X between A and B** if it is X in B, not X in A, and `s_B − s_A` exceeds a margin. The percentile and
   margin are swept in the evaluation.
4. **Sites.** Cells that became X are grown into sites with `earthgrep.objects.components` on each UTM zone's
   (row, col) grid, from `earthgrep.grid.unpack`. Ranking: by peak `s_B − s_A`.
5. **Build year (bonus).** The first year a site's cells cross the "is X" line estimates when it was built. It is
   checked against USPVDB's operating year (T3 in §6).
6. **Disappeared (optional):** the same with A and B swapped.

### Where it runs

- **Research and evaluation: Anthony's research VM** `eg-research-anthony` (r7i.2xlarge, 8 vCPU, 64 GB RAM, 300 GB
  disk; `infra/aws/research/README.md`). `eg-fetch` copies the six New England regions for all nine years onto its
  disk: 69.6 GB, ≈ 4–5 minutes at the measured ~270 MB/s **[calc]**. Results go to
  `s3://earthgrep-data-094028239533-usw2/research/anthony/multiyear-ne/`.
- **Live service: `POST /v1/change` in `src/search`**, the same method with the agent's `q`. The search box keeps
  only the current 40 m year locally and reads older years from S3 on demand (sparse mirror, by cluster). For a
  per-cell join it needs the New England regions of every year on disk (70 GB, fine on its NVMe) and an id → row
  lookup per region and year (sorted ids + row numbers, 12 bytes per cell, ≈ 1.3 GB per year for New England)
  **[calc]**. Choice **[open]**, decided after the evaluation: this exact join, or the cheaper top-N variant (search
  year B, then read year A only for the top sites' cells, from the COGs through `/v1/vectors`), if the evaluation
  shows it loses little against the full join.

### 4.1 Keyframe storage (added 28 Oct)

Vectors change little between years: the median cosine between consecutive years is ≈ 0.984 and 95–97 % of cells stay
at ≥ 0.95 **[fact, run `20261027T201205Z-9a51cab8`]**. A **keyframe** layer set keeps 2025 in full and, for each
older year Y, only the cells with `cos(v_Y, v_2025) < τ`. Elsewhere the 2025 vector stands in. Measured against exact
per-year search (run `20261028T012924Z-5a4ac515`, `experiments/multiyear-ne/results/`):

| τ | stored, 9 years | solar recall@1,000, mean (worst year) | land-cover quality loss, median |
|---|---|---|---|
| 0.90 | 15 % | 29 % (17 %) | 101 % |
| 0.95 | 24 % | 67 % (40 %) | 77 % |
| 0.96 | 31 % | 80 % (58 %) | 67 % |
| 0.97 | 43 % | 92 % (79 %) | 58 % |
| 0.98 | 67 % | 99 % (96 %) | 38 % |

0.96 and 0.97: run `20261029T025008Z-e5a81eb8`. The worst years are always 2019, 2022 and 2024. The change check at USPVDB sites is not hurt at any τ (AUC 0.96–0.97 vs
0.94 exact). Unchanged cells stop adding year-to-year noise, so fewer pre-existing farms are flagged as new. A
keyframe also makes change queries cheaper: comparing year A with 2025 only needs the cells stored for year A.

**Two datasets, same queries [decision, 28 Oct].** Once τ is chosen, the research VM holds (a) the full nine
`l40-<year>` New England layers and (b) the keyframe set, with older years as delta shards in the same cluster format
(only the stored cells, plus their ids). A copy of `src/search` runs on the VM against each. Compare bytes on disk,
latency of a single-year search and of a change search, and quality: recall and quality loss for single years, and the
change metrics of §6 for solar (T2) and forest loss (T4).

**Result at τ = 0.97** (run `20261029T054231Z-2445e838`, `experiments/multiyear-ne/results/kfserve-…md`): the delta
shards are written as ordinary index builds and searched by `earthgrep_search` `plan` + `Scanner` unchanged (delta
scan + 2025 scan, minus 2025 hits stored for the year, merged). Storage 29.9 GB vs 69.6 GB for nine years (43 %). Warm
scan of one year ~220 ms vs ~105 ms, since both scans hit the 655,360-cell floor. Against the full layer searched the
same way: solar keeps cell recall@1k 0.73–0.99 and site recall@50 0.82–1.00; land-cover queries keep only 0.23–0.42 and
0.28–0.42 (medians). Change tasks T4–T6 are unaffected (§6.8). So the keyframe is good enough for change queries and
targeted concepts, not as a stand-in for a full older year in broad single-year search [open: team to decide whether
older years are served from full layers, deltas, or both].

**Whole history per cell instead of per year [decision, 1 Nov 2026 (Linus's proposal, adopted by Anthony)].** A cell
that changed keeps all nine vectors; a stable cell keeps only 2025, which stands in for every year. Measured on New
England (run `20261101T010938Z-4cbe0367`, `experiments/multiyear-ne/results/history-…md`): at the same worst-case
error it stores 1.3–1.7× as much as the per-year keyframe (73 % vs 43 % of the nine years at cos 0.97), but at equal
storage the two are a tie on every quality number (solar and land-cover recall, quality loss, the T2 and T4 change
checks). So per gigabyte nothing is lost, and serving gets simpler: one layer with a per-cell flag and exact,
contiguous histories, which is what `/v1/change` and trajectory queries need, instead of eight year builds with
stand-ins. The threshold (largest change or spread, and at what level) is set per storage budget; New England fits
in full (70 GB), so it is served uncompressed until the storage matters. **Netherlands (run
`20261101T041548Z-a36fadfb`):** more cells change (42 % with history at t = 0.05), and at 69 % storage the per-year
keyframe is about 10 points better on recall, even at 49 % and 35 %; crop rotation (cells that differ in some years
only) is the likely cause, so in farm-heavy regions whole history costs some quality per gigabyte. Still to test: a
farm-heavy US state (does not fit on the research VM's disk). Photo strips of kept cells: PR #217.


| # | Step | Touches | Done when |
|---|---|---|---|
| 1 | **Data on the research VM.** ~~Confirm finished builds and New England shards~~ and ~~NAIP campaign years~~ (done 27 Oct, §5.1). Add `US-ME US-NH US-VT US-RI US-CT` to `~/earthgrep-regions.txt` next to `US-MA` and run `eg-fetch`; copy USPVDB and the OSM solar outlines to the VM (regenerate with `earthgrep_labels` or copy `data/labels/` to `research/anthony/labels/`) | research VM | `/data/index/FETCHED` lists the six regions × 9 years; `ids` of every year equal per region (assert) |
| 2 | **Method and evaluation (no LLM).** §4 with fixed seeds: per-cell join, scores for all nine years, sites, tasks T1–T3, metrics and baselines of §6; report with chips and map links | `experiments/multiyear-ne/` (uv project on Python 3.14 importing `earthgrep`, like `bench-40m`), run on the research VM | report in `docs/reports/` with a `run_id`; go/no-go of §6 decided |
| 2a | **Keyframe dataset and comparison** (§4.1). ~~Pick τ from the 0.90–0.98 sweep; write delta shards for 2017–2024; run `src/search` on the VM against full and keyframe layers~~ (done 29 Oct at τ = 0.97, §4.1) | `experiments/multiyear-ne/`, research VM | table of storage, latency and quality for both, with `run_id`s |
| 2b | **Forest loss** (§6.6). Hansen truth per 40 m cell, OSM forest seeds, task T4 with the §4 method reversed (X in A, not in B) | `experiments/multiyear-ne/forest.py`, research VM | T4 metrics for full and keyframe layers |
| 3 | **Change search in the service.** `POST /v1/change` with the method and variant chosen in step 2 (§4 "Where it runs"); New England years on the search box's disk | `src/search`, `infra/aws` (Linus deploys) | tests on the RI sample equal the step 2 code on the same cells; latency for all New England logged |
| 4 | **Years and change queries in the agent.** The MS2 version of this step (`set_plan`, `HttpSearch`) is superseded by the v2 agent (D23–D33, which fixes the year at 2025 in D25). Proposal for v2, to agree with Linus: [`agent/multiyear.md`](agent/multiyear.md) (years on the scope, examples that existed in the year, a `change` round on `/v1/change`, lines from the examples, contract changes and order) | `src/agents/earthgrep_agents/v2`, `src/common/earthgrep/agent_schemas.py`, `search_v2.py`, API and fixtures | a single older year and a one-concept change query run end to end on dev in New England |
| 5 | **Year-matched imagery.** A NAIP footprint index that keeps every campaign since 2016, not only the newest per footprint (`naip.build_index`; the index file grows from 5.8 MB to a few times that); NAIP chip for the campaign nearest the layer year (today: newest campaign, `naip.py`); before/after pair for change results; the check prompt for a change asks whether the object is in the later image and absent from the earlier one; the `check` event records both capture dates | `src/tools`, `src/agents` | 20 hand-checked change results show the right years |
| 6 | **Frontend.** Year selector or year badge on results, before/after view of a change site (Alvin's call, MS2 decision 23) | `src/frontend` | visible on `dev.earthgrep.com` |
| 7 | **Live queries and write-up.** 5–10 agent queries (§6.4), logged in `query_runs`; results section in this doc and `docs/experiments.md` | docs | numbers cite a `run_id` |

### 5.1 Data check, 27 Oct 2026 (profile `earthgrep`, read-only)

**Index layers [fact]:** every year 2017–2025 has a finished build (`manifest.json`) at both 40 m and 320 m in
`s3://earthgrep-data-094028239533-usw2/index/`, and each has all six New England shards:

| Layer | Build ids |
|---|---|
| `l40-<year>` | `aef-v1-<year>-l40-k65536-ae-<stamp>`; stamp `20261026T062655Z` (2017–2019), `20261026T093317Z` (2020–2022), `20261026T062643Z` (2023–2025) |
| `l320-<year>` | `aef-v1-<year>-l320-k4096-ae-<stamp>`; stamp `20261026T062655Z` (2017–2019), `20261026T062643Z` (2020, 2023–2025), `20261026T093317Z` (2021–2022) |

Each 40 m year: 590 served regions, 27.3 B cells, 1.97 TB. New England has the same cell count in every year, 2025
included (107.3 M), so no year is missing tiles there. Germany (`DE-BB` … `DE-TH`, 16 regions) is in every build.

**NAIP footprint index [fact]:** `imagery/naip-index/naip-2018-2023-20261020.parquet` (5.8 MB, 220,160 footprints)
keeps the newest item per quarter quad (`naip.build_index`). For New England that is:

| State | 2021 footprints | 2023 footprints (0.3 m) |
|---|---|---|
| CT | 1 | 412 |
| MA | 0 | 744 |
| ME | 565 (0.6 m) | 2,189 |
| NH | 0 | 771 |
| RI | 1 | 116 |
| VT | 0 | 812 |

So today every New England chip is a 2023 photo (2021 for part of Maine), whatever the layer year.

**NAIP campaigns [fact]:** the Planetary Computer `naip` stac-geoparquet partitions 2016–2023 (the ones
`build-naip-index` reads; 192 MB, downloaded 27 Oct), New England footprints per campaign. The catalogue has
partitions 2010–2023 and **none for 2024 or 2025**.

| State | 2016 (0.6 m) | 2018 (0.6 m) | 2021 (0.6 m) | 2023 (0.3 m) |
|---|---|---|---|---|
| CT | 413, Jul–Aug | 413, Aug–Nov | 365, Sep–Nov | 412, Jul–Sep |
| MA | 744, Jul–Aug | 744, Aug–Nov | 744, Aug–Nov | 744, Jun–Sep |
| ME | — | 2,754, Jul–Oct | 2,754, Jul–Oct | 2,189, Jul–Nov |
| NH | 771, Jul–Sep | 710 + 61 flown 2–14 Jan 2019 | 771, Sep–Nov | 771, Jun–Oct |
| RI | 116, Jul | 116, Aug–Sep | 117, Aug–Sep | 116, Jul–Sep |
| VT | 812, Jul–Sep | 545 + 267 flown 2–14 Jan 2019 | 812, Sep–Nov | 812, Jun–Sep |

What follows for the plan:
- **Before photos exist for every window that starts in 2017 or later:** 2016 for A = 2017 (2018 in Maine), 2018 for
  A = 2018–2020, 2021 for A = 2021–2022. T2b (2018 → 2023) has a photo at both ends in all six states.
- **No photo after 2023.** Sites that came online in 2024–2025 (87 in New England, 51 of them in Maine) cannot be
  confirmed on NAIP. For B = 2024 or 2025 the image check judges against the 2023 photo, and those sites need either
  embedding scores alone or another imagery source.
- **Winter photos:** part of the 2018 campaign in NH (61 footprints) and VT (267) was flown in January 2019, with snow
  likely; the image check should prefer 2016 or 2021 there.
- **Maine 2023 is partial** (2,189 of 2,754 footprints); the rest of Maine's newest photo is 2021.

**Order:** 1 → 2 is the critical path and gives the go/no-go; it needs only the research VM, not the live system. 4, 5
and 6 do not depend on the evaluation and can run in parallel with it. Proposed dates: steps 1–2 by **Tue 3 Nov**;
steps 3–6 by **Tue 10 Nov**; step 7 and freeze **Wed 11 Nov**. Owners **[open]**; step 1–2 on Anthony's VM.

## 6. Evaluation with dated solar farms

### 6.1 Truth

**USPVDB v4.0** (`data/labels/uspvdb/v4_0_20260414.parquet`; D11): array polygons and first year of operation
(`year`). New England, by operating year **[fact, counted 27 Oct 2026]**:

| Year | CT | MA | ME | NH | RI | VT | All |
|---|---|---|---|---|---|---|---|
| 2010–2016 | 11 | 198 | 0 | 0 | 7 | 30 | 246 |
| 2017 | 8 | 93 | 3 | 0 | 4 | 3 | 111 |
| 2018 | 13 | 47 | 0 | 0 | 8 | 4 | 72 |
| 2019 | 7 | 35 | 0 | 1 | 8 | 4 | 55 |
| 2020 | 6 | 45 | 1 | 0 | 16 | 1 | 69 |
| 2021 | 13 | 66 | 13 | 0 | 7 | 6 | 105 |
| 2022 | 7 | 26 | 36 | 0 | 6 | 2 | 77 |
| 2023 | 2 | 10 | 36 | 0 | 6 | 3 | 57 |
| 2024 | 8 | 8 | 51 | 0 | 7 | 0 | 74 |
| 2025 | 6 | 5 | 0 | 0 | 2 | 0 | 13 |
| **All** | **81** | **533** | **140** | **1** | **71** | **53** | **879** |

Median footprint 2.9 ha (CT) to 6.5 ha (ME), i.e. ≈ 18–40 cells at 40 m **[calc]**. Maine's 136 sites of 2021–2024 make
it the cleanest "new" set. OSM adds 1,499 New England solar outlines (`data/labels/osm/solar/`), 590 of them with a
year (taken from an overlapping registry site or `start_date`, D11) **[fact]**.

**Year rule** (D11, extended to pairs). A facility with operating year `y` is:
- in layer Y if `y < Y`; don't-care if `y = Y` (possibly half-built);
- **new between A and B** if `A < y < B`; **stable** if `y < A`; don't-care if `y = A` or `y = B`, and if `y > B`.

### 6.2 Tasks

| Task | Question | Years | Truth size |
|---|---|---|---|
| T1 | "solar farms in New England in year Y" (per-year search works) | Y = 2017 … 2025 | 246 (Y = 2017) to 866 (Y = 2025) in-layer sites |
| T2a | "built between 2017 and 2025" (widest window) | A = 2017, B = 2025 | 509 new, 246 stable |
| T2b | "built between 2018 and 2023" (NAIP photos at both ends in all six states, §5.1) | A = 2018, B = 2023 | 306 new, 357 stable |
| T2c | "built in Maine since 2020" (demo query) | A = 2020, B = 2025, US-ME | 136 new, 3 stable |
| T3 | "when was it built?" (§4 step 5) | 2017 … 2025 | the 509 sites with operating year 2018–2024: share whose estimated year is within ±1 of USPVDB's |

**Seeds** (fixed, no LLM): 30 USPVDB polygons from NY, NJ and PA that operated before 2017, so New England is held out
(D11). Three seed draws; report the mean and the spread. Their cells come from the same per-cell join, so the VM also
fetches `US-NY US-NJ US-PA` (11.9 GB per year, 107 GB for nine years **[fact, manifests]**). With New England and the
default `NL` that is ≈ 194 GB of the 300 GB disk; drop `NL` from `~/earthgrep-regions.txt` if space is short.

### 6.3 Metrics and baselines

- Unit: sites grown from cells (§4 step 4; for T1 the cells above the year's "is X" line). Truth footprints are turned
  into cell ids the same way (40 m cells whose centre lies in the footprint, `earthgrep.grid.pack`), so scoring is a
  set join on ids. A site is correct if its peak cell lies in a true footprint buffered by one cell (strict
  criterion, D18). Sites touching only don't-care footprints are dropped.
- **T1:** precision@k for k = 10, 50, 100 and k = min(100, n); recall at n and 3n; by size bin (< 1, 1–5, 5–20,
  > 20 ha). Purpose: show that every year's layer searches as well as 2024 does.
- **T2:** precision of "new" at 10/50/100; recall of new sites at n and 3n; **stable share** = fraction of the top 50
  that are stable sites (the main failure mode); all by size bin.
- **Baselines for T2:**
  - (a) generic change, `1 − cos(v_A, v_B)` over all cells (atlas P7; expected ≈ 0);
  - (b) static year-B search with no year-A pass (its "new" precision is the base rate among found solar sites);
  - (c) §4 with the percentile and margin swept;
  - (d) the top-N variant of §4 (year A read only for the top 1,000 year-B sites), to decide how the service does it.
- **Registry gaps:** USPVDB misses sites under 1 MW, and New England has many community-solar sites below that. Report
  T1/T2 with `--truth union` too (D11), and hand-check 50 false positives of T2b with year-matched NAIP pairs
  (step 5) to estimate how many are real but unlisted.

### 6.4 Live queries (step 7)

The agent finds its own seeds, so these show the product, not the method: "solar farms built in Maine since 2020",
"solar farms in Massachusetts in 2018", "new solar farms in Rhode Island between 2019 and 2023", plus two non-solar
controls whose answer should be "almost nothing new" (golf courses, airports). Each is judged against USPVDB (solar) or
by the image check (controls) and logged with its `job_id`.

### 6.5 Go / no-go (decided on 3 Nov from T2b)

- **Ship change queries** if method (c), compared with baseline (b), at least halves the stable share in the top 50
  while keeping at least 70 % of the new sites that (b) finds in its top 100.
- **Otherwise ship per-year search only** (T1), with a "compare with year A" view that shows the before/after NAIP pair
  and lets the user judge. Change ranking moves to the roadmap with probes (CONTEXT §5.7 signal 1 on probe scores).

**Result (29 Oct, run `20261029T184720Z-a99b69f1`, three seed draws; NAIP check run `20261029T185230Z-b4d25dc4`):
formally go, but the test is degenerate, so the decision rests on the numbers below.** Site-level search over all of
New England (`experiments/multiyear-ne/src/multiyear_ne/gonogo.py`, details in its README):

| T2b 2018→2023, line p10 | stable share top 50 | new facilities in top 100 | top 50 on no USPVDB site |
|---|---|---|---|
| (b) year-B search | 0 % | 0 (0 to 1) | 99 % |
| (d) (b)'s top 1,000 re-ranked by change | 0 % | 4 (1 to 9) | 93 % |
| (c) change, margin 0 to 0.1 | 0 % | 24 (18 to 28) | 77 % |

- **Why "go" is trivial:** (b) finds almost no USPVDB sites at all, old or new, so "halve its stable share" (0 %) and
  "keep 70 % of its new sites" (0) both pass automatically. The same holds for T2a and T2c, all three draws and every
  line (p5/p10/p25). The margin changes nothing.
- **What the sites are (NAIP 2018 vs 2023, draw 0):** (b)'s top 20 are existing school campuses, flat commercial roofs
  and sports fields (scores ≈ 0.9 in both years): the seed vector from NY/NJ/PA solar farms is closest to large
  roofs, not to New England arrays. (c)'s top 40 are all real new construction: 9 solar farms (8 in USPVDB, one
  unlisted), the rest new warehouses, parking lots, apartment blocks, subdivisions and gravel pits.
- **Decision:** ship change queries (step 3). The change ranking is the only one that finds new solar farms
  (24 of the 306 in its top 100, against 0), and what it returns otherwise is genuine change, which the live
  verifier can reject on the NAIP pair. The weak part is the concept, not the change method: a seed-mean vector does
  not separate solar arrays from other new built surfaces **[open]**: a probe, New England seeds, or a
  verifier-side filter.

### 6.6 Forest loss (added 28 Oct)

The loss counterpart of T2: "areas in New England that have become deforested since 2020".

- **Truth: Hansen Global Forest Change v1.13** (`GFC-2025-v1.13`, granules `50N_080W` and `50N_070W`, CC BY 4.0,
  "Source: Hansen/UMD/Google/USGS/NASA"). `lossyear` 1–25 marks a stand-replacing loss detected mainly in 2001–2025,
  and `treecover2000` gives canopy cover in 2000 **[fact, download page, read 28 Oct]**. 2011–2025 were produced with
  an updated method, which does not matter for 2017–2025. Hansen pixels are 0.00025° (40,000 per 10° granule; ≈ 28 m north–south × 20 m east–west at 44° N) **[fact, file transform]**. Each
  40 m cell is sampled at five points (centre and 10 m in from each corner).
- **Rules [decision]:** a cell **lost forest between A and B** if at least 3 of its 5 samples have a loss and the most
  common loss year y satisfies `A < y < B` (the D11 year rule). It is **stable forest** if mean `treecover2000` ≥ 60 %
  and no sample has any loss in 2001–2025. Other cells are don't-care.
- **Seeds:** 30 OSM `landuse=forest` / `natural=wood` polygons of 2–50 ha in NY/NJ/PA (held out, like the solar seeds).
  They come from the shared PostGIS database and are kept only if Hansen agrees they are stable forest (mean cover
  ≥ 70 %, no loss).
- **T4:** A = 2020, B = 2025, all of New England (T4a), and per state. Metrics as in §6.3: AUC of `s_A − s_B`, lost vs
  stable, at the cell level; precision@50/100 of grown loss sites; recall of Hansen loss area. Baseline (a), generic
  change `1 − cos(v_A, v_B)`, matters more here than for solar: a clear-cut changes the whole vector, so generic
  change may already do well. The question is whether the forest query removes non-forest change (crops, building).
- **Caveat:** Hansen counts clear-cut harvests as loss, and in New England most loss is rotational logging that
  regrows. "Deforested" in a query maps to "forest loss" here, not to permanent conversion.
- **Code and runs:** `experiments/multiyear-ne/src/multiyear_ne/forest.py` (`fetch`, `truth`, `seeds`).

### 6.7 Candidate truths for more change queries (added 28 Oct, not started)

Ranked by how much they would add. Like Hansen, each one is evaluation truth only; the live agent never reads it.

1. **Annual NLCD, Collection 1.2** (USGS, released 30 Jun 2026, doi:10.5066/P94UXNTS): land cover, land cover
   change, confidence and fractional impervious surface for every year 1985–2025, conterminous US **[fact, data.gov
   catalog entry, read 28 Oct]**, public domain (USGS). It covers all of 2017–2025, so it gives dated truth for "became
   developed since A" (forest or farmland to developed, rising impervious share), "farmland lost" and "forest
   converted" in all six states with many thousands of cases. Joined per 40 m cell like Hansen (§6.6). Pixel grid,
   class codes and file layout come from the product metadata when this is built; nothing is assumed here **[verify]**.
   **In progress (28 Oct)**, `experiments/multiyear-ne/src/multiyear_ne/nlcd.py`, two tasks:
   - **T5 "areas that became developed since 2017"** (A = 2017, B = 2025). Developed = classes 22–24 (≥ 20 %
     impervious); class 21 (lawns, parks) counts as neither. **New** = not developed and not 21 in 2017, first
     developed in a year y with 2017 < y < 2025 and developed every year after. **Stable** = developed in every year.
     **Never** = neither developed nor 21 in any year.
   - **T6 "farmland lost to development since 2022"** (A = 2022, B = 2025). **New** = pasture/hay or crops (81, 82)
     in 2021 and 2022, then developed from y = 2023 or 2024 onwards. Negatives: stable farmland (81/82 every year
     2021–2025) and stable developed. This is a two-concept query: the agent needs a farmland vector for year A and a
     developed vector for year B, then asks for cells high on the first in A and on the second in B.
   - Each 40 m cell gets the majority class of five samples, as in §6.6. The USGS bucket
     `s3://usgs-landcover/annual-nlcd/c1/v2/cu/mosaic/` (requester-pays) holds the files. The VM's role cannot read
     other accounts' buckets, so 2017–2025 were copied server-side to
     `s3://earthgrep-data-094028239533-usw2/research/anthony/nlcd/` (12.9 GB).
2. **Wind turbines (USWTDB, USGS):** turbine points with year online, from the same group as USPVDB. Maine ridgeline
   projects; pads and access roads cut into forest may show at 40 m. A test of the size floor.
3. **Golf course closures:** 9 New England polygons in OSM are tagged `disused:leisure` or `was:leisure=golf_course`
   (28 Oct). A loss query, and with solar a two-concept demo ("golf course to solar farm"). New golf courses since
   2017 have no dated truth (10 of 867 OSM courses carry a `start_date`, none after 2010) and serve as a control whose
   answer should be "almost nothing" (§6.4).
4. **Data centres since 2020:** few in New England. The showcase region is Northern Virginia (Loudoun, Prince
   William), which would need `US-VA` on the VM. There is no dated public list yet **[open]**. Main confusion:
   warehouses.
5. **Power plant retirements (EIA-860 retirement year):** a retired plant usually still stands, so only demolitions
   show. A handful of New England cases. A hand-checked before/after gallery, not a metric.

### 6.8 First results for T4–T6 (29 Oct)

Run `20261029T034033Z-1a52582e`, cell level over all 107.3 M New England cells; details and every method in
`experiments/multiyear-ne/README.md` and `results/change-20261029T034033Z-1a52582e.md`.

- **T4 forest loss since 2020:** generic change `1 − cos(v_A, v_B)` is best: 91 % of the top 1,000 cells and 82 % of
  the top 10,000 are Hansen loss cells, AUC 0.98 against stable forest. The forest concept adds little, because in
  New England most big vector changes are forest loss.
- **T5 developed since 2017:** the developed-concept delta is best: 85 % / 70 % at the top 1,000 / 10,000, AUC 0.79.
  Generic change finds only 7 % (it ranks logging first).
- **T6 farmland to development since 2022:** 10 % at the top 1,000 at best. Not usable yet **[open]**: small,
  scattered truth over two years, and possibly solar farms on farmland that the developed seeds do not resemble.
- **T6 diagnosis (29 Oct, `t6`):** not solar (2.3 % of positives). 60 % of the positives are isolated single cells.
  The top 1,000 cells are 37–39 % "developed since 2022 from any cover" by NLCD, and most of the rest look like real
  new construction on NAIP, mostly on former forest. So "became developed since 2022" works. The farmland condition
  does not: absolute, soft and relative gates reach at most 11–14 % at the top 1,000. **[open]** a better farmland
  test (a probe, or seeds matched to New England hay fields), and whether a 3-year window is too short for NLCD.
- **Gating by the seed line per cell** drops most true positives. Rank by the delta instead.
- **Keyframe (0.95, 0.97):** top-list precision and recall equal the full layers for all three tasks, so change
  queries lose nothing at τ = 0.97.

### 6.9 New roads since 2017 (29 Oct)

Run `20261029T172535Z-229688a3`, `experiments/multiyear-ne/src/multiyear_ne/roads.py`; table and NAIP check in
`experiments/multiyear-ne/README.md`. A street (8–12 m) is too narrow for a 40 m cell, so the answer is built from OSM
road segments as mapped today: a segment is a candidate new road when at least half of its cells changed between 2017
and 2025 (cos < 0.90) and were undeveloped in NLCD 2017 [decision for this check].

- 16,456 of 1.86 M segments (5,900 of 422,000 km). Residential and service candidates are mostly new subdivisions,
  lots and commercial sites with their roads (~15 of 18 on NAIP) and include 70–90 % of the segments NLCD calls newly
  developed. Track candidates are logging next to existing tracks. Major roads: almost none, as expected.
- So "new roads since 2017" works as **OSM roads × change since A × undeveloped in A**, with the road class as a
  filter. The agent needs a road layer (OSM) and a change layer; no road concept vector. Widenings stay invisible.
- NLCD maps paved roads as developed (74 % of TIGER-road cells in 2017), which answers the earlier [verify].
  OSM `start_date` / `opening_date` mostly mark rebuilt or planned roads, so OSM has no dated truth for new roads.

### 6.10 Two concepts: farmland converted to solar (29 Oct)

`/v1/change` (branch `feat/change-search`) takes optional conditions: another concept's score in one of the two
years. "Farmland converted to solar since A" = gained solar plus farmland score in A ≥ a farmland line. On 2018→2023,
with the farmland line at p10 of the farmland seeds' cells, new USPVDB farms on 2018 farmland in the top 100 rise from 4 to 13;
on NAIP 22 of the top 40 are solar (9 without the condition). Windows ending in 2025 are weak before any condition
(2020→2025: 5 new farms in the top 100) **[open]**: the 2025 layer, or the 2024-based query. Details in
`experiments/multiyear-ne/README.md` and `docs/ms2/search.md` on that branch.

## 7. Risks and open items

- ~~All nine layers finished~~, ~~2025 complete for New England~~, ~~Germany in the build~~: checked 27 Oct (§5.1).
- ~~NAIP campaign years~~: checked 27 Oct (§5.1).
- **No NAIP after 2023:** change results for B = 2024–2025 (T2a, T2c) cannot be confirmed on a photo taken after the
  change. **[open]** whether to judge those on embedding scores alone, cap the image-checked window at 2023, or add a
  newer imagery source.
- **[open]** Exact per-cell join vs top-N variant in the service (§4, decided from baseline (d)); owners and dates (§5).
- **Cell ids across years** are the same by construction and checked on US-RI; step 1 asserts it for every New England
  region and year before any score is computed.
- **Small sites:** across 370 concepts, objects of 1–10 ha reach a median p@50 of only 0.06 at 40 m (atlas size
  floor, M5 probe); solar from OSM outlines is better (0.36 averaged seeds at 40 m, ground truth §3). Many New England sites are
  2–5 ha, so results are reported by size bin and small-site misses are expected.
- **Snow and leaf-off seasons** are inside the annual embedding; Element 84 reports that short events are treated as
  noise (CONTEXT §4), but New England winters are not short. Watch the stable share in forested states (VT, NH, ME).
- **Germany later:** the world build already covers it (§5.1), so a search-only demo through `/v1/search` with
  `regions=["DE"]` needs no new data; the agent there needs OSM and an imagery source first.

## 8. Sources

- Annual NLCD Collection 1.2, USGS (2026): https://doi.org/10.5066/P94UXNTS; catalog entry
  https://catalog.data.gov/dataset/annual-national-land-cover-database-nlcd-conterminous-united-states-collection-1-2-land-co
- Hansen, M. C., et al. 2013. High-Resolution Global Maps of 21st-Century Forest Cover Change. Science 342: 850–53.
  Data: https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/download.html (v1.13, CC BY 4.0).
- CONTEXT §5.7 (change), §8 (scope); `decisions.md` D11 (USPVDB protocol), D18 (strict criterion), D22 (this decision).
- `docs/ms2/ground-truth.md` §2.1 (sizes), §3 (experiments), §13 item 13 (coverage), §15 (decisions 8, 19, 23, 24).
- Atlas P7: `experiments/cluster10m/atlas/ATLAS_REPORT.md`; feasibility test 3: `docs/feasibility.md`.
- #37 (world build, 9 years), #44 (year and resolution per request), `experiments/aws-320m/RESULTS.md`.
- Research VM, shard format, cell-id joins and `eg-fetch`: `infra/aws/research/README.md` and `AGENTS.md` (#57–#60).
- USPVDB v4.0 (USGS / LBNL, public domain; acknowledge USGS/LBNL). OSM data (c) OpenStreetMap contributors (ODbL).
  "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." (CC-BY 4.0).
