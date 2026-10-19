# Spec: vector-search benchmark at 40 m (as given, 14 Oct 2026)

The user's prompt, verbatim. Approval notes from the second review follow at the end. PLAN.md argues from this file.

---

Context: I just created a GCP VM by hand in the Console. You take it from here: set it up,
write the code, run a vector-search benchmark over AlphaEarth embeddings for the whole
contiguous US at 40 m, and document everything in git. Several facts and design choices
below come from a second AI reviewer (claude.ai), not from measurements in this repo.
Treat them as a well-informed starting point, verify them, and tell me where you disagree.

== How to work: superpowers plugin ==
The superpowers plugin is installed. First list its skills (`/` picker or
~/.claude/plugins) and match them to the roles below. The names are the reviewer's
best guess, so use whatever the installed ones are called.
- writing-plans: turn THIS prompt into a written implementation plan (phases, files,
  tests, checkpoints, open questions). Show it to me and wait for my OK before Phase A.
  Skip open-ended brainstorming; the spec exists. Ask only questions whose answer changes
  the plan.
- executing-plans (or subagent-driven-development): carry out the approved plan phase by
  phase. Parallel subagents are fine for independent work (e.g. tests and seed collection
  while the ingest runs), never for anything that touches the VM's lifecycle or GCS deletes.
- test-driven-development: mandatory for the numeric core (de-quantisation,
  quantise/pack round-trips, streaming top-C, re-rank vs brute force). For I/O and
  ingest glue, a smoke test on 2–3 tiles is enough.
- systematic-debugging: for any failure or result that looks wrong, before changing code.
- verification-before-completion: no "done", "works" or performance claim without the
  command output or result file that shows it. This applies to every checkpoint message.
- requesting-code-review: before each push, run a review pass over the phase's diff.
- finishing-a-development-branch: at the end, push the branch and stop. Do NOT merge to
  main; I decide.
- using-git-worktrees: not needed. A normal feature branch is fine unless you see a
  concrete reason.
Also check ~/.claude/skills and .claude/skills for anything relevant to Python, testing or
code quality and follow it. The ones in Project/.claude/skills are frontend/design and
don't apply here.

== Ground rules ==
- gcloud: use ONLY the `earthgrep` configuration (CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep or
  --configuration=earthgrep). Never touch my `default` config. Project: earthgrep-dev.
- VM: `earthgrep-bench`, us-central1 (zone "Any", so find it with `gcloud compute instances
  list`), n2-custom 12 vCPU / 128 GB, SPOT, 2 × 375 GB local NVMe SSD, Debian 12, ~$0.63/h.
  NEVER create, stop, delete or resize a VM without asking me first. Stopping, preemption
  and deletion wipe the local SSDs; a reboot from inside does not.
- Ask me before: any new paid resource other than the one bucket below, deleting anything
  in GCS, pushing to main, or merging.
- Quota is 12 vCPU in total (an increase is requested but not granted yet).

== Git and repo layout ==
1. `git fetch`, check out `main`, pull, then create branch `bench/vector-search-40m`.
   Untracked files carry over: commit experiments/first-tests/pca_spectrum.py (it is the
   run that produced the PCA results). Leave docs/proposal/ untracked and ask me about it.
2. New folder experiments/bench-40m/ with its own pyproject.toml (uv, Python 3.12),
   README.md (runbook: how to rebuild everything from zero, including VM setup and restore
   from the bucket), RESULTS.md (numbers, each with its run_id and the result file it
   came from), src modules, scripts, tests/, and vm/setup.sh. Put the approved plan in
   the repo too (wherever writing-plans saves it by default, or
   experiments/bench-40m/PLAN.md).
   Reuse aef.py / pca_spectrum.py helpers; if code is shared, move it into one module,
   don't copy it.
3. Commit small results (JSON summaries, PNG plots, PCA basis ≤ 1 MB) under
   experiments/bench-40m/results/. Never commit data. Add a dated entry to
   docs/decisions.md for each real decision (create the file if missing, see CONTEXT.md §16).
4. Code reaches the VM via `gcloud compute scp --recurse` (or rsync over gcloud ssh).
   No GitHub credentials on the VM. Commit locally in small, focused commits, and push
   the branch when a phase is done.

