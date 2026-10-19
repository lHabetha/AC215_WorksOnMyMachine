# cluster10m — 10 m cluster index, resolution study, concept atlas (Experiments 3–5)

Three runs on the spot VM `earthgrep-bench-c4d` (c4d-highmem-64-lssd, us-central1-b), 16–18 Oct 2026. Plain-language
summary of all five experiments: [`docs/experiments.md`](../../docs/experiments.md). The proposal that follows from
them is D12 in [`docs/decisions.md`](../../docs/decisions.md).

This folder holds the code, the reports and the small result tables. Everything large stays in the bucket under
`gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/` (project `earthgrep-dev`; use
`CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep`).

## The experiments

**Experiment 3: 10 m k-means cluster index** (16 Oct) · report [`v2/REPORT.md`](v2/REPORT.md)
- k-means with 65,536 and 131,072 clusters, trained on 100 M cells from all 1,532 CONUS tiles. The index was then built over 178 test tiles (9.69 B cells) and checked against exact search with 38 queries.
- v1 stopped after 3 iterations because FAISS sums its objective in float32 (stuck at 2^24). v2 re-trains with explicit iterations and float64 tracking.
- Recall@50 is 0.996 at 0.1 % scanned, about 0.18 s per query; a whole-US build is estimated at 10–12 h.

**Experiment 4: does finer resolution find more? 10 vs 20 vs 40 m** (16–17 Oct) · report [`study/FINAL_REPORT.md`](study/FINAL_REPORT.md)
- 17 OSM object kinds with 5 seeds each, scored by precision@50 against OSM at 10, 20 and 40 m with exact search. It also tests 40→10 m hybrids and the cluster index.
- 10 m beats 40 m clearly for only 1 of 17 kinds (parking). Averaging several seeds matters far more than resolution.
- Tables: `study/e1`–`e6` CSVs; plot: `study/e1_precision_vs_size.png`.

**Experiment 5: concept atlas, 370 concepts** (17–18 Oct) · report [`atlas/ATLAS_REPORT.md`](atlas/ATLAS_REPORT.md)
- 370 concepts (OSM tags, CDL crops, NLCD land cover) on 178 tiles, split by location into train, tune and test. Each concept is tried with every way of building a query (one seed, averages, probes, text only, feedback) at 10–160 m.
- A trained probe is best: mean precision@50 at 10 m is 0.171 with feedback, against 0.098 for one seed. 53 concepts reach ≥ 0.7. Mean P@50 by resolution is 10 m 0.171, 20 m 0.167, 40 m 0.163.
- Table: `atlas/atlas.csv`; plots: `atlas/*.png`.

## Layout

| path | what |
|---|---|
| `scripts/` | the code as it last ran (the atlas snapshot `atlas/scripts/`, a superset of the earlier ones): `c10/*.py` (Python modules run on the VM) and the shell drivers |
| `scripts/earlier-versions/` | the only files that differ in earlier snapshots: v1 `driver.py` and `evalivf.py` (`scripts/`), and the study's `studylayers.py` (`study/scripts/`) |
| `v2/`, `study/`, `atlas/` | reports, small CSVs and plots, copied from the bucket; the PNG links in the reports resolve here |

The scripts are VM job code, not a uv project: they ran in the `bench-40m` venv on the VM, with `src/ingest` on
`PYTHONPATH`. They are not linted or tested by CI (`experiments/` is excluded).

## Large outputs (bucket only, not committed)

Under `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/`:

| path | size | what |
|---|---|---|
| `sample/` | 7.2 GB | the 100 M-cell training sample |
| `train-k*/` (v1), `v2/train-k*/` | 17–35 MB each | centroids |
| `assign-k*/` (v1), `v2/assign-k*/` | 5.4–6.4 GB each | cluster assignment of the 178 test tiles (k = 65,536, 131,072, 65,536 on 25 M) |
| `eval-k*/`, `v2/eval-k*/`, `v2/layout-k*/`, `exact/` | < 10 MB | recall/latency results, cluster layouts, exact reference |
| `smoke/` | 340 MB | smoke runs before the night run |
| `REPORT-v1-early-centroids.md` | 16 kB | the v1 report, superseded by `v2/REPORT.md` |
| `study/exact/`, `study/smoke/` | 1.2 GB each | exact-search results, smoke runs |
| `study/osm/` | 2.4 GB | OSM extracts used as ground truth |
| `study/results/` | 5 MB | per-query results (`e1-found.json` 4.7 MB, `e1.csv` ... `e6.csv`) |
| `study/seeds/` | 120 kB | seed groups and query vectors |
| `atlas/labels/` | 10.5 GB | rasterised labels (OSM, CDL, NLCD, USWTDB, EIA-860) |
| `atlas/results/` | 25 MB | ~20,000 per-concept result files |
| **`atlas/gallery/`** | **185 MB** | **1,522 NAIP chips of top results; open `atlas/gallery/index.html`** |
| `logs/`, `*/logs/`, `atlas/control/` | < 6 MB | run logs, watchdog and supervisor logs |

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).
Map data © OpenStreetMap contributors, ODbL.
