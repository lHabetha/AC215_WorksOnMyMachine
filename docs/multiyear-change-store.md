# Multi-year search: the change store

Status: phase 1 (infrastructure) in progress, 4 Nov 2026. Decisions are by Linus (thread "Plan multi-year search
from Anthony's work"). Background: Anthony's New England and Netherlands results in `docs/multiyear-new-england.md`
and `experiments/multiyear-ne/results/`.

## Decisions

- **Change queries come first.** An example is "where did X appear (or disappear) between year A and year B".
  Searches of a single older year are kept but get no extra work.
- **No hardcoded searches.** Concepts come from the user's words. Example searches may appear only as descriptions in
  tool documentation.
- **Searches of a single older year** read the full yearly layers in S3, as today. 1 to 3 minutes in the worst case
  is acceptable.
- **Change store:** the whole history of every cell that changes, on the search box's free NVMe (about 4.5 TB
  usable). It is not on a gp3 disk unless the storage test shows the store does not fit.
- **`set_scope`** gets a kind: `newest`, `older_year` or `change`.
- **Imagery across years:** the sharpest free photo whose capture date is within a year of the asked year. Wayback
  photos are picked by capture date, not by release. EOX Sentinel-2 is the fallback. Wayback and EOX are allowed
  while Earthgrep is non-commercial.

## Which cells are stored

A cell keeps all nine vectors (2017 to 2025) when min over 2017 to 2024 of cos(v_Y, v_2025) < tau. Every other cell
is served by its 2025 vector in every year. This is Linus's whole-history-or-nothing rule of 31 Oct; Anthony calls it
"history-max". The plan's tau is 0.90. Anthony's change checks (T2b solar AUC, T4 forest loss) matched exact search
at every setting down to 0.90. His per-year keyframe at tau 0.97 is a different rule (43 % of the 9-year storage).

Kept share, measured so far: New England 9.2 % at 0.90 (34.1 % at 0.95), Netherlands 26.3 % at 0.90 (42.3 % at
0.95). The world share is unknown. The storage test (phase 1) measures it on about 6 % of the world's cells
(`infra/aws/history/README.md`). Store size per kept cell: 584 B (9 × 64 B + 8 B id), or 728 B with the optional
16 B per year codes. 4.5 TB therefore holds about 25 % of 18 TB, or about 20 % with codes.

## Store layout (phase 2)

- Rows are aligned across years: row i is the same cell in every year. The files are year-major and split by region.
- Clusters are built on each cell's 9-year trajectory, not per year: PCA to about 96 dimensions, then two-level
  k-means (1,024 × 256). Each cluster has a centroid and a radius for every year, so whole clusters can be skipped
  safely.
- A change query ranks clusters by q · c_B − q · c_A, reads the best ones, scores the exact rows and merges hits into
  sites (`earthgrep_search.sites`). Optional codes allow a fast first pass.
- The store is built once overnight on a large temporary VM (`eg-history-build`), copied to S3, and loaded onto the
  search box at boot like the index.

## Phases

1. Infrastructure: the storage test, the build VM, and the scripts for the build and for the search box. Checkpoint
   with Linus: the share of kept cells and whether extra disk is needed.
2. The store build. Checkpoint.
3. Agent and app: `set_scope` kinds, change search tools, imagery by year, and the year slider (collapsed it shows
   one year; it expands on hover or click and retracts after about 3 s untouched), built on top of #229.
