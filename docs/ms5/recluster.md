# MS5: the full recluster of November 2026 (retraining run with a quality gate)

Status, final (Dec 2026): done. Run v1 was stopped by the quality gate (wrong regions file). Run v3 passed it with two
written tolerances and has been live since 27 Nov 2026, 10:59 PM ET: the search box serves
`aef-v1-2025-l40-k65536-rc-20261126T201436Z` and the change store `history-tau0.90-k262144-20261127T124911Z`
(581 regions, 275 of them cold). The run log, the gate and the switch are below.

## Why

The search index is a k-means model over AlphaEarth (AEF) embeddings. Each 40 m cell is stored with the cells of
its cluster, so a query reads only the clusters whose centroids match it (`docs/ms2/model.md`). The live 2025 model
(build `aef-v1-2025-l40-k65536-ae-20261026T062643Z`) was trained on 26 Oct 2026 for the 590 regions of the Americas
and Europe. On 25 Nov the team changed the regions:

- **Dropped:** Romania and Greece.
- **Added:** Iceland, Luxembourg, Estonia, Latvia, Lithuania, Slovenia, Slovakia and Ukraine (41 regions).
- **Hot and cold:** the US, the 26 European countries and other data stay on the search box disk ("hot").
  Canada and Latin America move to S3 only ("cold": still searchable, but slower).

A new region set means new training data, so we retrain the model on all regions at once and rebuild everything
that depends on it. This is the yearly retraining the MS3 pipeline (`infra/aws/pipeline/`) does at toy scale for
the Netherlands. Here it runs at full scale: about 27 billion cells per year.

## How it runs without anyone awake

```
Mac (one paste, 25 Nov 8:24 PM ET)
  └─ infra/aws/recluster/start.sh ── SSM ──> data box: runner.sh (systemd unit eg-job-runner, 7 days)
                                               every 5 min: git fetch main
                                               new file infra/aws/recluster/go/<step>  ->  <step>.sh once
```

| step | runs on | does | waits for | output under `s3://earthgrep-data-094028239533-usw2/history/recluster/` |
|---|---|---|---|---|
| 10-index | build VM, 128 vCPU (i4i.32xlarge; fallbacks i7ie.24xlarge, i4i.16xlarge) | regions file; 2025 40 m index (k = 65,536) and 320 m index (k = 4,096) of all regions, straight from the public AEF COGs; verify | | `2025-v1/index/`, `2025-v1/out/` |
| 12-osm-regions | data box | OSM region outlines for the new regions: union of the live 590 and the new file (631), so the 1 Dec OSM rebuild (with Geofabrik extracts for the 8 new countries added) serves both | 10's regions file | `s3://…/osm/regions.parquet` (old copy kept as `osm/regions-590-20261026.parquet`) |
| 15-gate | data box | quality gate against the live build (below) | 10 | `2025-v1/gate-l*.md`, `GATE_PASSED` / `GATE_FAILED` |
| 20-supp | build VM, 32 vCPU (i4i.8xlarge) | 2017–2024 for the 41 added regions, each year assigned to that year's live centroids | 10's regions file | `supp/index/` |
| 30-store | build VM, 128 vCPU | change store (all 9 years, tau 0.90) over the new layers | 10 and 20 | `store-2025-v1/store/` |
| 40-switch | search box | hot regions onto the NVMe, cold regions served from S3; dev first, then the app | 15 passed, 30, Linus | (not written yet) |

Each build VM gets its code from the runner's git commit, writes `out/run.log` to S3 every 2 minutes, writes `DONE`
or `FAILED`, and terminates itself. A watchdog stops it after a fixed number of hours (20 for step 10). The VM role
can read `index/` and write `history/` only. It cannot delete anything, so the live index and the live change store
stay as they are, and they remain the fallback after the switch.

