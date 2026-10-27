"""python -m earthgrep_labels registry --name uspvdb  |  osm --states TX NC CO  |  seeds --concept solar_farm

registry: download and normalise one registry into data/labels/{name}/{version}.parquet (GeoParquet, WGS84).
  uspvdb is implemented (earthgrep_labels.uspvdb); eia860, faa and msha are not yet.
osm: ground-mounted solar sites per state from Geofabrik extracts (earthgrep_labels.osm) into
  data/labels/osm/solar/{state}.parquet, a second truth set next to USPVDB.
seeds: Geofabrik us-latest.osm.pbf -> osmium tags-filter -> seed places per concept in data/labels/osm/{concept}/
  (not implemented yet). Overpass only for small interactive seed queries (experiments/first-osm-tests/osm.py).
"""

import argparse
import sys

from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run
from earthgrep_labels import osm, uspvdb

log = get_logger("labels")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="earthgrep_labels")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("seeds", help="OSM extract -> seed places for one concept (not implemented yet)")
    a.add_argument("--concept", required=True)
    b = sub.add_parser("registry", help="download and normalise one registry")
    b.add_argument("--name", required=True, choices=["uspvdb", "eia860", "faa", "msha"])
    o = sub.add_parser("osm", help="ground-mounted solar sites from Geofabrik state extracts")
    o.add_argument("--states", nargs="+", required=True, choices=sorted(osm.STATE_SLUGS), help="e.g. TX NC CO")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run():
        log.info("start", extra=vars(args))
        if args.cmd == "osm":
            for st in args.states:
                log.info("written", extra={"path": str(osm.build(s.cache_dir, s.data_dir / "labels", st))})
            return 0
        if args.cmd == "registry" and args.name == "uspvdb":
            out = uspvdb.build(s.cache_dir, s.data_dir / "labels")
            log.info("written", extra={"path": str(out)})
            return 0
        what = args.name if args.cmd == "registry" else args.concept
        raise NotImplementedError(f"labels {args.cmd} {what}: see src/labels/README.md")


if __name__ == "__main__":
    sys.exit(main())
