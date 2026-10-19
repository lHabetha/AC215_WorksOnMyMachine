"""python -m earthgrep_ingest --year 2024 [--levels 320 80] [--region conus | --bbox W S E N] [--workers 4]

For every AEF tile touching the region: read each level from the COG overviews (Source Cooperative HTTPS mirror)
and write data/layers/{year}/l{level}/{zone}/{tile_id}.npy + .json (format: earthgrep.layers, docs/decisions.md D4).
Resumable: tiles already on disk are skipped, so re-running after a failure only fetches what is missing.
Disk per tile: l320 4 MB, l80 64 MB, l40 256 MB, l20 1 GB.
"""

import argparse
import sys

from earthgrep.config import Settings
from earthgrep.regions import REGIONS
from earthgrep.runlog import get_logger, run
from earthgrep_ingest.run import ingest, select_tiles

log = get_logger("ingest")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_ingest")
    p.add_argument("--year", type=int, default=s.years[0])
    p.add_argument("--levels", type=int, nargs="+", default=[320, s.ann_m], help="cell sizes in metres")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--region", choices=sorted(REGIONS), default="conus")
    where.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"), help="WGS84")
    p.add_argument("--workers", type=int, default=4, help="parallel tile reads")
    p.add_argument("--limit", type=int, help="only the first N tiles (development)")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="list the tiles and exit")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    bbox = tuple(args.bbox) if args.bbox else REGIONS[args.region]
    with run():
        jobs = select_tiles(s.cache_dir, args.year, bbox)[: args.limit]
        log.info("tiles selected", extra={"n": len(jobs), "bbox": bbox, "year": args.year})
        if args.dry_run:
            for j in jobs:
                print(j.zone, j.tile_id)
            return 0
        stats = ingest(jobs, args.year, args.levels, s.layer_dir, workers=args.workers, overwrite=args.overwrite)
        return 1 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
