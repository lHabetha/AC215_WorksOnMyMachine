"""python -m earthgrep_index build --year 2024 [--level 80]

Builds the ANN index for one year and level from data/layers/{year}/l{level}/ and writes it to
data/index/{year}/l{level}/ (DVC-tracked). Not implemented yet: library choice is [open] (docs/decisions.md D3).
"""

import argparse

from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run

log = get_logger("index")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_index")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the ANN index for one year and level")
    b.add_argument("--year", type=int, required=True)
    b.add_argument("--level", type=int, default=s.tiers.ann_m, help="cell size in metres (default: ANN tier)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("index build: see src/index/README.md")


if __name__ == "__main__":
    main()
