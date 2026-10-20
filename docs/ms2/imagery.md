# MS2: aerial imagery without a rate limit, image size for large objects, stuck jobs

Written 20 Oct 2026 (branch `ms2/imagery`). Three changes to the agent stack of [`agent.md`](agent.md):

1. **Imagery.** NAIP chips are read straight from the Cloud-Optimized GeoTIFFs instead of through Microsoft Planetary
   Computer's data API, which blocked each App VM's IP with `403 You have exceeded a rate limit`. New default
   `EARTHGREP_IMAGERY_BACKEND=direct`; the old method stays as `pc_tiler`.
2. **Image size.** The agent estimates the typical size of the object (`set_plan.typical_size_m`); result images are
   at least 1.2 × that, and the search merges cells up to a third of it apart into one site.
3. **Stuck jobs.** A sweeper fails jobs whose worker died (`running` with no event for 10 minutes).

Logs: `docs/ms2/logs/imagery-*.txt` / `*.jsonl`. Tests: `src/tools/tests/test_naip.py`, `src/agents/tests/test_harness.py`
(chip size, merge distance), `src/agents/tests/test_sweeper.py`.

## 1. Imagery: direct COG reads

### Why

The agent checks every seed and the top 25 results with a NAIP image (~40–60 images per job). The `pc_tiler` method
needs 2 Planetary Computer API requests per image (point lookup + server-side crop). Planetary Computer blocks an IP
after about 85 requests in 90 s. On 19–20 Oct the block lasted ~3 minutes; on 20 Oct it lasted **about 40 minutes on
both App VMs** (the token endpoint, polled once a minute from eg-app-1, answered 403 from 07:39 to 08:19 UTC and 200 at
08:20, while the evaluation jobs kept hitting the API). Blocked checks become `unsure` / unverified, and jobs took 3–4
minutes instead of ~2.

### How (`src/tools/earthgrep_tools/naip.py`)

| Step | What | Cost per chip |
|---|---|---|
| Footprint index | The newest NAIP item per state + quarter quad acquired since 2018, built once from Planetary Computer's GeoParquet snapshot of the `naip` STAC items (the collection's `geoparquet-items` asset, `abfs://items/naip.parquet` on account `pcstacitems`, one partition per year, 2010–2023). 220,160 items, 6.0 MB, `gs://earthgrep-dev-layers/imagery/naip-index/naip-2018-2023-20261020.parquet`. Each worker downloads it once (0.2 s from the bucket) and keeps it in memory. | a numpy bbox comparison, no request |
| Access | Anonymous HTTPS range reads with GDAL `/vsicurl/`. The blob container `naipeuwest/naip` is public: an unsigned range read answers 206. A SAS token is only fetched if the store ever refuses an anonymous read (`NAIP_SAS=auto`); it is shared through Redis until 10 minutes before it expires, i.e. ~1 token request per hour for all workers. | 1 request for the header (64 KB), then the tiles |
| Window | The chip square (Web Mercator, as before) is mapped into the item's UTM grid. The read uses the overview whose pixels are just finer than the output pixels (NAIP COGs: deflate, 512² tiles, overviews ×2…×32), so a 2 km chip at 512 px reads ×4 (0.6 m items) or ×8 (0.3 m items): ~600–850 px, not 3,300–6,700. | 1–4 merged range requests |
| Resample | Alpha-weighted bilinear reprojection to the px × px Mercator grid (GDAL warper with an alpha band), so black no-data never bleeds into the image. | ~20 ms CPU |
| Mosaic | A chip that runs off its item is filled from the other items under it (at most 4), the same campaign year first, then newest; all-black pixels count as no data. Quarter quads overlap by ~300 m, so seams are rare. | 0–3 more reads, in parallel |

`imagery_chip`'s signature and `Chip` result are unchanged (`items` are the same Planetary Computer item ids,
`captured`, `native_gsd_m`, `coverage`). Chips are still cached by `chip_id` in Redis for 24 h for
`GET /api/v1/chips/{chip_id}`; nothing is stored permanently. The index file name is part of the chip id. If the
index cannot be loaded, `imagery_chip` falls back to `pc_tiler` (logged, retried after 5 minutes).

The index has one row per state + quarter quad. Quarter quads on a state line are flown by both states, so both
are kept. The newest year per quad is 2019 (227 items), 2020 (38), 2021 (8,514), 2022 (103,256) or 2023 (108,125); the
snapshot has no 2024 items, and neither does the STAC API (checked: a `datetime >= 2024-01-01` search returns
nothing).

**Rebuild** (when Planetary Computer adds a campaign):

