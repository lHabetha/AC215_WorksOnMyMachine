# Handoff: bench-40m → earthgrep-bench-c4d (15 Oct 2026)

The old VM `earthgrep-bench` is no longer needed: everything it produced that later steps use is in the bucket
(layers, runs) or in git (code, results). Its `work/` (resume caches, a stopped assignment) is not needed.

For the agent continuing on `earthgrep-bench-c4d` (worktree branch `bench/c4d-setup`). Plan: [PLAN.md](PLAN.md)
(Tasks 1–13, Phase F addendum F1–F4). Spec and every user instruction, verbatim: [SPEC.md](SPEC.md). Runbook:
[README.md](README.md). Ledger of rulings and deferred items: `.superpowers/sdd/PLAN/progress.md` in the original
checkout (not in git; the items that matter are copied below).

**Code:** branch `bench/vector-search-40m`, head = the commit that adds this file. Your branch started from `8b124eb`; merge or
cherry-pick everything after it. That includes:
- `c597bbc`: linear-time grouping in `sample_valid_rows` (it was 1,532 tiles × ~20 M draws of comparisons per
  round, about 12 min for a 10 M sample on the old VM);
- `backup.sh` / `restore.sh --work NAME`, for `work/` directories such as `clusters-k16384`;
- this handoff commit.

**Shared docs:** I (the first agent) still own `docs/decisions.md` and `docs/CONTEXT.md`. Collect your decisions in
your README; I merge them.

## Status per phase

| Phase / task | Status | Run ids / files |
|---|---|---|
| A VM, bucket (Tasks 1–2) | done (old VM) | `results/phaseA-fio.json` |
| B ingest l40 + l320, verify, backup (3–5) | done | ingest `20261014T195912Z-9a4ae759`; verify l40 `20261014T202456Z-9266e8b7`, l320 `20261014T203319Z-7c2786e1`; `results/phaseB-*.json`; D11, D12 |
| C seeds, exact reference (6–8) | done | seeds `seeds/seeds-v2.json`, visual check `seeds/seeds-v2-visual-check.json`, query set `seeds/seeds-v2-queries.json` (38 queries: 26 confirmed, 29 all-seeds, 17 shared); seed-point COG check `20261014T230911Z-208e8bed`; **headline exact reference `20261015T010021Z-55ca56cd`** (38 queries, top-100k, 1,601 s) |
| D PCA energy kept (9) | done, reported | `20261014T233937Z-6f0c4ee8` (`results/phaseD-*.json`), basis `5ff6a5fa041f4fef` (`results/pca_basis_l40_2024.npz`) |
| E codec (10) | done | `quant.py` (FAISS-identical at 4/8 bit) |
| E simulation (11) | code done; **full run: to run on earthgrep-bench-c4d** (step 1) | projection on the old VM `20261015T035607Z-8ac47ae1` (`results/phaseE-sim-projection-*.json`): 10.3 h at 144k cells/s with 12 workers while an assignment used ~7 cores, over the 1.5 h limit for the old VM |
| E real layouts + sweep (12–13) | code done, smoke-tested on the Mac; no VM sweep yet | `firstpass.py`, `rerank.py`, `sweep.py`, `report.py` |
| F1 centroids | done | train `20261015T012348Z-1c12cb23`: k = 4096 / 16384 / 65536 / 262144 on 20 M cells (`results/phaseF-train-*.json`, centroids in the bucket run dir) |
| F2 assignment | code done; **all k: to run on earthgrep-bench-c4d** (step 4) | the k = 16384 attempt `20261015T034227Z-a3827660` was stopped by the user at ~25 % (`ABORTED.json` in its run dir); nothing of it is in the bucket or needed |
| F3 IVF scanner, F sweep | code done, smoke-tested; no VM sweep yet | `ivf.py`, `fsweep.py` |
| F4 land-type map, RESULTS.md, decision | **not started** | — |

## What is in the bucket (`gs://earthgrep-dev-layers`)

- `layers/2024/l40/` and `layers/2024/l320/`: 1,532 tiles each (`.npy` + `.json`) and `manifest.json`. Verified
  equal to the source (Phase B).
- `runs/<run_id>/`: every run above. `run.json` holds the params, git commit and timings. Exact runs have
  `exact.npz`, the training run has `centroids-k*.npy`, and the Phase D run has `phaseD.json`.
- `logs/old-vm/`: stdout/stderr of every job on the old VM, its run scripts and `GIT_COMMIT` (for provenance only).
- No `work/` directories: the k = 16384 assignment was stopped before it finished. When you assign a k, back up
  its `work/clusters-k<k>/` (`top2.npy` int32 × 2 in valid-cell rank order, `order-1.npy` / `order-2.npy`
  cluster-ordered ranks int64, `offsets-1.npy` / `offsets-2.npy`, `assign-meta.json`) with
  `backup.sh --levels "" --work clusters-k<k>`.

Restore on the new VM (after `vm/setup.sh`):

```bash
S=~/repo/experiments/bench-40m/scripts
$S/restore.sh                                  # layers l40 + l320 and runs/ (exact runs, centroids, Phase D)
```

