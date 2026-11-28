# Hot and cold tiers

Status: built 26 Nov 2026 (Linus: "using S3 is the right thing"; nothing in S3 is ever deleted for this).

The search box NVMe holds the **hot** countries: the US and 26 European countries
(`src/common/earthgrep/data/hot_countries.txt`). Every other region of the index is **cold**: Canada and Latin
America today. Cold regions stay searchable. Their files live in S3 only, and a search there downloads what it reads
first, so it takes longer. The agent says so ("outside the default area"), and the scope line in the app ends in
"· slower: outside the default area".

## What reads what

| Data | Hot regions | Cold regions |
|---|---|---|
| Newest year, 40 m (`l40-2025`) | NVMe | S3, fetched page by page into the mirror (`.remote/l40-2025/<build>/`) |
| Every year, 320 m | NVMe (whole layers: small; they give cold regions' extents for polygons) | NVMe |
| Older years, 40 m | S3 on demand (as before) | S3 on demand (as before) |
| Change store | NVMe (`/mnt/index/history/current`) | S3 on demand (`.remote/history/<build>/`) |

All S3 reads share one cache on the NVMe (`EARTHGREP_MIRROR_MAX_GB`, 200 GB, least recently used pages evicted).

## How it works

- **Data driven.** The search service treats a region as cold when its file is not on the NVMe
  (`earthgrep_search.app.State.load_local`, `HistoryStore`). It needs no list for that, so the box works the same
  before and after the cold files leave the NVMe, and after a stop/start.
- **Budget.** Cell counts are per region and per cluster (`{REGION}.offsets`), and a search counts only the cells of
  its own regions. A cluster whose cells are all in Brazil adds 0 cells to a US search, so cold or missing regions
  never use up a hot search's budget.
- **Sync at boot.** `infra/aws/search/vm/index-sync.sh` copies only the hot countries' 40 m `.bin` files and the whole
  320 m layers. `vm/history-sync.sh` copies only the hot countries' store files and counts only those in its room
  check. Both are installed from the deployed checkout at every `infra/aws/search/deploy.sh`.
- **Sources.** `infra/aws/search/sources.env` says where builds come from: `EARTHGREP_INDEX_PREFIXES` (each layer
  from the first prefix with a finished build; see "Supplement builds") and `EARTHGREP_HISTORY_STORE_KEY` (empty: newest run under
  `history/build/`). History-sync writes the key it copied into the copy's `SOURCE` file.
- **Test switch.** `EARTHGREP_COLD_FROM_S3=1` (search service) reads the cold countries' 40 m regions and change-store
  regions from S3 even while their files are still on the NVMe. Use it to test the slow path before deleting files.

## Switching to the 2025 recluster (one deploy plus a copy)

Since 27 Nov 2026 one command does steps 2–4 below: `infra/aws/search/deploy.sh switch` (deploys origin/main, then
runs `vm/switch.sh` on the box as the unit `eg-switch` for a few hours; `deploy.sh status` shows its log). The run
uses `history/recluster/2025-v3/` and `store-2025-v3/` (run v3, `docs/ms5/recluster.md`).

1. Put the new prefixes into `sources.env`:
   `EARTHGREP_INDEX_PREFIXES="history/recluster/2025-v1/index index history/recluster/supp/index"` and
   `EARTHGREP_HISTORY_STORE_KEY=history/recluster/store-2025-v1/store`. Update the agent's region files
   (`src/tools/earthgrep_tools/data/`) for the new countries in the same PR.
2. `infra/aws/search/deploy.sh` (installs the sync scripts and the settings).
3. Copy the new hot data next to what serves now: `sudo /opt/earthgrep/index-sync.sh --keep-ready` on the box, then
   `sudo systemctl restart history-sync` (it removes the old store first: change searches pause during the copy).
4. Restart search (`docker compose restart search`): it loads the newest build directory of each layer.
5. Only then delete the old builds' directories from the NVMe.

## Supplement builds (older years of the new countries)

The recluster's step 20 builds the years 2017–2024 of the countries added on 26 Nov 2026 as separate builds under
`history/recluster/supp/index/l{40,320}-<year>/<build>/`, each with the same `centroids.f32` as that year's live build.
One year is the live build plus its supplement:

- **Search service** (`earthgrep_search.remote.layer_sources`): for each layer, the newest build under every prefix of
  `EARTHGREP_INDEX_PREFIXES`, in order. The first is the layer's own build. A later one with the same centroids
  (manifest `sha256` of `centroids.f32`, else the file itself) adds the regions the earlier ones lack. A later one
  with other centroids is left out, so the old 2025 index never mixes into the reclustered one. The S3 mirror of the
  layer lists all regions, reads each file from the build it came from, and records that in `.sources.json`. A
  supplement that appears later is joined at the next start; pages already in the mirror stay.
- **index-sync** (320 m layers and the newest 40 m layer): copies the layer's own build, then the supplement's files
  into the same directory, and adds its regions to that `manifest.json` (the original stays in S3).
- Put the supplement prefix **last**, so the live build stays each older year's own build (same mirror directory,
  so the pages already cached stay).

## NVMe cleanup and the RAM question (28 Nov 2026)

- `infra/aws/search/deploy.sh prune [--dry-run]` removes the index builds on the NVMe that search no longer serves
  (`vm/prune-builds.sh`: per layer it keeps the build `resolve_build_dir` picks). They stay in S3. After the recluster
  switch this frees the old 2025 40 m build (about 2 TB). S3 is not touched.
- GET /health has `memory` (`earthgrep_search.memload`): the box's RAM and page cache (the active part is the hot
  working set), the search container's process memory, and per /v1/ request the time, disk reads, major page faults
  and how many requests ran at once. `fit_64gb` adds process memory, hot page cache and 8 GB for the OS, against the
  64 GB of an i7ie.2xlarge. `infra/aws/app/search-health.sh` (ops step `deploy status`) prints it. Linus, 28 Nov: no
  smaller box for now; decide later from these numbers.
