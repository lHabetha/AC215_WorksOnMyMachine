# Multi-year search: the change store

Status: phase 3 (change search on dev), 5 Nov 2026. The store is built (below). Decisions are by Linus (thread "Plan multi-year search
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

## Storage test and disk (checkpoint 1, 4 Nov 2026)

Run 20261104T204441Z covered 87 regions in all 43 countries, 10.1 % of the 27.3 B cells
(`s3://earthgrep-data-094028239533-usw2/history/share/20261104T204441Z/out/summary.md`). Results with 90 % intervals:

| tau | cells kept | store |
|---|---|---|
| 0.90 | 34.6 % (28.4–40.0) | 5.5 TB (4.5–6.4) |
| 0.88 | 28.3 % | 4.5 TB |
| 0.85 | 22.2 % | 3.55 TB |

The per-year keyframe at 0.90 would be 2.64 TB. Regions range from 2 % to 60 % kept at 0.90.

Linus chose tau 0.90 with a 2 TB gp3 for 2017–2019. The store came out smaller than estimated (below), so on
5 Nov he chose to put all of it on the search box NVMe without a gp3: a gp3 at its default 125 MB/s would have made
change queries that touch 2017–2019 about ten times slower.

## The world build (5 Nov 2026)

Run `history-tau0.90-k262144-20261105T182442Z`: 27.31 B cells in 590 regions, 7.50 B kept (27.5 %, below the test's
34.6 %), store 4.39 TB, PCA keeps 94 % of the trajectory variance. 8.2 h on an i4i.32xlarge: select 6 h (about 60 %
of it reading S3 Infrequent Access), train 10 min, assign 1.7 h, radius and finish 20 min. Rough cost: $90 of VM time
and $160 of S3 retrieval. The store is in `s3://earthgrep-data-094028239533-usw2/history/build/<run>/store/`.

## Change queries over the store

`earthgrep_search.history.store` answers `POST /v1/change` whenever the store holds both asked years at that
resolution (40 m); other requests keep the exact path of `earthgrep_search.change`. For each cluster and year the
radius bounds every member's score, so clusters that cannot cross both lines are skipped and the rest are read best
bound first, up to `EARTHGREP_HISTORY_MAX_ROWS` rows (default 50 M, 6.4 GB). When no unread cluster can beat the
k-th best cell, the answer is exact (`stats.exact`). On the search box the store is copied from S3 to
`/mnt/index/history/<build_id>/` by `history-sync.service` (`infra/aws/search/deploy.sh history`), at every boot
after the index.

## In the agent (phase 3)

`set_scope(kind="change", year_from=..., year=..., direction=...)` opens a change search; its `search` round calls
`POST /v1/change` with the examples' mean and each year's line (docs/decisions.md D35). `kind="older_year"` runs the
usual search on that year's layer from S3.

## Polygons and older years on the search box (5 Nov 2026)

- **Change queries in a polygon.** `POST /v1/change` takes an optional `scope_id` (a polygon stored by
  `POST /v1/scopes`, on any layer); it then reads only the store rows of cells inside the polygon, and `regions` is
  ignored. Each store region gets the same 2.56 km block grid as the masks (4 bytes per store row, built for every
  region in a start-up thread once the store loads, largest first, ~30 s per 48 M rows; a request that comes first
  builds or waits for its own regions; under `.scopes/history/<build_id>/grid/`; `/health` shows
  `history.scope_grids`), so a county reads its own rows, not its state's
  (`earthgrep_search.history.scope`). The exact path without the store answers 422 to a `scope_id`.
- **Older years from S3 with a cache.** The mirror of the S3-only layers (`/mnt/index/.remote`) now has a cap,
  `EARTHGREP_MIRROR_MAX_GB` (200 on the box), and a floor on the NVMe's free space, `EARTHGREP_MIRROR_MIN_FREE_GB`
  (50 on the box, 10 by default). Data comes in 16 KiB pages; least recently used 1 MiB chunks are evicted (holes
  punched, bitmaps cleared) and fetched again when needed. A running query pins what it reads, so eviction never
  touches a scan in progress; when everything left is pinned by other running queries the query gets 503 with
  `Retry-After: 60`; at the disk's free-space floor (other files fill the NVMe) or when its own data exceeds the cap
  it gets 503 without Retry-After, and the message says which (`earthgrep_search.remote.CacheFull.reason`).
  `/health`'s `mirror` shows `free_bytes`, `min_free_bytes` and `at_floor`, read without the cache's lock.
  The COG block cache of `/v1/vectors` is on the 100 GB root disk: 40 GB for the current year's reader, and one
  shared 10 GB / 8-block budget for all other years' readers (`EARTHGREP_BLOCK_CACHE_OTHER_DISK_GB`, `_OTHER_RAM`). Existing mirrors in the old format are deleted at start-up.
- **Polygons on older years.** `POST /v1/scopes` works on a remote layer: the touched regions come from the local
  2025 layer's extents (region ids are the same in every year), their cell ids (1/9 of the bytes) are fetched, and the
  mask is made as on a local layer. A scope made on 2025 also works for a search on an older year (the same polygon's
  mask is made there on first use). A masked scan fetches only its own cells' vectors and ids. So a county in Texas
  reads about Texas's ids once (~3.5 GB at 40 m, [calc]) plus a few percent of its vectors (cells inside a cluster
  are stored tile by tile, so a county's cells sit together in each block; [calc]), not all of Texas.
  These numbers are estimates and have not been measured on AWS.

## Phases

1. Infrastructure: the storage test, the build VM, and the scripts for the build and for the search box. Checkpoint
   with Linus: the share of kept cells and whether extra disk is needed.
2. The store build. Checkpoint.
3. Agent and app: `set_scope` kinds, change search tools, imagery by year, and the year slider (collapsed it shows
   one year; it expands on hover or click and retracts after about 3 s untouched), built on top of #229.
