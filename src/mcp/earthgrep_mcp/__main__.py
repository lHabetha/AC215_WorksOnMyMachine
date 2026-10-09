"""python -m earthgrep_mcp

MCP server (MS3) exposing the public API as tools: find_similar, search, list_concepts, query, export.
It calls the api service over HTTP and never reads layers directly. Add the `mcp` SDK dependency when implementing.
"""

import argparse

from earthgrep.runlog import get_logger, run

log = get_logger("mcp")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="earthgrep_mcp")
    p.add_argument("--api-url", default="http://localhost:9000")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    with run():
        log.info("start", extra=vars(args))
        raise NotImplementedError("mcp: see src/mcp/README.md")


if __name__ == "__main__":
    main()