Why on EC2 and not as SageMaker jobs: one world year is about 2 TB of COGs and 27 billion cells, and assigning every
cell to its cluster needs one machine with about 1 TB of RAM and fast local disk. SageMaker had a quota of 0 for every
large instance type on this account, and the largest SageMaker instance (ml.m5.24xlarge, 384 GB, approved 26 Nov)
is still too small for the full assignment. The SageMaker pipeline is where the training step is shown and gated, on a
sample at the world index's k (section "SageMaker pipeline at world-index size").

## Quality gate (step 15)

`infra/aws/recluster/gate.py` compares the new build with the live one. The switch uses a build only if every check
passes:

| check | rule |
|---|---|
| structure | each region's offsets tile its `.bin` exactly; the sha256 of every file equals the manifest |
| source | the sampled cells are byte-identical to the AEF COGs (independent read through rasterio) |
| regions | the sampled cells lie inside their region polygon |
| cells | every kept old region has **exactly** the live build's cell count (same tiles, same rule) |
| objective | k-means mean cosine of the training sample to its centroid ≥ 0.95 and ≥ the live value − 0.01 |

From 27 Nov the gate can take two written tolerances (`gate.py --cells-tol`, `--max-outside-frac`; both 0 by
default). Run v3 passed with 4 % and 1e-5, see the run log.

Recall@50 of the verify regions (US-MA, US-RI, NL, EE, SI) is reported but not gated. Small regions miss on a scan
fraction by design and pass with the service's cell floor (`docs/ms2/index-build.md`).

## What happened (run log)

All times are Boston time (ET).

