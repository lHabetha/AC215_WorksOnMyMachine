# Vector-search benchmark at 40 m (CONUS 2024) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task
> (subagents only for independent work that never touches the VM lifecycle or GCS deletes). Steps use checkbox
> (`- [ ]`) syntax for tracking.

**Goal:** Measure how well compressed first passes (PCA-k × b-bit scalar quantisation, sign bits) plus an exact
int8 re-rank reproduce exact top-K search over all 5,373,953,730 valid 40 m cells of the contiguous US, 2024,
and at what latency and RAM.

**Architecture:** Branch from `origin/ann-index` and build on its `earthgrep` library (D4 layer format,
`runlog`, `aef.read_level`, `earthgrep_index.layerview.LayerView`). The existing ingest job writes the l40 and
l320 layers to a RAID0 of the VM's two local NVMe SSDs; the bucket is the backup. A new uv project
`experiments/bench-40m` (package `bench40m`) holds seeds, the exact reference, the recall simulation, the
FAISS/numba first passes, re-rank and reports. Quality (recall per variant) comes from one streaming
simulation pass; speed and RAM come only from real in-memory layouts.

**Tech Stack:** Python 3.14 (uv), numpy, rasterio/GDAL, faiss-cpu, numba (sign-bit kernel only), matplotlib,
pytest, ruff. GCP: VM `earthgrep-bench` (us-central1-c), bucket `gs://earthgrep-dev-layers`.

**Spec:** the user's prompt of 14 Oct 2026 (copied verbatim to `experiments/bench-40m/SPEC.md` in Task 1),
`docs/CONTEXT.md`, `docs/decisions.md` D3–D6, `docs/feasibility.md` test 7.

## Where I disagree with the spec, or verified it differently

Each item is checked against a file or a measurement and recorded in `docs/decisions.md` when acted on.

1. **Cell counts.** 5,373,953,730 is the *valid* cell count (`pca_spectrum.py` counts only unmasked cells in
   `n_cells`). Dense tiles hold 1,532 × 2048² = 6,425,673,728 cells, so masked = 1,051,719,998 and the l40 layer
   is **411 GB on disk, not 344 GB**. The bucket costs about $8.4/month, not $7.
2. **Per-cell int64 ids** would be 5.37 B × 8 B = **43 GB**, not 35 GB.
3. **Not every variant fits in RAM.** 128 GiB = 137 GB; codes for valid cells only:

   | variant | bytes/cell | GB | fits (≤ ~120 GB with headroom) |
   |---|---|---|---|
   | sign-bit 64-d | 8 | 43 | yes |
   | PCA-16 @ 4 / 8 bit | 8 / 16 | 43 / 86 | yes / yes |
   | PCA-24 @ 4 / 8 bit | 12 / 24 | 64 / 129 | yes / no |
   | PCA-32 @ 4 / 8 bit | 16 / 32 | 86 / 172 | yes / no |
   | PCA-48 @ 4 / 8 bit | 24 / 48 | 129 / 258 | no / no |
   | 64-d @ 4 / 8 bit | 32 / 64 | 172 / 344 | no / no |

   Variants that don't fit are timed on a fixed subset of tiles (the first 25 % in layer order), and the result
   is scaled linearly to the full layer. Those numbers are labelled **[calc]** in RESULTS.md. Recall needs no RAM: it
   comes from the streaming simulation (Task 8) for every variant.
4. **VM price.** n2-custom-12-131072 has 96 GB of standard and 32 GB of *extended* memory:
   12 × $0.01991 + 96 × $0.002669 + 32 × $0.00573 + 750 GB local SSD spot ($0.0433/GB-month) ≈ **$0.73/h**, not
   $0.63 (Cloud Billing catalog, 14 Oct 2026).
5. **UTM overlap.** D6 measured that CONUS tiles never reach outside their zone's 6° band, so no cell is in two
   tiles. I verify that on the real l40 layer (Task 7) instead of building a dedupe rule. I only add a
   dedupe if the check finds duplicates.
6. **De-quantisation.** The existing `layerview.dequantise_rows` computes v·|v| and folds 1/127.5² into the query.
   That gives exactly the README values without a gather, so I use it instead of a 256-entry LUT. A test pins it
   against both the README formula and a LUT.
7. **Recall without storing candidates.** After an exact re-rank, recall@K for C candidates is exactly the
   fraction of the exact top-K whose approximate score is at or above the C-th largest approximate score.
   So the simulation keeps only the top-500k approximate *scores* for each (variant, query), plus the
   approximate scores of the exact top-100k cells. No candidate ids are kept, and every (K, C) pair comes
   out of one pass.
8. **FAISS threads.** `IndexScalarQuantizer.search` parallelises over queries, so a single query runs on
   one thread. I wrap the codes in `faiss.IndexShards` (12 shards, threaded) to parallelise each query.
9. **FAISS has QT_4bit, QT_6bit and QT_8bit but no 5-bit.** The 5-bit variant exists only in the simulation.
   My quantiser reproduces FAISS's codec exactly (`code = floor(x·(2^b−1))`, decode `(code+0.5)/(2^b−1)`), so the
   simulated recall at 4/6/8 bits can be checked against real FAISS search (Task 10).
