# Multiyear search on New England: plan

**Status:** proposed 27 Oct 2026 (Anthony), team to confirm; decision record D20 in [`decisions.md`](decisions.md).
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
- Year-matched NAIP chips: the image check uses the NAIP campaign nearest the layer year, and change results show a
  before/after pair.
- An offline evaluation (no LLM) against USPVDB with fixed seeds, plus a handful of live agent queries.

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

### What we do instead (CONTEXT §5.7, signal 1 only)

Gate on the concept first, then compare years on the same query vector:

1. **Query vector.** `q` = unit mean of the seeds' vectors in year B (the agent's existing `seed_vector`, called with
   layer `l40-B`). Seeds are sites that existed before year A, so they look like the concept in both years.
2. **Pass 1, year B.** Similarity search of `q` on `l40-B`, New England regions, top N sites (N ≈ 1,000 for the
   evaluation; the live cap is `k_sites ≤ 100` today, `src/search/earthgrep_search/app.py`).
3. **Pass 2, year A.** Read the year-A vectors of each site's best cells from the COGs (`/v1/vectors` already reads the
   layer's year, #44) and score `s_A = q · v_A`; `s_B` comes from pass 1.
4. **Calibrate on the seeds.** The seeds' own `s_A` scores give the "was already there" distribution. A site is new if
   `s_A` is below a low percentile of that distribution (the percentile is swept in the evaluation) and
   `s_B − s_A` exceeds a margin. Ranking: by `s_B − s_A` among sites that pass.
5. **Disappeared (optional):** the same with A and B swapped.

The search index is not used for pass 2: it is sorted by (region, cluster), not by cell, so looking up a cell's year-A
vector there is a scan. COG reads for ≤ 1,000 sites hit a few dozen AEF tiles, which the block cache holds.

Where it lives **[open]**: either one endpoint `POST /v1/change` in `src/search` (one call, both passes, unit-tested
against brute force on the RI sample) or two agent tool calls. Recommendation: the endpoint, so the evaluation and the
agent run the same code.

## 5. Steps

| # | Step | Touches | Done when |
|---|---|---|---|
| 1 | **Data check.** ~~Confirm finished builds and New England shards~~ (done 27 Oct, §5.1); warm the six New England shards of every 40 m year on the search box (one full-scan query per year, 7.7 GB each, under `EARTHGREP_MAX_FETCH_GB` = 20); ~~list NAIP campaign years per state~~ (done 27 Oct, §5.1) | search box | bytes fetched per year |
| 2 | **Change search.** `POST /v1/change` (§4), `k_sites` up to 1,000 for internal callers | `src/search` | tests on the RI sample: pass 2 equals a brute-force reference; latency for all New England logged |
| 3 | **Evaluation harness (no LLM).** Fixed seeds, tasks T1/T2, metrics and baselines of §6; report with chips and map links | `src/eval` (new subcommand `change`) | report in `docs/reports/` with a `run_id`; go/no-go of §6 decided |
| 4 | **Year plumbing in the agent.** Layer per call instead of per worker (`HttpSearch(..., s.layer)` in `worker.py`); `set_plan` takes a year or a year pair; the system prompt drops "year 2024"; a `change_search` tool; events and results carry the layer | `src/agents`, `src/common/earthgrep/schemas.py` (`QueryPlan.years` exists), `src/api` models, `openapi.yaml` | fake-agent e2e passes with a year and with a change query |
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

**Order:** 1 → 2 → 3 is the critical path and gives the go/no-go; 4, 5 and 6 do not depend on the evaluation and can run
in parallel once 1 is done. Proposed dates: steps 1–3 by **Tue 3 Nov**; steps 4–6 by **Tue 10 Nov**; step 7 and freeze
**Wed 11 Nov**. Owners **[open]**.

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

**Seeds** (fixed, no LLM): 30 USPVDB polygons from NY, NJ and PA that operated before 2017, so New England is held out
(D11). Three seed draws; report the mean and the spread.

### 6.3 Metrics and baselines

- Unit: sites as returned by the search service (merge distance 120 m). A site is correct if its peak cell lies in a
  true footprint buffered by one cell (strict criterion, D18). Sites touching only don't-care footprints are dropped.
- **T1:** precision@k for k = 10, 50, 100 and k = min(100, n); recall at n and 3n; by size bin (< 1, 1–5, 5–20,
  > 20 ha). Purpose: show that every year's layer searches as well as 2024 does.
- **T2:** precision of "new" at 10/50/100; recall of new sites at n and 3n; **stable share** = fraction of the top 50
  that are stable sites (the main failure mode); all by size bin.
- **Baselines for T2:**
  - (a) generic change, `1 − cos(v_A, v_B)` over all cells (atlas P7; expected ≈ 0);
  - (b) static year-B search with no year-A pass (its "new" precision is the base rate among found solar sites);
  - (c) §4 with the percentile and margin swept.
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

## 7. Risks and open items

- ~~All nine layers finished~~, ~~2025 complete for New England~~, ~~Germany in the build~~: checked 27 Oct (§5.1).
- ~~NAIP campaign years~~: checked 27 Oct (§5.1).
- **No NAIP after 2023:** change results for B = 2024–2025 (T2a, T2c) cannot be confirmed on a photo taken after the
  change. **[open]** whether to judge those on embedding scores alone, cap the image-checked window at 2023, or add a
  newer imagery source.
- **[open]** Endpoint vs two agent tools (§4); owners and dates (§5).
- **Small sites:** across 370 concepts, objects of 1–10 ha reach a median p@50 of only 0.06 at 40 m (atlas size
  floor, M5 probe); solar from OSM outlines is better (0.36 averaged seeds at 40 m, ground truth §3). Many New England sites are
  2–5 ha, so results are reported by size bin and small-site misses are expected.
- **Snow and leaf-off seasons** are inside the annual embedding; Element 84 reports that short events are treated as
  noise (CONTEXT §4), but New England winters are not short. Watch the stable share in forested states (VT, NH, ME).
- **Germany later:** the world build already covers it (§5.1), so a search-only demo through `/v1/search` with
  `regions=["DE"]` needs no new data; the agent there needs OSM and an imagery source first.

## 8. Sources

- CONTEXT §5.7 (change), §8 (scope); `decisions.md` D11 (USPVDB protocol), D18 (strict criterion), D20 (this decision).
- `docs/ms2/ground-truth.md` §2.1 (sizes), §3 (experiments), §13 item 13 (coverage), §15 (decisions 8, 19, 23, 24).
- Atlas P7: `experiments/cluster10m/atlas/ATLAS_REPORT.md`; feasibility test 3: `docs/feasibility.md`.
- #37 (world build, 9 years), #44 (year and resolution per request), `experiments/aws-320m/RESULTS.md`.
- USPVDB v4.0 (USGS / LBNL, public domain; acknowledge USGS/LBNL). OSM data (c) OpenStreetMap contributors (ODbL).
  "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." (CC-BY 4.0).