| when (26 Nov) | what |
|---|---|
| 1:44 AM | Steps 10, 15, 20 and 30 start. Step 10 stops: there is no regions file at the path it expects. |
| 2:10 AM | **Run v1.** Step 11 (step 10 again) starts the build VM with `worldtest/regions.parquet` from the test bucket. |
| 2:26 AM | The build is finished after 15 minutes. It has 62 regions and 0.76 B cells. The live build has 590 regions and 27.3 B cells. |
| 2:30 AM | **The quality gate fails** (`cells`: 519 of the 540 kept regions are missing). `worldtest/` was a small test run (21 of the kept regions), not the live world build. The gate does its job: nothing can switch to this build. |
| 2:15–4:33 AM | Step 20 builds 2017–2024 for the 41 added regions with the live centroids (16 layers, DONE). These builds stay valid. |
| 4:36–5:30 AM | Step 30 (change store) starts on the v1 index and stops with "not enough free space". |
| 3:00 PM | We read the step logs on the ops status page and find both failures. **Run v2** (PR #324): start from `osm/regions.parquet` (the 590 live regions); `regions.py` refuses a file whose ids differ from the live manifest; a build VM without instance-store NVMe stops at once. |
| 3:08 PM | Step 13 (diagnosis): both i4i.32xlarge VMs had 8 NVMe drives but no RAID, so they ran on the 400 GB root disk; that is why the store ran out of space. The i4i.8xlarge got its RAID. The old regions file had 21 regions in 3 countries. |
| 3:10 PM | Run v2 does not start: the data box may not copy an S3 object to S3 (it reads tags). Nothing launched. |
| 3:13 PM | **Run v3** (PR #325): the regions file goes down and up again, and the RAID setup waits for the drives and retries. Step 19 = index, 21 = gate, 32 = store (it now waits for `GATE_PASSED`). The VM checks pass: `old file = the live build's 590 region ids`, 581 regions after the change, `/dev/md0 28T` mounted. |
| 5:37 PM | Step 22 (progress, PR #326): VM running, 5,150 of 9,454 tiles and 15.3 B cells assigned after 1.6 h (about 50 tiles a minute). |
| 10:34 PM | The v3 index is finished (`2025-v3/DONE`): 581 regions, 27.695 B cells at 40 m, k-means objective 0.96915 (live: 0.96896). The 41 added regions have 617 M cells. |
| after 10:34 PM | **The v3 gate fails** on two checks. `cells`: 25 of the 540 kept regions differ from the live count, most by less than 0.2 %, the largest HU-NO (−1.63 %), HU-GS (−0.76 %) and AT-6 (−0.15 %). They are border regions in Hungary, Austria, Czechia, Germany (DE-RP), France (FR-GES), Belgium, Italy (IT-FVG) and Poland. `regions`: 1 of 116,200 sampled cells lies outside its polygon (FI-11, 61.59851 N 22.69126 E [verify]). Likely cause: the region outlines in `osm/regions.parquet` (27 Oct) are slightly different from the file the live build used, so a few border cells change sides. Step 32 (store) waits for `GATE_PASSED` and has not started. |
| 27 Nov, 12:00 AM | **Decision (Linus):** accept run v3 with a written tolerance. Step 25 re-runs the same gate with two limits: each kept region may differ from its live cell count by at most 4 %, and at most 1 in 100,000 sampled cells may lie outside its polygon. Everything else stays exact. Reason: a border region that really went wrong would be far more than 4 % off; 0.2–1.6 % is the normal effect of slightly moved outlines. The reports of the exact gate stay next to the new ones (`gate-l40.md`, `gate-l40-tol.md`). A pass writes `GATE_PASSED`, and step 32 (store) starts within 5 minutes. |
| 26 Nov, 11:54 PM | Step 25 passes (both layers). Step 32 starts the store VM (i4i.32xlarge, RAID0 28 TB mounted). |
| 27 Nov, 7:49 AM | Store build finished after 474 min: select (581 regions), train, assign, radius. 27.695 B cells, 7.789 B kept rows (28.1 %), k = 262,144 trajectory clusters, PCA explained 0.938. |
| 27 Nov, 10:20 AM | Upload of the store to S3 finished (4.56 TB, `store-2025-v3/DONE`). |

Log excerpt, step 22 (5:37 PM):

```
VM i-0ff90cf0c99e4b200 i4i.32xlarge started 2026-11-26T20:13:20Z: running
/dev/md0         28T  537G   27T   2% /mnt/nvme
old file = the live build's 590 region ids
old 590 regions, dropped 50 (['GR', 'RO']), added 41
{"msg": "assign progress", "done": 5150, "of": 9454, "cells": 15303537830, "s": 5786}
```

What the failures show for the presentation: the gate stopped a wrong build before it reached any user, and every
failure left a log that named its cause. The fixes are checks that make the same mistakes stop at the start (wrong
regions file, missing fast disk) instead of hours later.

## SageMaker pipeline at world-index size (27 Nov)

The build above runs on one VM because it must assign all 27.7 B cells. To show the same retraining as a managed ML
workflow, the MS3 SageMaker pipeline got a second scope (`infra/aws/pipeline/README.md`, "World sample scope"):
pipeline `earthgrep-kmeans-americas-europe-40m`, GetData -> ValidateData -> TrainKMeans (k = 65,536) -> Evaluate ->
QualityGate (held-out mean cosine ≥ 0.95) -> Publish (model registry). Its data is a random sample of the regions the
world build covers: 300 random AEF 2025 tiles from the Americas and Europe, 3 % of each tile's cells, 10 M cells for
training. Every job runs on `ml.m5.24xlarge` (quotas approved 26 Nov). Rough cost of the run: about $13–15 (2.3
instance-hours, list prices).

| | value |
|---|---|
| execution | `qblgrxk63o44` |
| result | **Succeeded**, all 6 steps |
| started / finished (ET) | 27 Nov, 12:52 AM / about 3:12 AM (sum of the step times) |
| step times | GetData 753 s, ValidateData 152 s, TrainKMeans 7,126 s, Evaluate 303 s, QualityGate 0 s, Publish 1 s |
| GetData | 300 of 300 sampled tiles gave cells (from 11,307 candidates); 27,525,293 cells (26,149,028 train, 1,376,265 held out) |
| ValidateData | all 9 checks passed (int8 [26,149,028, 64], unit length 1.0, no masked rows, every tile read) |
| TrainKMeans | k = 65,536 on 10 M sampled cells; stopped after 8 iterations (tolerance 1e-4) at objective 0.9827; 117 min |
| Evaluate (held-out cells) | mean cosine **0.9822** (gate ≥ 0.95), median 0.9882, 5th percentile 0.9443, 99.4 % above 0.9; 99.96 % of clusters used, largest cluster 0.01 % of cells |
| model package | version 1 of `earthgrep-kmeans-americas-europe-40m`, Approved, 27 Nov 3:11 AM ET |
| W&B | not used for this run (Linus, 27 Nov: no W&B logging needed); the iterations are in CloudWatch |

Numbers from `infra/aws/pipeline/results.sh qblgrxk63o44` (read only, on the Mac). For comparison: the live world
build's k-means objective is 0.969 on its own training sample (all cells, all regions). The sample scores higher
for two reasons: 10 M cells give each of the 65,536 centroids far fewer points to cover, and the held-out cells come
from the same 300 tiles as the training cells, so they look much like them. The run shows the managed workflow and its
gate. It does not show a better index.

## Results

From the run log above, `gate-l40-tol.md`, the store's `manifest.json` and the search box after the switch.

| | live (26 Oct build) | new (run v3) |
|---|---|---|
| regions | 590 (incl. Romania, Greece) | 581 in 49 countries (Romania, Greece out; 8 countries in) |
| cells (40 m, 2025) | 27.3 B | 27.695 B |
| k-means objective, 40 m | 0.96896 | 0.96915 |
| k-means objective, 320 m | 0.95874 | 0.95882 |
| index build time | (not logged) | about 7 h 20 min (VM start 3:13 PM to `DONE` 10:34 PM ET, 26 Nov) |
| change store | `history-tau0.90-k262144-20261105T182442Z` | `history-tau0.90-k262144-20261127T124911Z`: 7.789 B rows, 4.56 TB, build 474 min |
| on the search box NVMe | everything (index 1.8 TB, store 4.0 TB) | hot regions only (store 2.2 TB); 275 cold regions read from S3 |
| free space on the NVMe | about 0.6 TB | 2.2 TB (before other data) |

## The switch (step 40)

The switch is one PR. It is merged only after `2025-v3/GATE_PASSED` and `store-2025-v3/DONE` exist. It changes:

- `infra/aws/search/sources.env`: the new 2025 layers first, the live builds for 2017–2024, then the added
  countries' older years. The change store key points to `history/recluster/store-2025-v3/store`.
- The agent's region files in `src/tools/earthgrep_tools/data/`: `regions.geojson.gz` (581 regions in 49
  countries), `region_aliases.json` (rebuilt from Wikidata; all 581 regions matched), `region_outlines.json.gz`, and
  the town names in `src/frontend/public/towns.json` (GeoNames, 32,366 towns).
- Country lists and groups in `earthgrep_tools.states` / `aliases`: Romania and Greece are out; Iceland, Luxembourg,
  Estonia, Latvia, Lithuania, Slovenia, Slovakia and Ukraine are in. There is a new "Baltic states" group.
  "Benelux", "Nordic countries" and "Visegrad countries" are now complete.

Order: merge, deploy dev (`infra/aws/app/deploy.sh dev`) and the search box (`infra/aws/search/deploy.sh`), test a
search in a new country on dev, then release the app. Fallback: revert the PR and deploy again. The old builds under
`index/` and `history/build/` are unchanged.

**First try, 27 Nov 5:13 PM ET: stalled.** `deploy.sh switch` started, but after hours the box still served the old
builds and no disk space had moved. The data box cannot reach the search box, so step `28-switch-diag` replayed
history-sync's checks against S3: the new store's manifest and build_id were fine (2,221 GB of hot regions to copy,
of 4,565 GB). The cause was in the box's sync scripts: `index-sync.sh` and `history-sync.sh` read `sources.env` with
`source`, and the new `EARTHGREP_INDEX_PREFIXES=history/recluster/2025-v3/index index ...` has spaces, so bash ran
`index` as a command. Under `set -e` history-sync stopped before it removed anything and retried every 10 minutes;
`switch.sh` waited for it. Searches kept working on the old builds the whole time. The fix reads the file as text
(`while IFS='=' read`), a test runs that block on the real file, and `deploy.sh switch` now restarts a switch that is
still running (every step resumes).

**Second try, 27 Nov 9:50 PM ET: done.** With the fix deployed, the old store was removed, the new store's hot
regions copied (2,221 GB) and the new 40 m and 320 m builds loaded. By 10:59 PM ET the box served
`aef-v1-2025-l40-k65536-rc-20261126T201436Z` and `history-tau0.90-k262144-20261127T124911Z` (581 regions, 275 cold),
with 2.2 TB free. Quebec read from S3 (87 requests, 444 MB, 3.1 s), Rhode Island from the NVMe (0 S3 requests).
A dev test right after: "solar farms in Estonia" found 75 (a new country). Change searches failed with "no change
store": the new store's manifest lists its sources as `{"roots": [...], "builds": [...]}` (a store over several
index roots), and the search service read the roots as layer keys, so it never used the store. Fixed in the search
service (`_store_source_keys`, with a test).

The OSM database got the new countries before the switch (step 12 and the 1 Dec rebuild), so OSM lookups work in the
new countries from the first day.

## Disk after the switch (measured 25 Nov, rough after)

Search box `/mnt/index` (i7ie.3xlarge NVMe, 6.9 TB): 6.3 TB used today. That is the 2025 40 m index for all regions
(1.8 TB), the change store (4.0 TB), 320 m layers for 9 years (0.26 TB), scope grids (0.15 TB) and the S3 cache
(22 GB). After the switch, roughly: the hot index is ~0.65 TB, the hot change store is ~2.0 TB, plus the same 0.45 TB
of other files and ~1.5 TB of other data as COG. That is ~4.6 TB used and ~2.3 TB free. Linus decided on 25 Nov
to stay on this box for now.

## Cost (rough, list prices)

| item | rough |
|---|---|
| step 19 (index v3): i4i.32xlarge, ~5–6 h (measured pace) | $55–65 |
| step 20: i4i.8xlarge, 2.3 h (done) | ~$7 |
| step 32 (store v3): i4i.32xlarge ~8–10 h, plus S3 Infrequent Access reads of 8 older years (~16 TB) | $250–270 |
| new S3 data while both versions are kept (~7 TB) | ~$160 per month |
| failed runs v1 (index 15 min, store 1 h, both i4i.32xlarge) | ~$15 |

AWS budget alert, 26 Nov: $2,427 actual for November of the $3,000 budget `earthgrep-monthly-3000` (paid from the
account's credits). The rest of the recluster in November (index v3, store v3, its S3 reads, 4 days of the new S3
data) is roughly $350, and the normal running cost for the last 4 days is roughly $300, so November ends near
$3,000–3,150 (rough).

## Screenshots

In `docs/ms5/screenshots/`. They are rendered from the run outputs (step logs, gate.json, results.sh). They are not
AWS console captures: the cloud threads have no console login.

| file | shows |
|---|---|
| `sagemaker-run.png` | the SageMaker run `qblgrxk63o44`: 6 steps with times, the 9 data checks, the evaluation |
| `quality-gate.png` | the exact gate (failed) next to the gate with the written tolerance (passed), both layers |
| `timeline.png` | the run from v1 to the switch, with each failure and its fix |
| `dev-estonia-solar.jpg` | dev after the switch (27 Nov, about 11:05 PM ET): "solar farms in Estonia", a new country: 75 found (73 sure, 2 probable) |
| `dev-lithuania-change.jpg` | dev after the change-store fix (#356, 27 Nov, about 11:50 PM ET): "new solar farms built in Lithuania since 2019", a change search over the new store: 16 confirmed |

The two dev pictures are real app screenshots (test account recluster-probe@earthgrep.local). Console captures
(SageMaker pipeline graph, EC2 build VMs, S3 prefixes) need someone with a console login.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. (CC-BY 4.0)
