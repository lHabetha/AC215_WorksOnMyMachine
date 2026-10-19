# bench-40m — compressed first pass + exact re-rank over the 40 m CONUS layer

Benchmark of how well PCA-k × b-bit codes (and sign bits) plus an exact int8 re-rank reproduce exact top-K search
over every valid 40 m cell of the contiguous US, 2024 (1,532 AEF tiles). Plan: [PLAN.md](PLAN.md); spec as given:
[SPEC.md](SPEC.md); numbers go to RESULTS.md (every number cites its `run_id` and result file).

This is a runbook: everything below rebuilds the benchmark from nothing. All gcloud commands use the separate
`earthgrep` configuration (`export CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep`); never the `default` one.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).

## 1. VM from zero

The VM `earthgrep-bench` (created in the Console) is: machine type `n2-custom-12-131072-ext` (12 vCPU, 128 GiB),
zone us-central1-c, provisioning model SPOT with termination action STOP, Debian 12 on a 50 GB boot disk, two
375 GB local NVMe SSDs, and the Storage **read-write** access scope (needed to write the backup bucket; scopes can
only be changed while the VM is stopped). Local SSDs are wiped by a stop, a spot preemption or a delete, not by an
in-guest reboot (tested: after `sudo systemctl reboot` the array came back as /dev/md127 with its data and
`vm/setup.sh` re-mounted it).

```bash
# from the repo root on the Mac
experiments/bench-40m/scripts/sync_to_vm.sh            # code -> ~/repo on the VM, commit -> ~/repo/GIT_COMMIT
gcloud compute ssh earthgrep-bench --zone=us-central1-c
bash ~/repo/experiments/bench-40m/vm/setup.sh          # RAID0 of both SSDs at /mnt/data, packages, uv (idempotent)
source ~/.local/bin/env                                # uv on PATH in this shell
cd ~/repo && uv sync --all-packages --frozen           # workspace (ingest)
cd experiments/bench-40m && uv sync --frozen && uv run pytest -q
```

Run everything long-lived inside `tmux` (`tmux new -s NAME`, detach `Ctrl-b d`, `tmux attach -t NAME`).

Disk speed of the RAID, measured with fio: [results/phaseA-fio.json](results/phaseA-fio.json).

**On a Mac whose `~/Documents` syncs to iCloud:** iCloud marks files inside a `.venv` folder hidden a few minutes
after they are written, and Python ≥ 3.13 skips hidden `.pth` files, so editable installs stop importing
(`ModuleNotFoundError: earthgrep`). Keep the venv outside iCloud and link it:
`mkdir -p ~/.local/venvs/bench40m && ln -s ~/.local/venvs/bench40m .venv && uv sync`.

## 2. Bucket (backup of layers and runs)

`gs://earthgrep-dev-layers`: us-central1, Standard, uniform bucket-level access, public access prevention, Google's
default 7-day soft delete (deleted or overwritten objects stay billable for 7 days).

```bash
gcloud storage buckets create gs://earthgrep-dev-layers --location=us-central1 --default-storage-class=STANDARD \
  --uniform-bucket-level-access --public-access-prevention
```

