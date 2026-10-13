"""python -m earthgrep_ingest --year 2024 [--levels 320 80] [--region conus | --bbox W S E N | --states TX NC]
                             [--workers 4] [--source sourcecoop | gcs]

For every AEF tile touching the region: read each level from the COG overviews (Source Cooperative HTTPS mirror by
default; --source gcs reads Google's bucket anonymously over HTTPS, the fast choice on a GCP VM in us-central1)
and write data/layers/{year}/l{level}/{zone}/{tile_id}.npy + .json (format: earthgrep.layers, docs/decisions.md D4).
Resumable: tiles already on disk are skipped, so re-running after a failure only fetches what is missing.
Disk per tile: l320 4 MB, l80 64 MB, l40 256 MB, l20 1 GB.
"""

import argparse
import sys

from shapely.ops import unary_union

from earthgrep.aef import INDEX_SOURCES
from earthgrep.config import Settings
from earthgrep.regions import REGIONS, state_shapes
from earthgrep.runlog import get_logger, run
from earthgrep_ingest.run import ingest, select_land_tiles, select_shape_tiles, select_tiles

LAND = "conus-land"  # a shape, not a box: US land inside the CONUS box (earthgrep.regions.conus_land)

log = get_logger("ingest")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_ingest")
    p.add_argument("--year", type=int, default=s.years[0])
    p.add_argument("--levels", type=int, nargs="+", default=[320, s.ann_m], help="cell sizes in metres")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--region", choices=[*sorted(REGIONS), LAND], default="conus")
    where.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"), help="WGS84")
    where.add_argument("--states", nargs="+", help="tiles touching these states' outlines, e.g. TX NC CO")
    p.add_argument("--source", choices=sorted(INDEX_SOURCES), default="sourcecoop", help="which copy of the COGs")
    p.add_argument("--workers", type=int, default=4, help="parallel tile reads")
    p.add_argument("--limit", type=int, help="only the first N tiles (development)")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="list the tiles and exit")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run():
        if args.states:
            shape = unary_union([state_shapes(s.cache_dir)[st] for st in args.states])
            jobs = select_shape_tiles(s.cache_dir, args.year, shape, args.source)[: args.limit]
            where = {"states": args.states}
        elif args.bbox is None and args.region == LAND:
            jobs = select_land_tiles(s.cache_dir, args.year, args.source)[: args.limit]
            where = LAND
        else:
            where = tuple(args.bbox) if args.bbox else REGIONS[args.region]
            jobs = select_tiles(s.cache_dir, args.year, where, args.source)[: args.limit]
        log.info("tiles selected", extra={"n": len(jobs), "region": where, "year": args.year, "source": args.source})
        if args.dry_run:
            for j in jobs:
                print(j.zone, j.tile_id)
            return 0
        stats = ingest(jobs, args.year, args.levels, s.layer_dir, workers=args.workers, overwrite=args.overwrite)
        return 1 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
