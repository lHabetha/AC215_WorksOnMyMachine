"""python -m earthgrep_ingest --year 2024 [--levels 320 80 20] [--bbox W S E N]

For every AEF tile intersecting the bbox: read each level from the COG overviews (earthgrep.aef.read_level) and
write int8 arrays to data/layers/{year}/l{level}/ with the tile transform and CRS. Storage format is [open]
(per-tile .npy vs per-zone Zarr, docs/decisions.md D4). Port from experiments/first-osm-tests/test6_airport_search.py,
which already reads every CONUS tile at l80.
"""

import argparse

from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run

log = get_logger("ingest")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_ingest")
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--levels", type=int, nargs="+", default=s.tiers.levels, help="cell sizes in metres")
    p.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"), help="WGS84; default CONUS")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("ingest: see src/ingest/README.md")


if __name__ == "__main__":
    main()
