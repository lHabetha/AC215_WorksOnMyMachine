"""Multi-year change store jobs (docs/multiyear-change-store.md).

python -m earthgrep_search.history share s3://<data bucket> --out DIR    storage test (share.py)
"""

import argparse

from earthgrep.runlog import run
from earthgrep_search.history import build, share


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m earthgrep_search.history", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    share.add_parser(sub)
    build.add_parser(sub)
    args = p.parse_args(argv)
    with run():
        args.func(args)


if __name__ == "__main__":
    main()