Price: Standard storage, US regional, $0.020 per GiB-month (Cloud Billing catalog SKU "Standard Storage US
Regional", 14 Oct 2026). Egress to a VM in us-central1 is free.

On the VM (both scripts refuse to run elsewhere; gcloud runs as the VM's service account):

```bash
S=~/repo/experiments/bench-40m/scripts
$S/backup.sh  [--data-dir /mnt/data] [--bucket gs://earthgrep-dev-layers] [--year 2024] [--levels "40 320"]
$S/restore.sh [--data-dir /mnt/data] [--bucket gs://earthgrep-dev-layers] [--year 2024] [--levels "40 320"] [--utm-zone 14N]
```

Both copy `.npy` files first and `.json` sidecars in a second pass, and skip `*.tmp`, so an interrupted copy never
leaves a sidecar (which marks a tile complete) without its data. `backup.sh` also copies `runs/`; `restore.sh`
restores it unless `--utm-zone` is given.

Measured 14 Oct 2026 ([results/phaseB-backup-restore.json](results/phaseB-backup-restore.json)): the backup of
l40 (411 GB) and l320 (6.4 GB) took 311 s; restoring one UTM zone (11N, 165 tiles, 44.3 GB) took 34 s
(1.3 GB/s), so a full l40 restore takes about 316 s **[calc]**. The bucket then holds 417.7 GB = 389 GiB ≈ $7.78/month.

## 3. After a stop or a spot preemption

The VM keeps its boot disk but the local SSDs come back blank. Starting the VM again is a decision for the owner
(it costs money); then, from the repo root on the Mac:

```bash
experiments/bench-40m/scripts/sync_to_vm.sh
gcloud compute ssh earthgrep-bench --zone=us-central1-c
bash ~/repo/experiments/bench-40m/vm/setup.sh && source ~/.local/bin/env
~/repo/experiments/bench-40m/scripts/restore.sh        # layers + runs from the bucket
cd ~/repo && uv sync --all-packages --frozen && cd experiments/bench-40m && uv sync --frozen
```

## 4. Ingest (Phase B)

```bash
cd ~/repo && EARTHGREP_DATA_DIR=/mnt/data uv run python -m earthgrep_ingest --year 2024 --levels 40 320 \
  --region conus-land --source gcs --workers 48            # resumable; ~11 min for all 1,532 tiles
cd experiments/bench-40m && uv run python -m bench40m.verify --data-dir /mnt/data --level 40 --spot 20
```

Measured: [results/phaseB-ingest-20261014T195912Z-9a4ae759.json](results/phaseB-ingest-20261014T195912Z-9a4ae759.json),
[results/phaseB-executor.json](results/phaseB-executor.json), verification in `results/phaseB-verify-*.json`
(decisions D13, D14 in `docs/decisions.md`).

## 5. c4d machine (`earthgrep-bench-c4d`): all timing experiments run here

Created by the owner in the Console: `c4d-highmem-64-lssd` (AMD EPYC 9B45 / Zen 5, 64 vCPU, MemTotal
519,906,664 kB = 495.8 GiB, 6 local NVMe SSDs of 402,653,184,000 B = 375 GiB; [results/phaseA-machine-c4d-highmem-64-lssd.json](results/phaseA-machine-c4d-highmem-64-lssd.json)), zone **us-central1-b**, SPOT, termination action STOP (local SSDs discarded), full API
scope, Debian 12. Every run on it records `"machine": "c4d-highmem-64-lssd"` in its run.json (`runinfo.machine`).

### 5.1 Setup

```bash
# from the repo root on the Mac
experiments/bench-40m/scripts/sync_to_vm.sh --vm earthgrep-bench-c4d --zone us-central1-b
gcloud compute ssh earthgrep-bench-c4d --zone=us-central1-b
bash ~/repo/experiments/bench-40m/vm/setup.sh          # RAID0 over all 6 SSDs: 2,376,037,781,504 B usable
source ~/.local/bin/env && cd ~/repo && uv sync --all-packages --frozen
cd experiments/bench-40m && uv sync --frozen && uv run pytest -q
bash vm/fio.sh > results/phaseA-fio-c4d-highmem-64-lssd.json   # optional: disk speed, labelled
```

faiss-cpu 1.15.1 dispatches to its AVX512_VPOPCNT kernels here; numba targets `znver5` ([results/phaseA-machine-c4d-highmem-64-lssd.json](results/phaseA-machine-c4d-highmem-64-lssd.json)). OpenBLAS on
Zen 5 sums float32 dot products in a chunk-size-dependent order: `test_simulate.py::test_extra_eq_counts_ties_beyond_c_max`
failed on the VM by up to 1.2e-6 (1 ULP) between a 500-row chunk and a full matrix, and was made order-independent. The simulation is consistent within a run (stream and exact-hit scores come from the same matmul), but an
exact tie of two 4-bit/sign codes in chunks of different sizes can become a 1-ULP ordering there.

Disk ([results/phaseA-fio-c4d-highmem-64-lssd.json](results/phaseA-fio-c4d-highmem-64-lssd.json), iodepth 64,
fully written 64 GB file):

| | c4d (6 SSDs) | earthgrep-bench (2 SSDs, [phaseA-fio.json](results/phaseA-fio.json)) |
|---|---|---|
| sequential read 1 MiB | 4,090.0 MB/s | 1,477.9 MB/s |
| sequential write 1 MiB | 2,107.7 MB/s | 821.5 MB/s |
| random read 4 KiB, 8 jobs | 997,431 IOPS, p50 122.4 µs | 359,964 IOPS, p50 987.1 µs |
| random read 4 KiB, 32 jobs | 997,982 IOPS, p50 325.6 µs | |

Sequential and random reads both stop at ~4.09 GB/s, and 32 jobs add nothing to 8: that looks like a per-VM
throughput limit, not the disks **[verify]**.

### 5.2 Long jobs

`scripts/bg.sh NAME -- COMMAND...` runs a job in tmux session NAME with its log in `~/bg/NAME.log` and its exit code
in `~/bg/NAME.exit` (written when the command ends, also on failure). From the Mac,
`scripts/watch_bg.sh NAME` waits and ends with FINISHED, FAILED (exit code), DIED (session gone without an exit
code) or UNREACHABLE (with the VM status: TERMINATED means a spot preemption). Never watch only for a result file.
Never edit `watch_bg.sh` while a watcher runs (bash reads scripts as it goes).

### 5.3 Restore l40 + l320 + runs

```bash
experiments/bench-40m/scripts/bg.sh restore -- experiments/bench-40m/scripts/restore.sh   # from ~/repo
experiments/bench-40m/scripts/restore.sh --levels "" --runs-prefix runs-c4d-highmem-64-lssd # this machine's runs
```

Measured ([results/phaseB-restore-c4d-highmem-64-lssd.json](results/phaseB-restore-c4d-highmem-64-lssd.json)):
185 s wall for l40 (169 s, 2.43 GB/s), l320 (8 s) and runs/; the valid cells counted from the restored bytes match
every tile's sidecar (l40 5,373,953,730; l320 84,025,002).

**Bucket rules on this machine.** `backup.sh` with its default `runs` prefix would re-upload the other machine's
restored runs (new object generations of objects that are not ours). Here, runs are backed up only with
`backup.sh --levels "" --runs-prefix runs-c4d-highmem-64-lssd`, which skips every run id already under `runs/`.
Layers get new prefixes only (`layers/2024/l20/`), and l20 is **not** backed up (see 5.4).

### 5.4 l20 ingest (1/2 overview, 4096² cells per tile)

```bash
cd ~/repo/experiments/bench-40m
scripts/bg.sh ingest-l20 -- uv run python -m bench40m.sysmon --out /mnt/data/tune-l20/ingest-full-w96.json -- \
  env EARTHGREP_DATA_DIR=/mnt/data uv run --project ~/repo python -m earthgrep_ingest --year 2024 --levels 20 \
  --region conus-land --source gcs --workers 96
scripts/bg.sh moments-l20 -- env EARTHGREP_DATA_DIR=/mnt/data uv run python -m bench40m.moments --level 20 \
  --workers 12 --follow-exit-file ~/bg/ingest-l20.exit       # PCA moments next to the ingest (5.5)
```

Executor and workers ([results/phaseB-l20-ingest-c4d-highmem-64-lssd.json](results/phaseB-l20-ingest-c4d-highmem-64-lssd.json);
D13 re-measured; successive tile slices, finished tiles skipped):

| executor | workers | GDAL_NUM_THREADS | tiles | job s | tiles/min | net MB/s | busy cores of 64 |
|---|---|---|---|---|---|---|---|
| threads | 24 | – | 48 | 56.3 | 51.2 | 420.5 | 3.53 |
| threads | 48 | – | 96 | 99.2 | 58.1 | 644.1 | 5.83 |
| threads | 96 | – | 192 | 162.7 | 70.8 | 936.3 | 8.03 |
| threads | 24 | 8 | 48 | 63.4 | 45.4 | 407.7 | 3.52 |
| threads | 48 | 4 | 96 | 105.6 | 54.5 | 613.5 | 5.57 |
| threads, full run | 96 | – | 1,052 | 842.0 | 75.0 | 1,026.1 | 16.91 (incl. moments) |

0 failures and 0 logged read retries. The ingest is neither CPU-bound (≤ 17 of 64 cores) nor network-bound: plain
curl range reads of the same bucket scale linearly to 64 streams at ~43 MB/s each, 2.8 GB/s in total
([results/phaseB-l20-nettest-c4d-highmem-64-lssd.json](results/phaseB-l20-nettest-c4d-highmem-64-lssd.json),
`scripts/nettest.sh`), while one GDAL tile read gets 420.5 / 24 ≈ 18 MB/s at 24 workers and 936.3 / 96 ≈ 10 MB/s
at 96 **[calc]**. GDAL reads a tile's 1,024 blocks (16 per band × 64 bands, band-interleaved; [results/phaseA-machine-c4d-highmem-64-lssd.json](results/phaseA-machine-c4d-highmem-64-lssd.json)) one
request at a time; `GDAL_NUM_THREADS` does not parallelise that path. More threads help sub-linearly, and a process
pool would not change a latency-bound read, so no process variant was built (as in D13). A faster ingest would need
parallel block reads inside `earthgrep.aef.read_level` (shared code; owner's decision).

Re-ingest of all 1,532 tiles at the full run's rate: 1,226 s ≈ 20 min **[calc]**. l20 is 1,644,974,452,873 bytes
on disk ([results/phaseA-machine-c4d-highmem-64-lssd.json](results/phaseA-machine-c4d-highmem-64-lssd.json), incl. `manifest.json`) = 1,532 GiB, so a bucket copy would cost about $30.6/month **[calc]** at
$0.020/GiB-month; it is not backed up: re-ingest after a preemption instead.

Totals (sidecars): 1,532 tiles, 25,702,694,912 cells (exactly 4 × l40), 21,494,772,133 valid (3.9998 × l40),
4,207,922,779 masked (4.0010 × l40): mask edges differ between overview levels.

### 5.5 l20 PCA spectrum and verification

`bench40m.moments` accumulates n, Σx and Σxxᵀ of every valid l20 cell exactly (integers, see its docstring) next to
the ingest; each tile's count must equal its sidecar, so the valid total is checked from the data. The result stays
in `runs/{run_id}/`; it became [results/pca_moments_l20_2024.npz](results/pca_moments_l20_2024.npz) by copying it
to the Mac, and [results/pca_basis_l20_2024.npz](results/pca_basis_l20_2024.npz) was written once from it there
(`pca.basis_for`; never let a VM write a basis file: `sync_to_vm.sh` replaces `results/` on the VM, and another
BLAS gives other bytes and another hash).

Spectrum ([results/pca-spectrum-l20-20261015T042554Z-2a96477f.json](results/pca-spectrum-l20-20261015T042554Z-2a96477f.json),
1,532 tiles, 21,494,772,133 valid cells, 1878.2 s next to the ingest): k for a
share of the squared norm (uncentered, what dot-product search sees) or of the variance (centered):

| share | uncentered l20 | uncentered l40 | centered l20 | centered l40 |
|---|---|---|---|---|
| 80% | 15 | 15 | 18 | 17 |
| 90% | 24 | 24 | 26 | 26 |
| 95% | 32 | 32 | 34 | 34 |
| 99% | 49 | 48 | 50 | 50 |

Share of l20's squared norm kept by the first k components of l20's own basis and of the l40 basis:

| k | own (l20) basis | l40 basis |
|---|---|---|
| 8 | 0.6557 | 0.65568 |
| 16 | 0.81516 | 0.81511 |
| 24 | 0.9036 | 0.90353 |
| 32 | 0.95064 | 0.95052 |
| 48 | 0.98967 | 0.9896 |

So the l40 basis serves l20 as well as its own (default `--basis-level 40`).

Verification ([results/phaseB-verify-l20-20261015T044112Z-d2c8e820.json](results/phaseB-verify-l20-20261015T044112Z-d2c8e820.json)):
totals as in 5.4; 20 random valid cells and the cells under all 43 seeds-v2 points are byte-identical to direct
reads of the COGs' 1/2 overview, at the same (row, col) (south-up tiles); `spot_check_all_match` = true.
Zone overlap (D14) at l20: 6,971,243 valid cells outside their zone's band in 414 tiles,
up to 97.7 m beyond the edge (median 43.2 m); 1988 of
2000 sampled are duplicated in the correct zone's tile (cosine median 0.9961).
`verify` took 299.2 s for the COG reads and 761.5 s for the overlap (one core).

### 5.6 Running each phase at l20 or l40

Every CLI takes `--level` (default 40) and, where codes are built, `--basis-level` (default 40: the l40 PCA basis,
`results/pca_basis_l40_2024.npz`; `--basis-level 20` needs `results/pca_{moments,basis}_l20_2024.npz`, see 5.5).
Runs check their inputs: an exact, simulation or training run passed in must record the same level, and the
simulation run also the same basis hash (`runinfo.check_run`; l20 and l40 have the same tile ids, so the tile check
alone cannot tell them apart). Work directories carry the level: `work/clusters-l{level}-k{k}`,
`work/valid-index-l{level}.npz`, `work/sim-{exact_run}-{basis_hash[:8]}`, `work/moments-l{level}-{year}`.

```bash
cd ~/repo/experiments/bench-40m; export EARTHGREP_DATA_DIR=/mnt/data; L=20   # or 40
scripts/smoke.sh --level $L                 # exact, simulate --project, sweep, clusters, fsweep on 3 seed tiles
python -m bench40m.exact --seeds seeds/seeds-v2.json --level $L --workers 64                      # Phase C
python -m bench40m.pca --seeds seeds/seeds-v2.json --exact-run EX --level $L [--basis-level 20]  # Phase D
python -m bench40m.simulate --exact-run EX --level $L --workers 64 --project 2   # projected time first (A2)
python -m bench40m.simulate --exact-run EX --level $L --workers 64 [--basis-level 20]            # Phase E sim
python -m bench40m.sweep --variant pca32-b4 --exact-run EX --sim-run SIM --level $L [--basis-level 20]  # E timing
python -m bench40m.clusters train --k 4096 16384 65536 262144 --level $L                          # Phase F1
python -m bench40m.clusters assign --train-run TR --k 16384 --ef-search 64 --level $L             # Phase F2
python -m bench40m.fsweep --k 16384 --train-run TR --variant pca32-b4 --m 1 --exact-run EX --sim-run SIM --level $L \
  [--basis-level 20]                                                                               # Phase F timing
```

(prefix each `python` with `uv run`, and run anything long through `scripts/bg.sh`.) `--basis-level` of sweep and
fsweep must equal the one of the simulation run SIM (checked). Timing runs (sweep, fsweep) only on an otherwise idle
machine. Parallelism defaults were sized for the 12-vCPU earthgrep-bench and are not changed by the level: sweep
`--shards 12 --threads 32`, clusters `--threads 12`, fsweep `--threads 32`; exact and simulate take `--workers`.
On this 64-vCPU machine pass them explicitly and record the choice (pending decision 6). `--limit N` keeps the first N tiles in layer order, which on the CONUS layer hold
no seed; `--tiles T ...` (printed by `python -m bench40m.layersel --seeds ... --level L`) names tiles instead, and
every run of a smoke chain must get the same tiles.

Runs from `earthgrep-bench` (before 15 Oct) keep working: their run.json records `params.level` and, for
simulations, `basis_hash`. Their cluster assignments were written to `work/clusters-k{k}` and their valid-index
cache to `work/valid-index.npz`: restore with `restore.sh --levels "" --work clusters-k{k}` (bucket prefix
`work/`, written by `backup.sh --work` on that machine), then move them to `work/clusters-l40-k{k}` and
`work/valid-index-l40.npz`.

Disk: with l20, l40 and l320 on the array, 308,369,674,240 B were free ([results/phaseA-machine-c4d-highmem-64-lssd.json](results/phaseA-machine-c4d-highmem-64-lssd.json), after the smoke runs). One l40 cluster assignment
(top2 + order-1 + order-2) is ~172 GB **[calc]**, which would leave ~141 GB, below the 150 GB floor; an l20
assignment (~690 GB **[calc]**) does not fit next to l20 at all. Keep only the layers a phase needs on disk (a full
l40 restore takes ~3 min, an l20 re-ingest ~20 min).

### 5.6b Night schedule, 15 Oct 2026 (owner asleep ~05:40–13:40 UTC; all l40; updated as runs finish)

Priority order from the owner; batch jobs may overlap, timing runs only on an otherwise idle machine; disk floor
100 GB; every finished result goes to the bucket at once (`runs-c4d-highmem-64-lssd/`, `work/`).

| # | job | kind | ETA (UTC) | status |
|---|---|---|---|---|
| 1 | simulation projection, then the full simulation (48 forked processes, `--processes`); sim.npz checked, shards deleted | batch | 05:31–07:22 (pass 4,107 s) | **done** (`20261015T060918Z-25fcf599`) |
| 3a | assignment k = 16384 (ef 16, 64 threads), backed up to `work/clusters-l40-k16384/` | batch | 05:39–07:27 | **done** (`20261015T053915Z-e632bb59`) |
| 2 | Phase E timing: int8 brute force from RAM (32 threads), pca32-b4, sign64, pca24-b4 (`--shards 64`) | timing | 07:48–09:02 (`esweeps-l40-b`; a first chain was stopped for the review fixes) | **done**, backed up |
| 3b | Phase F k = 16384: pca32-b4 and pca48-b4, m = 1 (+ bounded variant c) and m = 2 | timing | 09:29–12:16 (`night2`; a first chain was stopped to parallelise the IVF build) | **done**, backed up |
| 4a | assignment k = 65536 + 4096 in one pass (prefetched chunks), backups | batch | 12:16–13:12 (2,592 s pass, 51.7 busy cores on average) | **done** (`20261015T121636Z-409c426f`), backed up |
| 5a | k = 4096 land-type map | batch | 13:12–13:13 | **done** (`results/phaseF-landtypes-k4096-20261015T131300Z-bab647d9.json`) |
| 4b | Phase F k = 65536: pca32-b4 m = 1 (+ bounded), pca48-b4 m = 1 (first pass timed per C) | timing | 13:13–13:53 | **lost**: the VM was preempted at 13:53:10 UTC (`compute.instances.preempted`, system); the first run had finished at ~13:50 but the chain backed up runs only at its end, the second was running. To redo: restore l40 + `restore.sh --levels "" --work clusters-l40-k65536`, then the two fsweep commands in `scripts/night-20261015/night2.sh` |
| 4c | assignment k = 262144 and its F sweeps | batch, timing | not scheduled tonight (about twice the HNSW cost of k = 16384) | not run |
| 5b | E variants that fit in RAM with high simulated recall (raw64-b6, pca48-b6, raw64-b4, pca48-b4), batched queries | timing | not reached | not run |
| 6 | l20 simulation projection (number only) | batch | if time (needs l20 re-ingested, ~20 min) | |

### 5.6c Night log (15 Oct 2026): decisions taken unattended, with the measurement behind each

- **Simulation in processes, not threads.** 48 threads kept ~8.5 cores busy (Python-level merging holds the GIL)
  and projected 3.66 h (`results/phaseE-sim-projection-20261015T053632Z-7958391b.run.json`). `simulate
  --processes` (forked workers, bit-identical results, tested) projected 1.84 h
  (`...-20261015T055656Z-09a1a0de.run.json`); the full pass took 4,107 s (`results/phaseE-sim-*.run.json`).
- **Timing fairness fixed before any sweep ran** (third code review): the baseline first made two passes over the
  344 GB of int8 rows (3.47 s per query measured), now one pass plus a selection over stored scores (2.06 s); the
  sweeps added the rank -> cell mapping of all 500k candidates to every C, now each C maps its own candidates.
  The first E chain was stopped for this and rerun.
- **Assignments.** One job with 64 FAISS threads kept ~33 of 64 cores busy; two jobs with 32 threads each kept
  ~34 together (measured from /proc over 10-20 s). The cause is the single-threaded read + de-quantise of each
  chunk between HNSW searches. `clusters assign` now prefetches chunks in threads and assigns several k in one
  pass (`--k 65536 4096 262144`). The two parallel jobs were stopped after 8 min so that Phase E/F timing
  (higher priority) could run on an idle machine first.
- **Phase F code variants.** The IVF scanner stores 4/8-bit PCA codes or sign bits (not raw64). The simulation
  puts pca32-b4 at 0.38 recall@100 (C = 1,000, confirmed rare); F therefore runs pca32-b4 (the E variant) and
  pca48-b4 (0.67 there, 0.92 at C = 5,000), each as m = 1 (+ bounded variant c) and m = 2.
- **RSS in sweep.json is not the index size:** building reads every tile through memory maps, and file-backed
  pages count in RSS (~460 GB). The in-RAM size of a first pass is `code_bytes`.

### 5.6d Proposed decision for docs/decisions.md (owner merges): index for the l40 ANN tier

**Proposal [decision, pending owner]:** a clustered first pass, k = 16384 spherical k-means clusters (each cell in
its nearest cluster, variant a), PCA-48 4-bit codes in cluster order in RAM (129 GB at l40), nprobe 64, exact int8
re-rank of C = 100 x K candidates from the SSD layer.

**Why** (RESULTS.md, all l40, 5.37 B cells, confirmed queries, c4d-highmem-64-lssd, K = 100):
- exact int8 brute force from RAM (`20261015T074854Z-4863a41e`): 2,058 ms median, 344 GB, recall 1.000;
- brute-force pca32-b4 first pass (`20261015T075530Z-51a9840a`): 804 ms at C = 1,000, recall 0.383 rare;
- clustered pca48-b4, nprobe 64 (`20261015T105157Z-efe3ef04`): at most 101 ms at C = 1,000 (recall 0.675 rare /
  0.152 common), **at most 161 ms at C = 10,000 (recall 0.963 rare / 0.432 common)**: >= ~13x faster than brute
  force **[calc]** at 0.96 rare recall, with 0.36 % of the cells scanned. "At most": these k = 16384 runs timed the
  first pass at C_max = 500k (top-c selection and order lookup of 500k candidates); runs from 70d91f8 on time it
  at each C (RESULTS.md ‡);
- clustered pca32-b4 at the same settings (`20261015T092925Z-bc60a30b`): 201 ms, 0.829 rare at C = 10,000.
- Clustering costs no recall beyond the code's own (the IVF reaches the brute-force recall of the same code from
  nprobe ~8-64); the code is the limit. m = 2 (variant b) doubles RAM and latency for no gain at nprobe >= 2; the
  radius bound (variant c) still scans ~47 % of the cells: neither is worth it.

**Open:** common concepts keep low recall@100 (flat score curves, see the HANDOFF note); k = 65536 is being
measured; better codes (pca48-b6 194 GB, raw64-b6 258 GB, simulated 0.98 rare recall at C = 1,000) were not timed
tonight; serving needs a VM with >= ~160 GB RAM for the codes plus the int8 layer on local SSD for the re-rank.

### 5.7 Pending decisions (owner)

1. **Disk budget at l20.** Both layers leave ~308 GB; one l40 assignment set would break the 150 GB floor (5.6).
   Options: (a) keep one layer on disk per phase (restore l40 in ~3 min / re-ingest l20 in ~20 min);
   (b) skip `order-2` (variant b, 86 GB at l40) unless variant b runs; (c) a paid extra disk.
   l20 clustering (~690 GB of assignment files) only fits with l40 off the disk.
2. **PCA basis for l20 codes.** `--basis-level 40` (default; variants comparable across levels) or 20 (the l20
   basis). The comparison in 5.5 shows how much of l20 each keeps.
3. **l20 backup.** Not backed up (~$30.6/month **[calc]**); re-ingest is ~20 min **[calc]**.
4. **Ingest speed (shared code).** A tile read is latency-bound inside GDAL (5.4); parallel block reads in
   `earthgrep.aef.read_level` could make it several times faster. Owner of `src/common`.
5. **Runs prefix.** This machine's runs go to `gs://earthgrep-dev-layers/runs-c4d-highmem-64-lssd/` (5.3).
6. **Parallelism of timing runs on 64 vCPU:** decided 15 Oct (owner): 16-32 threads for int8 paths (the baseline
   runs at 32), 64 for 4-bit paths (`--shards 64`); recorded in each result (`first_pass_threads`, `threads`).
7. **Index direction.** Simulated recall@100 at C = 1,000 for confirmed rare queries: pca16 ~0, pca24-b4 0.07,
   pca32-b4 0.38, sign64 0.39, pca48-b4 0.67, raw64-b4 0.84, pca48-b6 / raw64-b6 0.98 (RESULTS.md). The variants
   in the E priority list are weak; near-lossless first passes need >= 24 B per cell (pca48-b4) to 48 B.
8. **Old VM `earthgrep-bench`:** HANDOFF.md says it is no longer needed; stopping it is the owner's decision.
9. **Deferred review minors:** results_md picks the newest machine-fit / Phase D file by name, not by time;
   baseline records but does not refuse a loaded machine; no test of landtypes' rank -> lat/lon chain or of
   results_md's file selection; `rank_to_cell` costs O(tiles x C) (~0.5 s at C = 500k).

### 5.8 Showdown (demo comparison, l40): airports and solar farms across the US

10 queries (airport, solar_farm × 5 regions; each the mean of 3–5 seed cells from one region) search all of CONUS
with M0 exact int8 brute force from RAM (reference), M1 PCA48 4-bit / M2 PCA48 8-bit first pass + exact re-rank,
M3 k = 16384 clusters (top 0.1 / 0.4 / 1.5 %) scanned exactly, M4 IVF k = 16384 + PCA48 4-bit (nprobe 16 / 64 / 256)
+ re-rank; C = 10× and 100× K, K = 100 / 1,000 / 10,000; warm, median of 3 repeats.

- Inputs, fixed before the run: `seeds/seeds-v3-demo.json` (`python -m bench40m.demoseeds`; v2 seeds confirmed by
  eye first, then the largest OSM polygons in the region; every seed checked to be a valid l40 cell) and the OSM
  reference `gs://earthgrep-dev-layers/osm/showdown-20261015/` (`python -m bench40m.osmref` from the Geofabrik US
  extract of 14 Oct 2026 20:21 UTC, md5 recorded in summary.json; public Overpass was at capacity for CONUS-wide
  queries on 15 Oct). At run time nothing but the bucket and the layer files is read.
- Evaluation (`bench40m.showdown_eval`): recall@K against M0; objects = the list's top 10,000 cells linked within
  500 m (test 5/6 rule, sparse form); hit = a cell centre within 100 m of an OSM polygon; precision@50 objects; OSM
  recall within the top 200 objects (reasoning in the module docstring); hits by region. `bench40m.showdown_report`
  writes the tables (md) and an HTML page with the top 20 objects per method and M0's hits each method misses.
- Unattended run: `scripts/showdown_pipeline.sh` (header: preflight, dead-man `shutdown -h +200`, setup, restore,
  M0 → M3 → M1 → M2 → M4 → eval → report, each under its own timeout; STATUS.md to the bucket after every step;
  final sync to `runs-c4d-highmem-64-lssd/showdown-<tag>/`, then shutdown). Expected ~75–90 min **[calc]** from the
  night's measurements (M0 load 149 s, 2.06 s/query; IVF pca48-b4 build 385 s).
- Known gap in the reference: LAX has no `iata`/`icao` tag in the 14 Oct extract (no object with iata=LAX or
  icao=KLAX), so it is not a reference airport.
