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
  from the first prefix with a finished build) and `EARTHGREP_HISTORY_STORE_KEY` (empty: newest run under
  `history/build/`). History-sync writes the key it copied into the copy's `SOURCE` file.
- **Test switch.** `EARTHGREP_COLD_FROM_S3=1` (search service) reads the cold countries' 40 m regions and change-store
  regions from S3 even while their files are still on the NVMe. Use it to test the slow path before deleting files.

## Switching to the 2025 recluster (one deploy plus a copy)

1. Put the new prefixes into `sources.env`: `EARTHGREP_INDEX_PREFIXES=history/recluster/2025-v1/index index` and
   `EARTHGREP_HISTORY_STORE_KEY=history/recluster/store-2025-v1/store`. Update the agent's region files
   (`src/tools/earthgrep_tools/data/`) for the new countries in the same PR.
2. `infra/aws/search/deploy.sh` (installs the sync scripts and the settings).
3. Copy the new hot data next to what serves now: `sudo /opt/earthgrep/index-sync.sh --keep-ready` on the box, then
   `sudo systemctl restart history-sync` (it removes the old store first: change searches pause during the copy).
4. Restart search (`docker compose restart search`): it loads the newest build directory of each layer.
5. Only then delete the old builds' directories from the NVMe.

Open: older years of the new countries live in supplement builds (`history/recluster/supp/index/`); joining them to
each year's layer is a follow-up.