== Phase A: VM and storage ==
- vm/setup.sh (idempotent): RAID0 the two local NVMe SSDs with mdadm, format, mount at
  /mnt/data; install uv, build tools, tmux, git. Run everything long-lived inside tmux.
- Create bucket gs://earthgrep-dev-layers (us-central1, Standard, uniform access). It is
  the backup for the ingested layers and results. Report its cost (~$7/month for ~344 GB).

== Phase B: ingest (year 2024, contiguous US, the same 1,532 tiles as pca_spectrum.py) ==
- Read the 1/4 overview (40 m) block by block, exactly like pca_spectrum.py does (whole
  1024² blocks; row strips re-downloaded every block 4×). Anonymous HTTPS from
  storage.googleapis.com worked last time. Measured last run: ~206 MB/s network,
  CPU-decode-bound, 24 workers best on 12 vCPU, ~20 min.
- Store per tile: raw int8 [H, W, 64], cell-major (each cell's 64 bytes contiguous, so the
  re-rank reads one block per cell), plus the mask and a manifest (tile key, CRS, transform,
  zone, bounds, counts). Dense per-tile files keep spatial order, which matters for the
  re-rank I/O.
- Also ingest the 1/32 overview (320 m, ~5 GB) for later coarse-to-fine tests.
- Verify: total cells and masked cells must match the PCA run (5,373,953,730 cells,
  1,051,719,998 masked at 40 m). Spot-check ~20 random cells against direct COG reads.
- Back the finished layer up to the bucket, and document restore time in the README.

== Phase C: seeds and ground truth ==
- Versioned seeds file (lat/lon, concept, source, rare vs common): reuse what exists
  (test 6 OSM aerodromes; the solar farms from tests 4–5), add a few other rare concepts
  from OSM (data centres, quarries, greenhouses or similar), plus common land cover
  (cropland, forest, suburb). Single-cell seeds and multi-seed mean vectors, ~20–40
  queries. Don't invent coordinates; take them from OSM or the existing test files.
- Exact search: de-quantise with Google's formula ((v/127.5)**2 * sign(v), -128 = masked;
  use a 256-entry lookup table), take full 64-d float32 dot products for ALL seeds in ONE
  pass over the SSD (2 SSDs read at ~1.3 GB/s spec, so ~5 min per pass), and keep the
  top-100k per seed with score distributions. This is the reference for every recall number.
- UTM zone overlap creates duplicate cells across tiles. Check how big that is, handle it
  per CONTEXT.md §5.2 if it's cheap, otherwise document the effect.

== Phase D: does PCA keep the rare targets? (STOP and report to me after this) ==
- Basis: eigenvectors of the UNCENTERED moment matrix from
  experiments/first-tests/out/pca_f4/moments.npz (search ranks by dot product). Save the
  basis plus a hash in results/.
- For the seed cells of each concept, report the fraction of squared norm kept in the first
  k = 8/16/24/32/48 components, next to the US average (82/91/95/99 % at 16/24/32/48).
  Rare targets may live in low-variance directions; this is the test for that.

== Phase E: compressed first pass + exact re-rank ==
- Variants: PCA-k for k ∈ {16, 24, 32, 48}, and the full 64 dimensions, quantised to
  b ∈ {4, 5, 6, 8} bits with a per-component scale (clip at robust quantiles from a sample;
  after PCA the components differ ~100× in variance), plus a sign-bit 64-d variant.
- Separate two questions:
  (1) Quality per (k, b): simulate b-bit rounding (values stored in uint8) and measure recall.
  (2) Speed and memory: measure only real layouts, packed 4-bit and 8-bit (plus 1-bit).
  b = 5–7 saves memory only with bit packing; give their memory as computed numbers.
- In RAM: codes for VALID cells only, concatenated per tile, plus per-tile offsets.
  No per-cell int64 IDs (that alone would be 35 GB). Map a candidate back to
  (tile, row, col) via the tile mask, only for the C candidates.
- First pass: stream over the codes in chunks and keep a running top-C (never materialise
  4.3 B scores = 17 GB). Try FAISS IndexScalarQuantizer (QT_4bit / QT_8bit, inner product)
  first; write a numba kernel only if FAISS can't do it well, and say why.
