"""python -m earthgrep_labels seeds --concept solar_farm   |   python -m earthgrep_labels registry --name uspvdb

seeds: Geofabrik us-latest.osm.pbf -> osmium tags-filter -> GeoParquet of seed places per concept in
data/labels/osm/{concept}/. Overpass only for small interactive seed queries (experiments/first-osm-tests/osm.py).
registry: USPVDB / EIA-860 / FAA / MSHA -> data/labels/{name}/ truth tables for evaluation.
"""

import argparse

from earthgrep.runlog import get_logger, run

log = get_logger("labels")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="earthgrep_labels")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("seeds", help="OSM extract -> seed places for one concept")
    a.add_argument("--concept", required=True)
    b = sub.add_parser("registry", help="download and normalise one registry")
    b.add_argument("--name", required=True, choices=["uspvdb", "eia860", "faa", "msha"])
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("labels: see src/labels/README.md")


if __name__ == "__main__":
    main()
