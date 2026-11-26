# MS5: the full recluster of November 2026 (retraining run with a quality gate)

Status, 25 Nov 2026, 9 PM ET: steps 10 to 30 are merged, and the runner starts them by itself. No results yet. This
file gets the measured numbers, logs and screenshots as the steps finish. Nothing below changes the live product
until the switch (step 40), which needs Linus.

## Why

The search index is a k-means model over AlphaEarth (AEF) embeddings. Each 40 m cell is stored with the cells of
its cluster, so a query reads only the clusters whose centroids match it (`docs/ms2/model.md`). The live 2025 model
(build `aef-v1-2025-l40-k65536-ae-20261026T062643Z`) was trained on 26 Oct 2026 for the 590 regions of the Americas
and Europe. On 25 Nov the team changed the regions:

- **Dropped:** Romania and Greece.
- **Added:** Iceland, Luxembourg, Estonia, Latvia, Lithuania, Slovenia, Slovakia and Ukraine (41 regions).
- **Hot and cold:** the US, the 26 European countries and Massachusetts imagery stay on the search box disk ("hot").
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
large instance type on this account. A request for 1 × ml.m5.24xlarge was filed on 25 Nov. The SageMaker pipeline
stays the place where the training step is shown and gated at toy scale (MS3).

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

Recall@50 of the verify regions (US-MA, US-RI, NL, EE, SI) is reported but not gated. Small regions miss on a scan
fraction by design and pass with the service's cell floor (`docs/ms2/index-build.md`).

## Results

To be filled from `2025-v1/out/` (run.log, verify-l40.json, manifest-l40.json, sar.json) and `gate-l40.md`.

| | live (26 Oct) | new |
|---|---|---|
| regions | 590 | |
| cells (40 m) | | |
| k-means objective | | |
| build time | | |

## Disk after the switch (measured 25 Nov, rough after)

Search box `/mnt/index` (i7ie.3xlarge NVMe, 6.9 TB): 6.3 TB used today. That is the 2025 40 m index for all regions
(1.8 TB), the change store (4.0 TB), 320 m layers for 9 years (0.26 TB), scope grids (0.15 TB) and the S3 cache
(22 GB). After the switch, roughly: the hot index is ~0.65 TB, the hot change store is ~2.0 TB, plus the same 0.45 TB
of other files and ~1.5 TB of MassGIS imagery as COG. That is ~4.6 TB used and ~2.3 TB free. Linus decided on 25 Nov
to stay on this box for now.

## Cost (rough, list prices)

| item | rough |
|---|---|
| step 10: i4i.32xlarge, ~8–10 h | $90–110 |
| step 20: i4i.8xlarge, ~6 h | $15–20 |
| step 30: i4i.32xlarge ~8–10 h, plus S3 Infrequent Access reads of 8 older years (~16 TB) | $250–270 |
| new S3 data while both versions are kept (~7 TB) | ~$160 per month |

## Screenshots to take

`docs/ms5/screenshots/`: EC2 console with the build VMs, the S3 prefixes, CloudWatch CPU of the build VM, the gate
table, and the search on dev before and after the switch for a new country (for example solar farms in Estonia).

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. (CC-BY 4.0)
