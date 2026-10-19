"""python -m earthgrep_eval --concept solar_farm --state TX [--k 100]

Runs a search for a concept on a held-out state and scores it against the registry for that concept:
precision@k with k = min(100, true sites in the region), recall, count vs registry (MS1 success criteria).
Every number is tied to coordinates, chips and map links (earthgrep.links) so it can be checked by hand.
"""

import argparse

from earthgrep.runlog import get_logger, run

log = get_logger("eval")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="earthgrep_eval")
    p.add_argument("--concept", required=True)
    p.add_argument("--state", required=True, help="held-out US state, e.g. TX")
    p.add_argument("--k", type=int, default=100)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("eval: see src/eval/README.md")


if __name__ == "__main__":
    main()
