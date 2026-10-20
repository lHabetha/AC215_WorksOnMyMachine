# ingest

> **MS2 status: not in the serving path.** MS1-era tool for per-level layers on disk; the MS2 index build (`src/index/earthgrep_index/clusters/`) reads the AEF COGs itself. It stays for reference and for MS3; the live MS2 system is described in [`docs/ms2/README.md`](../../docs/ms2/README.md).

**Milestone:** MS2

Reads the AEF COGs once and writes the per-level layers the search tiers use.

## Inputs and outputs

- **In:** AEF COGs from the Source Cooperative HTTPS mirror (no login, range reads), selected through the tile index `aef_index.parquet` (cached in `data/cache/`). Each level is read straight from the COG's internal overview (`earthgrep.aef.read_level`).
- **Out:** `data/layers/{year}/l{level}/{zone}/{tile_id}.npy` (int8, H×W×64) and `.json` (`earthgrep.layers.TileMeta`). Format: `docs/decisions.md` D4.

Disk per tile: l320 4 MB, l80 64 MB, l40 256 MB, l20 1 GB. CONUS has 1,924 tiles touching its bounding box (about 123 GB at l80).

## Run

```bash
uv run python -m earthgrep_ingest --region topaz --levels 320 80          # 8 tiles, ~1 min: development
uv run python -m earthgrep_ingest --region conus --levels 320 80 --workers 8
uv run python -m earthgrep_ingest --bbox -120.5 35 -119.5 36 --dry-run    # list tiles only
```

Resumable: tiles whose `.json` exists are skipped, so after a failure just run the same command again. A failed tile is logged and counted, and the exit code is 1.

## Status

Works for any region and level. Measured on CONUS 2024 at l320 + l80 with 8 readers: see `docs/feasibility.md` test 7.

## Open

Ingest of the fine tier (l20 stored vs l10 on demand, D3). Not in the MS2 path: the MS2 index build reads the COGs itself, and MS2 does not use DVC (`data/README.md`).