10. **Sign bits.** FAISS only does symmetric Hamming search on binary codes. Asymmetric scoring (float query · ±1)
    needs a small numba kernel with 8 per-byte lookup tables. That is the one place numba is justified.
11. **Ties.** At 4 bits many cells share identical codes, so their approximate scores tie exactly. Recall uses
    the expected value under random tie-breaking (Task 6), otherwise "≥ threshold" overstates recall.
12. **Page cache.** Re-rank latency is measured cold (`posix_fadvise(DONTNEED)` on the tile files before each
    query) and warm, and both are reported.
13. **Restore test.** The 698 GiB RAID can't hold a second copy of the 411 GB layer, so I time a restore of 10 %
    of the tiles and scale it up **[calc]**.
14. **Python 3.14.** The spec says 3.12, but `earthgrep-common` requires 3.14. This follows from your branch choice.
15. **Ingest executor.** The existing ingest uses threads; `pca_spectrum.py` used processes. Task 4 measures both
    on 48 tiles and keeps the faster one.

## Amendments at approval (14 Oct 2026; binding, see SPEC.md "Approval notes")

- **A1 (Task 1):** check that faiss-cpu and numba install and import on the VM (linux x86_64, Python 3.14), not
  just on the Mac. If numba has no 3.14 wheel, `sign_scores` becomes a numpy LUT version and the Python version stays.
- **A2 (Tasks 6, 11):** `merge_top_scores` drops new scores below the stream's running c-th score *before* any
  argpartition (25 variants × 29 queries = 725 streams over 5.37 B cells). Before the full simulation I report the
  full-run time projected from the `--limit` run, and if it is > 2 h I ask.
- **A3 (Task 13):** the FAISS heap cost at k = 500k is measured separately from the scan: the same search at k = 1
  gives the scan time, k = C minus that gives the heap cost. Both are reported.
- **A4 (Tasks 3, 4):** changes to `src/common` and `src/ingest` stay minimal, in commits separate from bench-40m.
  Checkpoint B lists the files touched, so the owner can review them before MS2 (20 Oct).
- **A5:** if I've been waiting on you at a checkpoint for more than an hour, I remind you that the VM is running ($0.73/h).
- **A6:** VM stop, start or resize always gets its own question, even when the SSDs are empty.

## Global Constraints

- gcloud only with `CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep`, project `earthgrep-dev`; never touch `default`.
- VM `earthgrep-bench` (us-central1-c): never create, stop, delete or resize without asking. Stop, preemption and
  delete wipe the local SSDs; a reboot from inside does not.
- Ask first: any paid resource other than `gs://earthgrep-dev-layers`, any GCS delete, pushing to `main`, merging.
- Quota is 12 vCPU in total.
- Year 2024, the 1,532 tiles that `pca_spectrum.py` selects (Natural Earth 110 m USA ∩ box S 24.4, W −125.0,
  N 49.4, E −66.9), levels l40 and l320.
- Never commit data. Commit small results only (JSON, PNG, a basis of ≤ 1 MB) under
  `experiments/bench-40m/results/`. Never store float embeddings.