- Re-rank: read the C candidates' int8 vectors from SSD (sort by file offset first),
  exact float dot product, return top-K.
- Sweep: K ∈ {100, 1k, 10k}, C = y·K with y ∈ {1, 2, 5, 10, 20, 50}. Report recall@K
  (overall, rare vs common), latency split (first pass / re-rank I/O / total, median and
  p90 over the seeds), RAM per variant. The key output is a plot of recall vs C per
  variant, and a recall-vs-latency plot.
- Batched queries (several seeds in one pass) as a separate measurement.

== Phase F (only after showing me E's results): IVF (faiss IndexIVFScalarQuantizer, nprobe
sweep) and coarse-to-fine via the 320 m layer, compared on the same seeds and metrics. ==

== Code standards (on top of the superpowers skills) ==
- Plain functions and small modules. No class hierarchies, plugin systems or config
  frameworks; argparse CLIs. Type hints on signatures. Comments explain WHY and cite the
  data spec (README URL) where a format detail is used.
- No dead code, no commented-out code, no unused flags or parameters, no placeholder
  scaffolding "for later".
- Fail loudly: no bare/broad except, no silent fallbacks. Bounded retries only around
  network reads, and log every retry.
- Every run gets a run_id; log parameters, git commit, basis hash and timings to a JSON
  next to the outputs. Fixed random seeds.
- A --limit mode that runs the whole pipeline on 2–3 tiles on my Mac, used before every
  full-scale run.
- ruff format + ruff check clean; pytest green before each commit.
- Never type a number into docs from memory: RESULTS.md numbers come from result files.
- Don't build for scale beyond this experiment, but no hard-coded paths: data root and
  bucket are CLI args with sane defaults.

== Checkpoints: message me at each ==
Plan (wait for OK) · after A (VM + bucket ready) · after B (ingest verified + backed up,
with timing) · after D (STOP, wait for my go) · after E (summary table + plots) · at the
end: what's committed, what's in the bucket, and whether the VM is still running. Never
leave the VM running silently: when you're done or blocked, tell me so I can decide
whether to stop it.

---

## Answers to the plan questions (14 Oct 2026)

- Base branch: `origin/ann-index` + the `earthgrep` library (so Python 3.14, not 3.12).
- VM storage scope: stop the VM while the SSDs are empty and set `storage-rw`.
- `docs/proposal/`: leave it untracked.

## Approval notes (14 Oct 2026), verbatim

Plan approved, go ahead with Phase A. Your corrections (valid vs dense cell counts, RAM
table, storage scope, price) are right. Notes from the second reviewer, verify each:

1. VM lifecycle: the "ask before stop/start/resize" rule holds even when the SSDs are
   empty. Please ask next time.
2. Python 3.14: in Task 1, verify faiss-cpu and numba install and import ON THE VM
   (linux x86_64), not just on the Mac. If numba has no 3.14 wheel, replace the sign-bit
   kernel with a numpy LUT version rather than changing the Python version.
3. Simulation (Task 11): 725 streams × 5.37 B cells. merge_top_scores must filter by
   each stream's running 500k-th score before any argpartition, otherwise it takes hours.
   Report the projected full-run time from the --limit run before launching; if > 2 h,
   ask me.
4. FAISS search with k = 500k: heap cost may dominate the first pass. Measure it
   separately from the scan time and report both.
5. Shared code (src/common, src/ingest on ann-index): minimal changes, separate commits,
   and list the files touched at Checkpoint B so the owner can review before MS2 (20 Oct).
6. If you're waiting on me at a checkpoint for more than an hour, remind me that the VM
   is running ($0.73/h).

## Checkpoint D answers and instructions for the rest of the run (15 Oct 2026), verbatim

Answers to your three questions, then instructions for the rest of the run. Points
marked (reviewer) come from a second AI reviewer; verify them, don't take them as fact.

== Answers ==
1. Phase E: GO. Keep k = 16 and 24 in the sweep, agreed. Do the one minor fix you named
   first (check that the visual-check file belongs to the seeds file passed in).
