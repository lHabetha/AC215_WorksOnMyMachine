"""python -m earthgrep_probes train --concept solar_farm --year 2024

Logistic-regression probe on the 64-d vectors (docs/CONTEXT.md 5.5) from OSM positives plus random and hard
negatives; writes data/concepts/{concept}/{version}/probe.json with metrics. W&B logging and a Vertex AI pipeline
come in MS3.
"""

import argparse

from earthgrep.runlog import get_logger, run

log = get_logger("probes")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="earthgrep_probes")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train", help="train and evaluate one concept probe")
    t.add_argument("--concept", required=True)
    t.add_argument("--year", type=int, default=2024)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("probes: see src/probes/README.md")


if __name__ == "__main__":
    main()