```bash
EARTHGREP_TOOLS_IPV4_ONLY=1 uv run python -m earthgrep_tools build-naip-index --out naip-2018-2024-YYYYMMDD.parquet
gcloud storage cp naip-2018-2024-YYYYMMDD.parquet gs://earthgrep-dev-layers/imagery/naip-index/
# then set EARTHGREP_TOOLS_NAIP_INDEX_URI to the new object (or change the default in settings.py)
```

**Access for the App VMs:** `eg-app-sa` got `roles/storage.objectViewer` limited by an IAM condition to
`imagery/` (`infra/gcp/iam.sh`). Checked from eg-app-1: the index downloads (200, 0.18 s), `backups/x` still answers 403.

### Terms of use

- NAIP is public domain (USDA FSA); the attribution string is unchanged.
- Planetary Computer's documentation (data access / SAS): datasets are anonymously accessible; rate limits apply to
  *token requests* and favour work inside Azure West Europe; data transfer goes directly to Azure Blob Storage, and
  a subscription key "won't have an effect on actual data transfer speeds". Reading the public blob container from
  outside Azure is therefore the intended use, not a way around a limit. We send at most one token request per hour
  (only if anonymous reads stop working) and never hand a token to anyone.
- **Not done:** no requests spread over extra IPs, no extra VMs, no new accounts.
- Egress is Microsoft's: ~0.5–1 MB per chip, ~50 MB per agent job, at most ~15 GB/day at the API's 300-job cap.

### Measurements on eg-app-1 (e2-standard-2, us-central1-a; blobs in West Europe)

200 random points inside the 48 contiguous states + DC per row (a different seed per row, so GDAL's block cache
cannot help), 512 px, PNG encoding included. Script: prototype of `naip.py` with the same reads (`docs/ms2/logs/imagery-bench.txt`).

| Method | Size | In parallel | Chips/s | p50 s | p95 s | Errors | 403 | Multi-item chips |
|---|---|---|---|---|---|---|---|---|
| direct | 400 m | 4 | 3.79 | 0.93 | 1.75 | 0 | 0 | 0 |
| direct | 400 m | 8 | 4.31 | 1.14 | 2.78 | 0 | 0 | 0 |
| direct | 2,000 m | 4 | 3.14 | 1.04 | 2.56 | 0 | 0 | 72 |
| direct | 2,000 m | 8 | 4.66 | 1.47 | 3.18 | 0 | 0 | 73 |
| direct, production code (`imagery_chip`) | 400 m | 8 | 4.53 | 1.34 | 4.82 | 0 | 0 | 4 |
| direct, production code (`imagery_chip`) | 2,000 m | 8 | 4.27 | 1.58 | 3.80 | 0 | 0 | 44 |
| pc_tiler (tools session, laptop, 20 Oct 01:00 ET) | 400 m | 1 | ~0.9 | 1.08 | 3.41 | – | – | – |
| pc_tiler (tools session, laptop) | 1 km | 4 | 1.7 | – | – | – | – | – |
| pc_tiler on eg-app-1, 20 Oct 07:39–08:19 UTC | any | any | 0 | – | – | all | all | – |

One point per 200 had no imagery (open water inside a state outline). The production runs are 100 chips each; the
first chip of a process also loads the index (4.8–5.1 s including the download).

The `pc_tiler` row for eg-app-1 is not a benchmark: during the whole session the VM's IP was blocked, so a fair
`pc_tiler` benchmark there was impossible. Its sustained ceiling is set by the limit, not by latency: ~85 requests per
90 s at 2–3 requests per chip ≈ **0.3–0.5 chips/s per IP**, then a block of minutes. The direct backend sustains
~4.5 chips/s per VM, about 10× that, with no block.

### If direct Azure reads stop working: NAIP on AWS (not set up)