- Code standards: plain functions, small modules, argparse; type hints on signatures; comments explain WHY and
  cite the README (https://developers.google.com/earth-engine/guides/aef_on_gcs_readme) where a format detail is
  used; no dead code or unused flags; no broad `except`; bounded retries only around network reads, and every
  retry is logged; fixed random seeds.
- Every run has a `run_id` (`earthgrep.runlog`) and writes `run.json` next to its outputs: params, git commit,
  basis hash, timings.
- `--limit N` runs the whole pipeline on 2–3 tiles on the Mac before every full-scale run.
- Before each commit: `ruff format --check`, `ruff check`, `pytest` all pass; for changes under `src/` also
  `make check` (ruff + ty + lock check) and `make test` (coverage floor 70 %), as in CI.
- Every reported coordinate (seed, top hit) carries a Google Maps link (`earthgrep.links`), as in tests 1–7
  (CLAUDE.md). Finished results also get a "Test 9" entry in `docs/feasibility.md`. Numbers in RESULTS.md and the README
  are copied from result files, never typed in.
- Data root (`EARTHGREP_DATA_DIR`, default `data/`, `/mnt/data` on the VM) and bucket (`--bucket`, default
  `gs://earthgrep-dev-layers`) are arguments, never hard-coded.

## Review Focus

1. **South-up tiles.** A seed's lat/lon must map to the cell under it on south-up tiles (D4). Task 7 spot-checks
   that against direct COG window reads at the seed points, not only at random cells.
2. **Seeds that fall on masked cells or outside the 1,532 tiles** must fail loudly with the seed id. A test in
   Task 5 covers it.
3. **Ties in quantised scores** (4-bit codes repeat): expected-recall formula, tested in Task 6.
4. **C larger than the number of valid cells** (the `--limit` runs, nearly empty coastal tiles): top-C returns
   everything without padding, and recall is still defined. Tested in Task 6.
5. **Preemption during a long pass** wipes the SSDs. Ingest resumes because the sidecar is written last. The
   exact and simulation passes save their result per shard, so a re-run after restoring from the bucket skips
   finished shards. Tested in Task 8.

## File structure

```
src/common/earthgrep/aef.py        modify: tile_url() maps gs:// and s3:// index paths to HTTPS; load_index(source=)
src/common/earthgrep/regions.py    modify: conus_land() shape + tiles_in_shape()
src/ingest/earthgrep_ingest/       modify: --source, --region conus-land, retrying read, executor choice from Task 4
experiments/first-tests/pca_spectrum.py   commit as is (frozen experiment, produced the PCA basis)
experiments/bench-40m/
  SPEC.md  PLAN.md  README.md (runbook)  RESULTS.md  pyproject.toml  uv.lock
  vm/setup.sh                      RAID0 + mount + packages + uv (idempotent)
  scripts/sync_to_vm.sh            tar of tracked + new files over `gcloud compute ssh`, writes GIT_COMMIT
  scripts/backup.sh  scripts/restore.sh   gcloud storage rsync between /mnt/data/layers and the bucket
  seeds/seeds-v1.json              versioned seeds + queries (small, committed)
  src/bench40m/runinfo.py          run_id + run.json (params, git commit, basis hash, timings)
  src/bench40m/seeds.py            build seeds-v1.json (existing test seeds + Overpass)
  src/bench40m/verify.py           layer totals, south-up spot-checks vs COG, zone-overlap check
  src/bench40m/topk.py             streaming top-C (ids+scores, scores-only), tie-aware recall
  src/bench40m/exact.py            one-pass exact scan for all queries: top-100k + score histograms
  src/bench40m/pca.py              basis from moments.npz, hash, energy kept (Phase D CLI)
  src/bench40m/quant.py            FAISS-compatible b-bit codec, 4-bit packing, sign bits + numba scorer
  src/bench40m/simulate.py         streaming recall simulation for all variants
  src/bench40m/firstpass.py        real layouts: FAISS IndexShards SQ4/SQ8, sign-bit kernel, RAM measured
  src/bench40m/rerank.py           valid-rank -> (tile, offset), sorted pread, exact scores, cold/warm
  src/bench40m/sweep.py            K × C sweep, latency split, batched queries
  src/bench40m/report.py           summary JSON + plots into results/
  tests/                           one test file per module
  results/                         committed summaries
docs/decisions.md                  new entries D11+ as decisions are made
```

---

## Phase A — VM and storage

### Task 1: Branch hygiene, project skeleton, VM setup

**Files:** Create `experiments/bench-40m/{SPEC.md,PLAN.md,pyproject.toml,README.md,vm/setup.sh,scripts/sync_to_vm.sh}`, `src/bench40m/__init__.py`, `tests/test_smoke.py`. Commit `experiments/first-tests/pca_spectrum.py`.

**Interfaces:** Produces `vm/setup.sh` (no arguments; mounts `/mnt/data`, owned by the login user) and
`scripts/sync_to_vm.sh [--zone us-central1-c] [--vm earthgrep-bench]` (copies `pyproject.toml`, `uv.lock`,
`.python-version`, `src/`, `experiments/bench-40m/` to `~/repo`, writes `~/repo/GIT_COMMIT` = `git rev-parse HEAD`
plus a `-dirty` suffix when the tree is dirty).

- [ ] **Step 1:** Commit `pca_spectrum.py` alone ("Add pca_spectrum.py: the run that produced out/pca_f{4,32}"). Leave `docs/proposal/` untracked.
- [ ] **Step 2:** `pyproject.toml`: name `bench40m`, `requires-python = ">=3.14,<3.15"`, deps `earthgrep-common` and
  `earthgrep-index` as editable path sources (`../../src/common`, `../../src/index`), `faiss-cpu`, `numba`,
  `matplotlib`, `requests`; dev `pytest`, `ruff` with the root's ruff config (line length 120, the same `select`).
  `uv sync` and `uv run pytest` (one trivial import test) pass on the Mac.
- [ ] **Step 3:** `vm/setup.sh`: `set -euo pipefail`; install `mdadm tmux git build-essential fio`; if `/dev/md0` is
  missing, run `mdadm --create /dev/md0 --level=0 --raid-devices=2 /dev/nvme0n1 /dev/nvme0n2`; if it has no
  filesystem, run `mkfs.ext4 -F -m 0 -E lazy_itable_init=0`; mount `noatime` at `/mnt/data`; install uv if
  missing. Running it twice changes nothing (verified by running it twice).
- [ ] **Step 4:** Sync, run setup on the VM, then `uv sync` for the workspace and for bench-40m. Measure disk speed with
  `fio` (sequential read and write with 1 MiB blocks, random read with 4 KiB blocks, iodepth 64) → `results/phaseA-fio.json`.
- [ ] **Step 5:** Commit; the README gets its "VM from zero" section.

### Task 2: Bucket

- [ ] **Step 1:** `gcloud storage buckets create gs://earthgrep-dev-layers --location=us-central1 --default-storage-class=STANDARD --uniform-bucket-level-access --public-access-prevention`.
- [ ] **Step 2:** `scripts/backup.sh` / `scripts/restore.sh` (`--data-dir`, `--bucket`, `--year`, `--levels`) use
  `gcloud storage rsync -r`. A dry run with a 1 MB test file in both directions works; then delete the test object
  (my own test object, deleted right after creating it, so I treat this as not needing to ask).
- [ ] **Step 3:** Record the Standard us-central1 storage price from the billing catalog in the README.

**Checkpoint A (message):** VM disks (`lsblk`, `df -h /mnt/data`), fio numbers, bucket created, monthly cost for 411 + 6 GB.

---

## Phase B — Ingest l40 + l320

### Task 3: Tile selection and Google source in the shared library

**Files:** Modify `src/common/earthgrep/aef.py`, `src/common/earthgrep/regions.py`; tests in `src/common/tests/test_regions.py`, `test_aef.py`.

**Interfaces — Produces:**
- `aef.tile_url(path: str) -> str`: `s3://us-west-2.opendata.source.coop/…` → `https://data.source.coop/…`,
  `gs://alphaearth_foundations/…` → `https://storage.googleapis.com/alphaearth_foundations/…`, anything else raises.
- `aef.load_index(cache_dir: Path, source: str = "sourcecoop") -> gpd.GeoDataFrame` (`"gcs"` downloads Google's
  `aef_index.parquet`).
- `regions.conus_land(cache_dir: Path) -> BaseGeometry` (Natural Earth 110 m USA, cached, ∩ the CONUS box above).
- `regions.tiles_in_shape(cache_dir: Path, year: int, shape: BaseGeometry, source: str) -> list[TileRef]`.

- [ ] **Step 1: failing tests:** `test_tile_url_maps_both_mirrors` (two exact strings, plus a `ValueError` for `http://x`);
  `test_conus_land_selects_1532_tiles_2024` (`@pytest.mark.network`, `len(...) == 1532` for both sources, with the
  same `(zone, tile_id)` sets).
- [ ] **Step 2:** implement, run tests, commit.

### Task 4: Ingest CLI additions and the executor measurement

**Files:** Modify `src/ingest/earthgrep_ingest/{__main__,run}.py`, `src/ingest/tests/test_ingest.py`.

**Interfaces:** `python -m earthgrep_ingest --year 2024 --levels 40 320 --region conus-land --source gcs --workers 24 [--limit N]`.
`ingest_tile` calls `read_level` through `read_level_retrying(url, level_m, tries=4)` (catches only
`rasterio.errors.RasterioIOError`, logs each retry with the attempt number, sleeps 5·attempt s).

- [ ] **Step 1: failing test:** `test_read_retry_logs_and_gives_up` (monkeypatched reader fails 4×: 3 retries are logged, then the error is raised).
- [ ] **Step 2:** implement; `--limit 3` on the Mac with `--source gcs` writes 6 tile-levels; run tests and commit.
- [ ] **Step 3 (VM):** on 48 tiles with 24 workers, measure threads, then processes on a different 48 tiles →
  `results/phaseB-executor.json` (tiles/min, net MB/s). Keep the faster executor; record it as decision D11.

### Task 5: Full ingest, verification, backup

**Files:** Create `src/bench40m/verify.py`, `tests/test_verify.py`.

**Interfaces — Produces:**
- `layer_totals(layer_dir: Path) -> dict` → `{"tiles", "cells", "valid", "masked"}` from the TileMeta sidecars.
- `spot_check(layer_dir: Path, n: int, seed: int, points: list[tuple[float, float]]) -> list[dict]` compares
  stored cells with a direct read of the same overview window from the COG (`overview_level` = log2(level/10) − 1).
  The cells checked are `n` random valid cells plus the cell under each given lat/lon.
- `zone_overlap(layer_dir: Path) -> dict` counts valid cells whose centre lies outside their zone's 6° band.
- `write_manifest(layer_dir: Path) -> Path` writes `{layer_dir}/manifest.json`: one row per tile (tile key, EPSG,
  zone, transform, WGS84 bounds, valid count) plus the totals. The spec asks for a mask too, but I don't store one:
  masked cells are −128 in all 64 channels (README), so the mask is the first channel of the data. Task 12 builds
  a packed in-RAM mask from it.
- CLI `python -m bench40m.verify --level 40 --spot 20 --seeds seeds/seeds-v1.json` writes `results/phaseB-verify-{run_id}.json`.

- [ ] **Step 1: failing tests** on `earthgrep.testing.make_layer` (one north-up and one south-up tile):
  `layer_totals` counts; `zone_overlap` is 0 inside the band and counts a cell shifted 1° outside.
- [ ] **Step 2:** implement, test and commit. Then run the full ingest in tmux on the VM; it logs tiles/min and MB/s.
- [ ] **Step 3: verify (must hold):** `valid == 5_373_953_730`, `masked == 1_051_719_998`, `tiles == 1532` at l40;
  l320 `valid == 84_025_002`; 20 + seed spot-checks match byte for byte. Any mismatch → systematic-debugging, no fix by hand.
- [ ] **Step 4:** run `scripts/backup.sh` (timed), then a restore of 153 tiles into `/mnt/data/restore-test` (timed),
  then delete that local copy. README gets the measured and scaled restore times.

**Checkpoint B (message):** ingest wall time, tiles/min, MB/s, executor choice, verification JSON, backup and restore times, bucket size.

---

## Phase C — Seeds and exact reference

### Task 6: Streaming top-C and tie-aware recall (TDD core)

**Files:** Create `src/bench40m/topk.py`, `tests/test_topk.py`.

**Interfaces — Produces:**
- `merge_top(ids: np.ndarray, scores: np.ndarray, new_ids: np.ndarray, new_scores: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]`
  (the best c, sorted descending, ties broken by smaller id).
- `merge_top_scores(scores: np.ndarray, new_scores: np.ndarray, c: int) -> np.ndarray` (sorted descending).
- `expected_recall(approx_at_exact: np.ndarray, approx_top: np.ndarray, k: int, c: int, n_total: int) -> float`.

```
t      = approx_top[c-1]                 # C-th largest approximate score (approx_top holds min(c_max, n_total))
n_gt   = count(approx_top > t)           # cells certainly inside the C candidates
n_eq   = count(approx_top == t)          # tied cells competing for c - n_gt slots (lower bound if the tie run
                                         #   reaches the end of approx_top: flag it)
a      = approx_at_exact[:k]
recall = (count(a > t) + count(a == t) * (c - n_gt) / n_eq) / k
if c >= n_total: recall = 1
```

- [ ] **Step 1: failing tests:**
  - `test_merge_top_matches_argsort` (1e5 random scores in 37 chunks, c = 1000 equals a full argsort);
  - `test_merge_top_c_larger_than_n` (n = 50, c = 100 → 50 items);
  - `test_expected_recall_equals_bruteforce_without_ties` (random floats; equals |exact top-k ∩ approx top-c| / k);
  - `test_expected_recall_with_ties` (scores in {0, 1}, analytic value);
  - `test_expected_recall_c_ge_n_is_one`.
- [ ] **Step 2:** implement, run tests, commit.

### Task 7: Seeds file

**Files:** Create `src/bench40m/seeds.py`, `tests/test_seeds.py`, `seeds/seeds-v1.json`.

**Interfaces — Produces:** the seeds-v1 JSON schema
`{"version": 1, "created": iso, "seeds": [{"seed_id", "concept", "rarity": "rare"|"common", "lat", "lon", "source", "osm": "way/123"|null}], "queries": [{"query_id", "concept", "rarity", "kind": "cell"|"mean", "seed_ids": [...]}]}`;
`load_seeds(path: Path) -> dict`; `query_vectors(seeds: dict, layer: LayerView) -> tuple[list[str], np.ndarray]`
(unit float32 (nq, 64); a mean query is the normalised mean of its seed cells; raises naming the seed when a seed
is masked or outside the layer).

- Concepts and sources: `solar_farm` (rare): the 8 `SEEDS` of `experiments/first-tests/test4_seed_search.py`;
  `airport` (rare), `data_center` (rare), `quarry` (rare), `greenhouse` (rare), `cropland` (common), `forest`
  (common), `suburb` (common) come from Overpass (`aeroway=aerodrome` + `iata`; `telecom=data_center` or
  `building=data_center`; `landuse=quarry`; `landuse=greenhouse_horticulture`; `landuse=farmland`; `landuse=forest`;
  `landuse=residential`). For each concept I take 5 polygons, the largest ones in 5 fixed state boxes, each at least
  2 ha (1 ha for data centres), and use their `representative_point` (always inside the polygon). Overpass is
  queried once per concept and box, with bounded retries; responses are cached under `cache_dir`.
- Queries: for each concept, 1 mean query over all its seeds and 2 single-cell queries (the first two seeds), so
  8 × 3 = 24 queries; plus a leave-one-out mean for each rare concept (5) → 29 queries.

- [ ] **Step 1: failing tests:** `test_query_vectors_mean_is_unit`; `test_masked_seed_raises_with_seed_id`;
  `test_seed_outside_layer_raises` (synthetic layer).
- [ ] **Step 2:** implement and build `seeds-v1.json` on the Mac (Overpass). A subagent may do this while the ingest runs.
- [ ] **Step 3:** the verify spot-check (Task 5) also covers every seed point. Commit.

### Task 8: Exact reference pass

**Files:** Create `src/bench40m/exact.py`, `src/bench40m/runinfo.py`, `tests/test_exact.py`, `tests/test_runinfo.py`.

**Interfaces — Produces:**
- `runinfo.start(params: dict, out_root: Path, component: str) -> tuple[str, Path]` writes
  `{out_root}/runs/{run_id}/run.json` with params, git commit (from `GIT_COMMIT` or `git rev-parse`), host and
  start time. `runinfo.finish(run_dir: Path, timings: dict, **extra) -> None` adds the timings.
- `exact_scan(layer: LayerView, q: np.ndarray, top_n: int, bins: np.ndarray, workers: int, shard_dir: Path) -> dict`
  → `{"ids": (nq, top_n) int64 internal ids, "scores": (nq, top_n) float32 sorted descending, "hist": (nq, len(bins)-1) int64, "n_valid": int}`.
  Workers are threads over contiguous tile shards; each shard is saved to `shard_dir/{i}.npz` and skipped if present.
- CLI `python -m bench40m.exact --seeds seeds/seeds-v1.json --year 2024 --level 40 --top-n 100000 --workers 12 [--limit N]`
  → `{data_dir}/runs/{run_id}/exact.npz` + `run.json` (read GB/s, wall time).

- [ ] **Step 1: failing tests:** `test_dequantise_rows_matches_readme_and_lut` (all 255 non-masked int8 values);
  `test_exact_scan_matches_bruteforce` (synthetic layer, 3 queries, top_n = 500, ids and scores match an argsort
  over all valid cells; masked cells never appear); `test_exact_scan_resumes_from_shards`;
  `test_runinfo_writes_commit_and_params`.
- [ ] **Step 2:** implement, `--limit 3` on the Mac, commit, sync, full run on the VM in tmux. Expected cost: about 411 GB / measured
  fio GB/s plus compute. The result file is the reference for every recall number.
- [ ] **Step 3:** commit `results/phaseC-exact-{run_id}.json` (per-query score at ranks 1/100/1k/10k/100k, histogram
  summary, timings).

---

## Phase D — Does PCA keep the rare targets? (STOP after this)

### Task 9: Basis and energy kept

**Files:** Create `src/bench40m/pca.py`, `tests/test_pca.py`; commit `results/pca_basis_l40_2024.npz` (64×64 float64 + eigenvalues, 33 KB).

**Interfaces — Produces:**
- `load_basis(moments: Path) -> tuple[np.ndarray, np.ndarray]`: eigenvectors of the uncentered M = s2/n, as
  columns sorted by descending eigenvalue. Sign fixed so each column's largest-|·| entry is positive, which makes
  the hash deterministic.
- `basis_hash(basis: np.ndarray) -> str`: sha256 of the C-order float64 bytes, first 16 hex digits.
- `energy_kept(x: np.ndarray, basis: np.ndarray, ks: list[int]) -> np.ndarray`: (n, len(ks)) fractions ‖Bₖᵀx‖²/‖x‖².
- CLI `python -m bench40m.pca --moments ../first-tests/out/pca_f4/moments.npz --seeds seeds/seeds-v1.json --ks 8 16 24 32 48`
  → `results/phaseD-{run_id}.json`: per concept, the median and min kept fraction over its seed cells and over its
  exact top-100 cells, next to the US average Σλ₁..ₖ/Σλ.

- [ ] **Step 1: failing tests:** `test_basis_orthonormal_and_sorted`; `test_energy_kept_full_basis_is_one`;
  `test_us_average_matches_spectrum` (k = 16/24/32/48 → 0.8188/0.9061/0.9522/0.9901 from
  `out/pca_f4/spectrum.json`, tolerance 1e-4); `test_basis_hash_stable`.
- [ ] **Step 2:** implement, run, commit the JSON and the basis.

**Checkpoint D: STOP.** Table of kept fractions per concept vs US average; wait for your go before Phase E.

---

## Phase E — Compressed first pass + exact re-rank

### Task 10: Codec (TDD core)

**Files:** Create `src/bench40m/quant.py`, `tests/test_quant.py`.

**Interfaces — Produces:**
- `fit_ranges(sample: np.ndarray, q: float = 0.001) -> tuple[np.ndarray, np.ndarray]` gives the per-component
  (lo, hi) at quantiles q and 1−q. The sample is 10 M valid cells drawn with seed 0, the same for every variant.
- `encode(y: np.ndarray, lo: np.ndarray, hi: np.ndarray, bits: int) -> np.ndarray` (uint8 codes; FAISS rule: `floor(clip((y−lo)/(hi−lo), 0, 1)·(2^b−1))`).
- `decode(codes: np.ndarray, lo: np.ndarray, hi: np.ndarray, bits: int) -> np.ndarray` (`lo + (code+0.5)/(2^b−1)·(hi−lo)`).
- `pack4(codes: np.ndarray) -> np.ndarray`, `unpack4(packed: np.ndarray, d: int) -> np.ndarray` (FAISS nibble order: even component in the low nibble).
- `pack_signs(x: np.ndarray) -> np.ndarray` ((n, 8) uint8, bit j of byte i = x[:, 8i+j] > 0) and
  `sign_scores(packed: np.ndarray, q: np.ndarray) -> np.ndarray` (numba, 8 per-byte LUTs of 256 floats each).

- [ ] **Step 1: failing tests:** `test_encode_decode_error_bound` (|y − decode(encode(y))| ≤ (hi−lo)/(2^b−1) inside the range);
  `test_codes_match_faiss_sq` (QT_4bit, QT_6bit, QT_8bit with `sq.trained` set from (lo, hi−lo) give identical codes and
  reconstructions); `test_pack4_roundtrip` (odd and even d); `test_sign_scores_match_dense` (equals q·sign(x)).
- [ ] **Step 2:** implement, run tests, commit.

### Task 11: Recall simulation pass

**Files:** Create `src/bench40m/simulate.py`, `tests/test_simulate.py`.

**Interfaces:** Consumes `exact.npz`, the basis and `quant.*`. Variants: `pca{k}-b{b}` for k ∈ {16, 24, 32, 48},
b ∈ {4, 5, 6, 8}; `pca{k}-float` (separates PCA loss from quantisation loss); `raw64-b{b}` for b ∈ {4, 5, 6, 8}
(original basis); `sign64`. That is 25 variants. Per (variant, query) it writes the top-500,000 approximate scores
and the approximate scores of the exact top-100k cells. CLI
`python -m bench40m.simulate --exact-run RUN_ID --basis results/pca_basis_l40_2024.npz --workers 12 [--limit N]`
→ `runs/{run_id}/sim.npz` + `recall.json` (expected recall for K ∈ {100, 1k, 10k} × y ∈ {1, 2, 5, 10, 20, 50}).
It resumes per shard like `exact`.

- [ ] **Step 1: failing test:** `test_simulation_recall_matches_explicit_search` (synthetic layer: for 3 variants,
  the recall from thresholds equals recall from an explicit decode → score → argsort → re-rank). Then
  `test_simulation_resumes_from_shards`.
- [ ] **Step 2:** implement, `--limit 3` on the Mac (time per tile → projected full-run time in the message), commit, full run on the VM.

### Task 12: Real first-pass layouts and re-rank

**Files:** Create `src/bench40m/firstpass.py`, `src/bench40m/rerank.py`, `tests/test_firstpass.py`, `tests/test_rerank.py`.

**Interfaces — Produces:**
- `valid_index(layer: LayerView) -> dict` → `{"tile_start": (T+1,) int64 cumulative valid counts, "row_start": (T, H+1) int32, "masks": (T, H, W/8) uint8 packed}` (≈ 0.8 GB at l40).
- `rank_to_cell(vi: dict, ranks: np.ndarray) -> tuple[np.ndarray, np.ndarray]` → (tile_no, row-major offset).
- `build_sq(layer: LayerView, basis: np.ndarray | None, k: int, bits: int, lo: np.ndarray, hi: np.ndarray, shards: int, tile_limit: int | None) -> faiss.IndexShards`
  (`basis=None` means the raw 64-d basis), and `build_sign(...)` for the packed sign codes plus the numba scan with running top-C.
- `search(index, q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]` (global valid ranks, approximate scores).
- `rerank(layer: LayerView, tile_no: np.ndarray, offset: np.ndarray, q: np.ndarray, k: int, threads: int, cold: bool) -> tuple[np.ndarray, np.ndarray, dict]`
  reads with `os.pread` from the `.npy` data offset (`np.lib.format` header length), sorted by (tile, offset).
  Reads in the same 4 KiB page are merged. Returns internal ids, exact scores and a timing/IO dict.

- [ ] **Step 1: failing tests:** `test_rank_to_cell_roundtrip` (synthetic layer, every valid cell);
  `test_rerank_equals_bruteforce` (candidates = all valid cells → identical to `exact_scan` top-k);
  `test_faiss_shards_recall_equals_simulation` (synthetic: FAISS SQ4 search + re-rank recall == simulated expected
  recall within 1/K). Then implement, run tests, commit.

### Task 13: Sweep, batched queries, report

**Files:** Create `src/bench40m/sweep.py`, `src/bench40m/report.py`, `tests/test_report.py`, `RESULTS.md`.

**Interfaces:** CLI `python -m bench40m.sweep --variant pca16-b4 --exact-run RUN --basis ... [--tile-limit N for the scaled variants]`.
For each query it runs one first-pass search at C = 500,000, re-ranks prefixes for every C = y·K, and times the
first pass separately at C ∈ {1k, 10k, 100k, 500k}. It also runs one batched search over all 29 queries at
C = 10k and reports time per query. Writes `runs/{run_id}/sweep.json`: RSS before and after the build (VmRSS),
build time, recall per (K, C) from real search (cross-check against the simulation), and per query the first-pass
time, the re-rank I/O (cold and warm) and the total, summarised as median and p90 over the queries, overall and
for rare and common queries separately. `report.py` reads sim + sweep JSONs →
`results/phaseE-summary-{run_id}.json`, `results/recall_vs_C.png` (one panel per K, one line per variant, rare and
common as separate line styles), `results/recall_vs_latency.png`; RESULTS.md tables are generated from the summary
JSON (a script prints the markdown; nothing typed in by hand).

- [ ] **Step 1: failing test:** `test_summary_table_from_json` (fixture JSON → expected markdown rows).
- [ ] **Step 2:** implement, `--limit 3` on the Mac, commit, run on the VM: in-RAM variants `sign64, pca16-b4, pca16-b8,
  pca24-b4, pca32-b4`; scaled variants `pca24-b8, pca32-b8, pca48-b4, pca48-b8, raw64-b4, raw64-b8` with `--tile-limit 383`.
- [ ] **Step 3:** code review (requesting-code-review) over Phase C–E diffs, push the branch.

**Checkpoint E (message):** summary table, the two plots, RAM per variant, simulation vs real cross-check.

---

## Phase F — clustering index (addendum, 15 Oct 2026; the user's go of 15 Oct: execute without waiting)

**Goal:** compare a clustered first pass against Phase E's brute-force pass on the same queries, C values and
re-rank. Cluster all cells by embedding (ignoring geography), score the query against the cluster centres, scan
only the closest clusters, then re-rank exactly.

**Why not FAISS IndexIVFScalarQuantizer:** FAISS's inverted lists store an 8-byte id for every vector in RAM, which
is 43 GB at 5.37 B cells, and the spec rules out per-cell ids in RAM. So codes are stored in cluster order, with the
cluster offsets. A cell's valid-cell rank lives in a cluster-ordered int64 file on the SSD, read only for the final
C candidates. A numba scanner scores 4-bit PCA codes through per-query lookup tables (or sign bits, as in E). That
is the one place a custom kernel is needed.

**Projected cost [calc, checked by measurement first]:** brute-force assignment of 5.37 B cells to k = 16,384
centroids is about 11 PFLOP, roughly 5 h at an assumed ~0.6 TFLOPS, so assignment goes through an HNSW index over
the centroids. Its speed is measured on 10 M cells before any full run. A k runs in full only if its projected
assignment is under 2 h; otherwise it is reported as [calc]. Training uses a sample of 20 M cells and 10 k-means
iterations; for k >= 65,536 each iteration assigns through HNSW too.

### Task F1: Centroids
**Files:** `src/bench40m/clusters.py`, `tests/test_clusters.py`.
- `train_centroids(x: np.ndarray, k: int, niter: int, seed: int, hnsw: bool) -> np.ndarray`: spherical k-means
  (inner product, unit centroids); FAISS Clustering, with an HNSW assignment index when `hnsw`.
- `assign(centroids: np.ndarray, x: np.ndarray, n_nearest: int, ef_search: int) -> tuple[np.ndarray, np.ndarray]`:
  (ids, scores) of the n nearest centroids through IndexHNSWFlat (M = 32).
- Tests: k-means recovers well-separated synthetic clusters; HNSW assignment agrees with brute force on >= 99 % of
  points at the chosen efSearch; ties and empty clusters handled.
- CLI `python -m bench40m.clusters train --k 4096 16384 65536 262144 --sample 20000000` writes
  `runs/{run_id}/centroids-k{k}.npy` and timings. The agreement of HNSW with brute-force assignment on 100k sampled
  cells is reported per k.

### Task F2: Assign all cells, cluster-ordered layout
- CLI `python -m bench40m.clusters assign --centroids RUN --k K`: one pass over the layer, top-2 centroids per valid
  cell. It writes `work/clusters-k{K}/{top1,top2}.int32` (rank order), then the cluster-ordered permutation
  `order-1.int64` (variant a) and `order-2.int64` (variant b: each cell under both of its clusters), the offsets, and
  the size distribution (min / median / p99 / max, share of cells in the largest 1 % of clusters).
- Measured: assignment time (cells/s), HNSW agreement on a sample, disk bytes.
- Test: on a synthetic layer, the permutation lists every valid rank exactly once (a) or twice (b), and the offsets
  delimit clusters.

### Task F3: Probing scanner, radius bound, IVF sweep
**Files:** `src/bench40m/ivf.py`, `tests/test_ivf.py`.
- `build_ivf(layer, assignment, variant, ranges, basis) -> dict`: codes of the best Phase E variant(s) in cluster
  order (in RAM), decoded-space centroid and radius per cluster for the bound.
- `ivf_search(ivf, q, nprobe, c) -> tuple[ranks, scores, info]`: centroid scores -> top-nprobe clusters -> numba
  scan with a running top-c -> cluster positions -> ranks (pread of `order-*.int64`) -> dedupe (variant b).
- `ivf_search_bounded(ivf, q, c)`, variant c: clusters in descending upper bound q'.mu_c + |q'| r_c (decoded space).
  It stops when the next bound is below the current c-th approximate score.
  - **Lossless test:** its top-c equals a full scan of all clusters' codes, i.e. the brute-force variant's top-c.
- Tests: nprobe = all clusters gives the brute-force top-c; variant b never returns a rank twice; the bounded search
  is lossless on synthetic data; the scanner's scores equal `approx_scores` for the same codes.
- Sweep CLI: for each k and variant, nprobe in {1, 2, 4, ..., until >= 30 % of cells are scanned}.
  - **Metrics:** recall@K (confirmed rare / confirmed common / all), share of cells scanned, latency split (centroids,
    scan, id lookup, map, re-rank cold and warm), RAM (codes + centroids + offsets) and SSD bytes.
  - **Comparison:** against Phase E brute force at the same C = y*K.
  - **Timing:** runs on an idle machine.

### Task F4: Land-type map, results, decision
- For k = 4096: per cluster, the centroid, its size, and 3 example cells (random members, fixed seed) with lat/lon
  and Google Maps links → `results/phaseF-landtypes-k4096.json`.
- RESULTS.md Phase F section (generated from result files) and a `docs/decisions.md` entry for the best index
  configuration and why.

**Order:** F1 training and the E simulation run in parallel (both batch jobs). F2 assignments start when the
simulation is done. Phase E latency sweeps and F sweeps never overlap a batch job.


## End of run

- `docs/feasibility.md` gets a "Test 9" entry and `docs/decisions.md` gets the D11+ entries, both generated from or citing the result files.
- `finishing-a-development-branch`: push `bench/vector-search-40m`, no merge, no PR unless asked.
- Final message: commits on the branch, bucket contents (`gcloud storage du -s`), and whether the VM is
  still running and what it costs per hour. I don't stop it myself.

## Cost and time estimate [calc]

| step | VM time |
|---|---|
| A setup + fio | 0.3 h |
| B ingest (≈ 20 min measured for reading l40 in the PCA run, plus 411 GB of writes) + backup + restore test | 1–1.5 h |
| C exact pass (≈ 411 GB at ~1.3 GB/s ≈ 5–6 min, plus compute) | 0.3 h |
| E simulation (25 variants × 29 queries) | 1–1.5 h |
| E builds + sweeps (10 variants) | 2–3 h |
| development and idle time between steps | 1–2 h |
| **total** | **6–9 h ≈ $4.5–6.5 at $0.73/h**, plus the bucket ≈ $8.4/month |
