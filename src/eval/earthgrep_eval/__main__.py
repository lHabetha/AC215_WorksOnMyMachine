"""python -m earthgrep_eval ann --year 2024 --level 80 [--factories ...] [--nprobe 8 32 128] [--rerank 0 10]
python -m earthgrep_eval registry --concept solar_farm --state TX [--k 100]

ann: recall/latency benchmark of FAISS indexes against exact search (earthgrep_eval.ann_bench, feasibility test 7).
registry: (not implemented yet) a search for a concept on a held-out state scored against the registry for that
concept: precision@k with k = min(100, true sites in the region), recall, count vs registry (MS1 success criteria).
Every number is tied to coordinates, chips and map links (earthgrep.links) so it can be checked by hand.
"""

import argparse
import json
import sys

import geopandas as gpd

from earthgrep.config import Settings
from earthgrep.regions import REGIONS, state_shapes, tiles_in
from earthgrep.runlog import get_logger, run
from earthgrep_eval import ann_bench, registry_eval
from earthgrep_index.backend import index_root
from earthgrep_index.layerview import LayerView

log = get_logger("eval")
DEFAULT_FACTORIES = ["IVF16384_HNSW32,PQ16", "IVF16384_HNSW32,PQ32", "IVF16384_HNSW32,SQ8"]  # test 7


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ann", help="ANN recall/latency benchmark against exact search")
    a.add_argument("--year", type=int, default=s.years[0])
    a.add_argument("--level", type=int, default=s.ann_m)
    a.add_argument("--region", choices=sorted(REGIONS), help="only tiles touching this region (default: whole layer)")
    a.add_argument("--factories", nargs="+", default=DEFAULT_FACTORIES)
    a.add_argument("--nprobe", type=int, nargs="+", default=[8, 32, 128])
    a.add_argument("--rerank", type=int, nargs="+", default=[0, 10])
    a.add_argument("--k", type=int, nargs="+", default=[100, 1000])
    a.add_argument("--queries", type=int, default=100, help="random query cells (plus the named test-4 seeds)")
    a.add_argument("--niter", type=int, default=10, help="k-means iterations for the IVF centroids")
    a.add_argument("--rebuild", action="store_true", help="rebuild indexes that already exist")
    a.add_argument("--no-mmap", dest="mmap", action="store_false", help="read indexes into RAM instead of mapping them")
    r = sub.add_parser("registry", help="precision/recall of a concept search per state against a registry")
    r.add_argument("--concept", required=True, choices=["solar_farm"], help="solar_farm is scored against USPVDB")
    r.add_argument("--states", nargs="+", required=True, help="postal codes, e.g. TX NC CO")
    r.add_argument("--year", type=int, default=s.years[0])
    r.add_argument("--level", type=int, default=s.ann_m)
    r.add_argument("--k-max", type=int, help="deepest rank scored (default max(1000, 3 x true sites))")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run() as run_id:
        log.info("start", extra=vars(args))
        if args.cmd == "registry":
            return _registry(args, s, run_id)
        tile_ids = None
        root = index_root(s, args.year, args.level)
        if args.region:
            tile_ids = [t.tile_id for t in tiles_in(s.cache_dir, args.year, REGIONS[args.region])]
            root = root / f"region-{args.region}"  # indexes over a subset never mix with whole-layer ones
        layer = LayerView(s.layer_dir(args.year, args.level), tile_ids)
        res = ann_bench.run_benchmark(
            layer,
            root,
            args.factories,
            args.nprobe,
            args.rerank,
            args.k,
            args.queries,
            rebuild=args.rebuild,
            niter=args.niter,
            mmap=args.mmap,
        )
        out = s.data_dir / "runs" / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "results.json").write_text(json.dumps(res | {"run_id": run_id, "args": vars(args)}, indent=1))
        (out / "report.md").write_text(ann_bench.report_md(res))
        log.info("written", extra={"dir": str(out)})
        print(out / "report.md")
    return 0


def _registry(args: argparse.Namespace, s: Settings, run_id: str) -> int:
    files = sorted((s.data_dir / "labels" / "uspvdb").glob("*.parquet"))
    if not files:
        raise FileNotFoundError("no USPVDB labels; run: python -m earthgrep_labels registry --name uspvdb")
    registry = gpd.read_parquet(files[-1])
    layer = LayerView(s.layer_dir(args.year, args.level))
    q, used = registry_eval.prototype(layer, ann_bench.TEST4_SEEDS)
    seed_points = [(lat, lon) for name, lat, lon in ann_bench.TEST4_SEEDS if name in used]
    shapes = state_shapes(s.cache_dir)
    results = [
        registry_eval.evaluate_state(layer, q, st, shapes[st], registry, args.year, seed_points, args.k_max)
        for st in args.states
    ]
    out = s.data_dir / "runs" / run_id
    out.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": run_id, "args": vars(args), "registry": files[-1].name, "seeds": used}
    (out / "results.json").write_text(json.dumps(meta | {"states": results}, indent=1))
    (out / "report.md").write_text(registry_eval.report_md(results, used, args.year, args.level))
    log.info("written", extra={"dir": str(out)})
    print(out / "report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