2. Seeds: keep seeds-v2 as OSM gives them, with the visual-check flags. Headline numbers
   use ONLY the visually confirmed seeds; all-seeds results go in a secondary table. No
   hand-picking, except for concepts left with fewer than 3 confirmed seeds (probably
   quarries): propose OSM replacements there, show me the chips, and carry on with the
   confirmed set while you wait for my answer.
3. VM: keep it running. There's a lot of work below.

== 1. Phase D: report, then continue without waiting ==
Message me the final Phase D table on seeds-v2: kept fraction per concept (confirmed
seeds) vs the US average vs the random-cell baseline, for k = 8/16/24/32/48. Then go
straight into Phase E.

== 2. Phase E priorities ==
- Phase D showed rare targets lose much more in low PCA dimensions (data centres ~52%,
  solar ~70% at k=16, vs 82% on average). The simulation still covers all 25 variants. In
  the real in-RAM runs, order: pca32-b4 and sign64 first, then pca24-b4, then pca16-b4 and
  pca16-b8 (kept for comparison).
- Report recall for rare and common queries separately everywhere; rare-query recall is
  the headline. (reviewer) Common concepts like cropland have very flat score curves
  (0.995 at rank 100 vs 0.971 at 10k), so recall@K there is fragile and less meaningful.
- When E is done, message me the summary table and plots, then go straight into Phase F
  with the best variant(s) from E. Don't wait for me.

== 3. Phase F: clustering index (IVF) ==
The idea: cluster all cells by embedding (ignoring geography), compare a query against
the cluster centres first, scan only the closest clusters, then re-rank exactly. Write a
short plan addendum (writing-plans) into PLAN.md first, then execute it without waiting.
- Train spherical k-means (FAISS, inner product) on a random sample of 20–50 M valid
  cells. k ∈ {16384, 65536, 262144} (reviewer: the FAISS rule of thumb is k ≈ 4–16·√N),
  plus k = 4096 as a coarse baseline if time allows.
- Assign all 5.37 B cells using an HNSW index over the centroids; brute force against
  65k+ centroids is too slow. Measure and report assignment time.
- Report the cluster-size distribution per k (min / median / p99 / max, and the share of
  cells in the largest 1% of clusters). Expect very uneven sizes, since cropland and
  forest dominate.
- Inside the probed clusters, scan the best Phase E code variant(s), then re-rank exactly
  as in E.
- Sweep nprobe. For each k: recall@K (rare vs common) vs % of cells scanned vs latency,
  against the Phase E brute-force baseline on the same queries and C values.
- Variants:
  (a) each cell in 1 cluster;
  (b) each cell in its 2 nearest clusters: 2× memory, catches neighbours on cluster
      boundaries (similar to Google ScaNN's SOAR);
  (c) skip clusters with a centroid + radius bound: skip a cluster if even its best
      possible score can't beat the current K-th best. This should be lossless; verify it
      with a test.
- Memory: grouping by cluster loses the natural cell order. Don't keep per-cell IDs in
  RAM (43 GB). Keep them on SSD and read them only for the final candidates. Report RAM
  per variant as in E.
- Cheap side output: for k = 4096, per cluster the centroid, size, and 3 example cell
  locations with Google Maps links. That's a "land-type map" we may use in the product.
- Add a Phase F section to RESULTS.md, plus a decisions.md entry for the best index
  configuration and why.

== 4. Keep the VM busy, but measure cleanly ==
- Batch jobs (simulation, k-means training, cluster assignment) may run in parallel with
  each other.
- NEVER run anything heavy during latency measurements (Phase E sweeps, Phase F nprobe
  sweeps). Timing runs on an otherwise idle machine.
- Same standards as before: TDD for the numeric core (quantisation, top-C, k-means
  assignment, probing, the radius bound), systematic-debugging on anything surprising,
  verification-before-completion, code review before each push, numbers in docs only
  from result files.

== 5. End of run ==
- Everything backed up to the bucket, results committed, branch pushed (no merge).
- Final message: what's done; the key numbers (best E variant and best F configuration:
  recall for rare/common, latency, RAM); total VM hours and cost; what's in the bucket.
- If I haven't replied within 60 minutes of that final message, and everything is backed
  up and pushed, you may STOP (not delete) the VM. Tell me when you do.
