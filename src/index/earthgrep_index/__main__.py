"""python -m earthgrep_index build --year 2024 [--level 80] [--factory 'IVF16384_HNSW32,PQ32'] [--niter 10]

Builds a FAISS index per UTM zone over data/layers/{year}/l{level}/ and writes
data/index/{year}/l{level}/{factory slug}/ (docs/decisions.md D3). {nlist} is filled in per zone (~4 * sqrt(n)).
"""

import argparse
import sys

from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run
from earthgrep_index import ann
from earthgrep_index.backend import index_dir
from earthgrep_index.layerview import LayerView

log = get_logger("index")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_index")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the FAISS index for one year and level")
    b.add_argument("--year", type=int, default=s.years[0])
    b.add_argument("--level", type=int, default=s.ann_m, help="cell size in metres (default: ANN tier)")
    b.add_argument("--factory", default=s.index_factory, help="FAISS factory string; {nlist} = auto per zone")
    b.add_argument("--niter", type=int, default=ann.KMEANS_NITER, help="k-means iterations for the IVF centroids")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run():
        layer = LayerView(s.layer_dir(args.year, args.level))
        out = index_dir(s, args.year, args.level, args.factory)
        log.info("build", extra={"tiles": len(layer.tiles), "valid": layer.n_valid, "out": str(out)})
        manifest = ann.build(layer, out, args.factory, niter=args.niter)
        log.info("built", extra={"seconds": manifest["seconds"], "zones": len(manifest["zones"])})
    return 0


if __name__ == "__main__":
    sys.exit(main())