## Next steps (in order; timing runs only on an otherwise idle machine)

1. **Simulation (batch), to run on earthgrep-bench-c4d:**
   ```bash
   cd ~/repo/experiments/bench-40m
   uv run python -m bench40m.simulate --exact-run 20261015T010021Z-55ca56cd --data-dir /mnt/data --workers 48 --project 2
   uv run python -m bench40m.simulate --exact-run 20261015T010021Z-55ca56cd --data-dir /mnt/data --workers 48
   ```
   - **Memory:** about 4–5 GB per worker (top-500k scores + pending, 25 variants × 38 queries).
   - **Disk:** one shard file of about 2.3 GB per worker under `work/sim-<exact run>/`. It resumes by fingerprint.
   - **Speed:** the rate rises with shard size, so a short `--project` overstates the time.
2. **Report:**
   `uv run python -m bench40m.report --sim /mnt/data/runs/<sim run>/recall.json --queries seeds/seeds-v2-queries.json --out-dir results`
   - **Headline:** confirmed rare queries.
3. **Phase E sweeps** (idle machine, one variant at a time; order from the user: pca32-b4 and sign64, then pca24-b4,
   pca16-b4, pca16-b8):
   `uv run python -m bench40m.sweep --variant pca32-b4 --exact-run 20261015T010021Z-55ca56cd --sim-run <sim run> --shards 32 --threads 64`
   - **Bigger variants:** with 504 GB the c4d can hold the variants that did not fit in 128 GB (pca24-b8, pca32-b8,
     pca48-b4, raw64-b4: 129–172 GB). Measure them for real instead of the planned [calc] scaling.
   - **First run:** it builds the valid-cell index cache `work/valid-index.npz` (~5 min).
4. **Phase F2 assignments** (batch), to run on earthgrep-bench-c4d, for k = 16384 first, then 65536, then 262144
   and 4096 if time allows:
   ```bash
   for k in 16384 65536; do
     OPENBLAS_NUM_THREADS=64 OMP_NUM_THREADS=64 uv run python -m bench40m.clusters assign \
       --train-run 20261015T012348Z-1c12cb23 --k $k --ef-search 16 --data-dir /mnt/data --threads 64
     ~/repo/experiments/bench-40m/scripts/backup.sh --levels "" --work clusters-k$k
   done
   ```
   - **Thread variables:** `bench40m` pins BLAS/OpenMP to 1 unless these env vars are set.
   - **Per k:** about 172 GB of work files.
   - **Projections:** k = 262144 projected 2.9 h at 12 threads on the old VM.
5. **Phase F sweeps** (idle machine), per k and m:
   `uv run python -m bench40m.fsweep --k 16384 --train-run 20261015T012348Z-1c12cb23 --variant pca32-b4 --m 1 --exact-run 20261015T010021Z-55ca56cd --sim-run <sim run> --bounded`
   - **Checks:** it refuses cluster files from other centroids (`assign-meta.json`).
   - **Variant (b), m = 2:** doubles the codes.
6. **F4:** the land-type map for k = 4096 is not written yet. For each cluster: the centroid, the size, and 3
   random member cells (fixed seed) with lat/lon and a Google Maps link (`earthgrep.links.gmaps_link`), into
   `results/phaseF-landtypes-k4096.json`. This needs the k = 4096 assignment (`top2[:, 0]`) and
   `LayerView.latlon` on the mapped cells.
7. **Results:**
   - `RESULTS.md`: Phases B–F, numbers only from result files, through `report.py`.
   - A decision for the best index configuration, in your README for me to merge into `docs/decisions.md`.

## Open and deferred items

- **Quarry seeds:** waiting for the user. Three OSM replacements were proposed (texas-alt1 `way/102345385`,
  midwest-alt0 `way/836205305`, southeast-alt1 `way/1173526570`); quarries run on their one confirmed seed until then.
- **Tie-breaking:** the real searches (FAISS SQ, `sign_search`, `ivf.scan_top`) break ties at the C boundary by
  the lowest rank, i.e. spatially biased. `topk.expected_recall` models random tie-breaking. With sign64 and 4-bit
  codes the ties are large, so real and simulated recall can differ by more than noise. Note it in RESULTS, and
  compare the sweep's real recall with the simulation per variant.
- **Bounded variant (c):** fsweep records only scan and lookup times for it (no map/re-rank latency). The Mac smoke
  run suggests the radius bound rarely prunes in 32 dims.
- **Performance only:** the simulation shard resume reads npz members twice; the per-query exact-hit
  `searchsorted` is repeated per variant.
- **Shared code (owner Anthony):** `find_tile` raises on a gcs index; ingest `main`'s conus-land branch has no test;
  `aef.read_level` uses `*` for affine composition (deprecation warning).
- **Old VM:** the stop/start path of `vm/setup.sh` (blank SSDs plus an old mdadm.conf) is untested.
- **Throughput:** the exact pass was CPU-bound at 0.26–0.39 GB/s on 12 vCPU (SSD 1.48 GB/s). On 64 vCPU it should
  approach the SSD.