[NAIP on AWS](https://registry.opendata.aws/naip/) (Esri, AWS Open Data): `s3://naip-visualization` holds 3-band RGB
COGs (the format we need), `naip-analytic` 4-band MRF, `naip-source` raw GeoTIFF, all as quarter-quad tiles with the
same 300 m buffer, in **requester-pays** buckets in `us-west-2`. Using them from GCP would need an AWS account with a
payment method (a new paid resource, so not created), SigV4-signed GDAL reads (`AWS_REQUEST_PAYER=requester`) and
egress at AWS's internet rate (~$0.09/GB: ~1 MB per chip ≈ $0.005 per agent job), plus a footprint index of that
bucket's layout. Nothing else in `naip.py` would change.

## 2. Image size and site merging for large objects

**Change.** `set_plan` has a new field `typical_size_m`: the agent's estimate of the largest extent of one typical
such place (the system prompt gives airport ~2,000, golf course ~1,000, quarry ~800, solar farm ~500, stadium ~300,
parking lot ~150). It is required in the tool schema and optional in code (`None` = the old behaviour).

| | Before | Now |
|---|---|---|
| Result-site image | 1.6 × site bbox, at least 300 m, at most 2,000 m | max(that, 1.2 × `typical_size_m`), clamped 200–2,000 m |
| Result-site image centre | the site's best cell | the site bbox centre when the image holds the whole bbox, else the best cell |
| Seed image (OSM outline) | from the outline's area | unchanged |
| Seed image (point) | 600 m | 1.2 × `typical_size_m` (600 m when unknown) |
| `/v1/search` `merge_m` | 120 m (service default) | clamp(`typical_size_m` / 3, 120, 1,000) m |
| Checks in parallel per job | 4 | 8 (`AGENT_VISION_CONCURRENCY`) |

The `plan` event gets the additive field `typical_size_m`; `query_runs.search_stats` records `merge_m`. The search
service already accepted `merge_m` (0–2,000), so eg-core is unchanged.

### Were tonight's airport rejections fragments? Mostly not.

The three "airports in Colorado" jobs of 20 Oct (06:17, 06:25, 06:32 UTC) ran before traces existed (traces start at
dd3809e, 06:41), so the check is done on what `query_runs` and Redis kept: every verdict with its reason and chip id,
and each chip's centre and size (chip metadata lives 24 h in Redis). Each checked result's centre was compared with
the 310 Colorado aerodromes in OSM (`aeroway=aerodrome`, outlines where mapped):

| Result checks with an image (2 jobs; the 06:17 job got none: rate limit) | Count |
|---|---|
| confirmed (`yes`), all inside an aerodrome (Buckley SFB, Centennial, USAF Academy airfield) | 3 |
| rejected or unsure, **inside** an aerodrome: a fragment (Centennial, 895 m image: "a paved strip with faded markings… may be a taxiway") | 1 |
| rejected, 77–1,400 m outside an aerodrome boundary | 4 |
| rejected or unsure, ≥ 2 km from any aerodrome | 36 |

Image sizes of the checked results were already 300–2,000 m (median ~900 m), and the vision model's reasons describe
what is there ("residential neighborhoods, a park with ballfield, a highway", "a reservoir shoreline… and a dam").
So **1 of 41 non-confirmed checks was a fragment case**; the rest were search false positives (flat developed or
open land whose 40 m embeddings resemble airport infields and aprons). The size and merge change fixes the fragment
case and makes one airport one site instead of several, but airport quality is mainly a seed/search problem (see
"What's left").

## 3. Stuck jobs: the sweeper (`src/agents/earthgrep_agents/sweeper.py`)

An arq cron job on every worker, once a minute (`unique`: one worker per minute). It scans `job:*` in Redis for
jobs whose status is `running` and whose `updated_at` (rewritten by every event) is more than 10 minutes old. A
running job writes an event every few seconds and arq kills it after 390 s, so 10 minutes of silence means its
worker is gone. Each such job is claimed with a compare-and-set in Redis (still `running`, `updated_at` unchanged;
`earthgrep.jobs.fail_if_unchanged`), so a job that just moved on, or a second sweeper, never fails it twice. It
then gets the events every failed job ends with (`error` `{code: internal, message: "worker stopped"}`, then
`status: failed`), and a `query_runs` row with what Redis still has (text, ids, plan, events; `timings.swept: true`).
`internal` is an existing job-level error code of the frontend contract, so the frontend needs no change.

## 4. Before / after on app.earthgrep.com

Same four queries as on 19–20 Oct, one at a time, through the public API (`scripts/e2e_query.py`), numbers from
each job's `query_runs` row (`docs/ms2/logs/imagery-eval-summary.txt`, events in `imagery-{before,after,after2}-*`).
"Checks done" = result sites the vision model actually saw an image of (the rest were "not checked": rate limit or
time ran short).

| Query | Code | Worker | Time s | Cost $ | Sites returned | Checks done / asked | Confirmed | Rejected | Unsure | Returned unverified |
|---|---|---|---|---|---|---|---|---|---|---|
| golf courses in Massachusetts | before (66f3f72) | eg-app-1 | 216 | 0.083 | 32 | 12 / 25 | 10 | 2 | 0 | 9 |
| | **after (b235560)** | eg-app-1 | **32** | 0.079 | 23 | **25 / 25** | **21** | 2 | 2 | 0 |
| quarries in Pennsylvania | before | eg-app-1 | 179 | 0.077 | 27 | 17 / 25 | 13 | 3 | 1 | 5 |
| | **after** | eg-app-1 | **32** | 0.074 | 23 | **25 / 25** | **21** | 2 | 2 | 0 |
| airports in Colorado | before | eg-app-1 | 233 | 0.100 | 3 | 27 / 40 | 2 | 24 | 1 | 0 |
| | **after** | eg-app-1 | **32** | 0.073 | 2 | **25 / 25** | 2 | 23 | 0 | 0 |
| solar farms in Arizona | before | eg-app-1 | 223 | 0.087 | 21 | 7 / 33 | 1 | 4 | 2 | 0 (26 shown as unsure) |
| | **after** | eg-app-1 | **34** | 0.075 | 6 | **25 / 25** | **5** | 19 | 1 | 0 |
| **all four** | before | | 179–233 | 0.347 | 83 | 63 / 123 | 26 | 33 | 4 | 14 |
| | **after** | | **32–34** | **0.301** | 54 | **100 / 100** | **49** | 46 | 5 | **0** |

- **Before** ran 07:57–08:11 UTC while Planetary Computer blocked both App VMs (the token endpoint polled from
  eg-app-1 answered 403 from at least 07:39 to 08:19). It is the worst case, but it is the state the live site
  was in. Three extra runs of the old code on eg-app-2 after its block had lifted (08:15–08:25, `after1` rows in the
  summary file) still left 4, 5 and 22 of 25 checks undone and took 124–228 s.
- **After:** no job failed, every requested check ran, no chip was retried, and jobs finish in ~32 s instead of
  3–4 minutes (first results after 13–17 s in the `after2` runs). Cost per job is unchanged ($0.07–0.08: the orchestrator dominates).
- **Quality** (judged from the verdict reasons): golf courses and quarries double their confirmed sites, because
  the checks now happen. Solar farms in Arizona: 5 confirmed, and the 19 rejections are now visible ("desert
  subdivisions", graded lots) instead of hiding among 26 unchecked results; the agent returns 6 sites, not 21
  unverified ones. **Airports stay poor** (2 confirmed of 25 before and after), as the fragment analysis above predicted.
- Plans in the after runs: `typical_size_m` golf 1,000, quarry 800, airport 2,000, solar 800 → `merge_m` 333, 267,
  667, 267 m.
- Deployed: eg-app-1 at 08:14 UTC, eg-app-2 at 08:29 UTC (both `b235560`, `/api/v1/health` ok on each VM and on
  app.earthgrep.com). To run the `after` jobs on the new code before eg-app-2 was updated, eg-app-2's worker
  container was stopped for the three `after2` queries (08:25–08:27 UTC) and started again.

**Sweeper, live check** (`docs/ms2/logs/imagery-sweeper-check.txt`): a fake job planted in Redis as `running` with
its last update 20 minutes old was failed by the cron within 60 s, with events `error` (`internal`, "worker
stopped") and `status: failed`, and a `query_runs` row (`timings.swept: true`, text "sweeper self-test …").

## What's left

- **Airports (and other concepts that are not distinct at 40 m).** The fragment fix is in, but 23 of 25 checked
  airport results are still not airports. Options: seeds from runways (`aeroway=runway` outlines) rather than
  whole aerodrome polygons, which are mostly grass; a negative-seed or probe step (CONTEXT: logistic-regression
  probes) to push away from generic flat land; or a finer layer (20 m) for this concept.
- **NAIP 2024+** is not on Planetary Computer yet (newest items 2023). Rebuild the index when it appears (above).
- **Two VMs read the same COG blocks** for repeated chips only through the 24 h chip cache; a shared block cache is
  not needed at this volume.
- The `pc_tiler` backend is only a fallback now; `docs/ms2/tools.md` keeps its measurements.

## Deviations from the plan

- **No SAS token in normal operation.** The plan was a cached SAS token per hour. The NAIP container accepts anonymous
  range reads, so the token is only a fallback (`NAIP_SAS=auto`), which removes the last dependency on the
  rate-limited Planetary Computer API. This matters because the token endpoint shares the per-IP block: from 07:39 UTC
  eg-app-1 and eg-app-2 got 403 from it as well.
- **Index file:** 6.0 MB, newest item per *state* + quarter quad (border quads keep both states' items, so either can
  fill a chip).
- **Read access for `eg-app-sa`** under `imagery/` (IAM condition) was added so the App VMs can load the index.
- **Image centre:** result-site images are centred on the site bbox when it fits (merged sites can be long and the
  best cell can sit at one end). Point seeds also use `typical_size_m`.
- **Checks in parallel per job: 8** instead of 4 (measured: 4.3–4.7 chips/s at 8 vs 3.1–3.8 at 4).
- **pc_tiler comparison:** a same-VM benchmark of the old method was impossible because the API blocked the App VMs
  for the whole session; the comparison uses the tools session's laptop numbers and the limit itself.
