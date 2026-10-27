"""python -m earthgrep_eval ann --year 2024 --level 80 [--region california] [--factories ...] [--nprobe ...]
python -m earthgrep_eval registry --concept solar_farm --states TX NC CO [--probe solar_farm] [--truth uspvdb|osm|union]
    [--ann K [--ann-nprobe N] [--ann-region] [--ann-recall]]

ann: recall/latency benchmark of FAISS indexes against exact search (earthgrep_eval.ann_bench, feasibility test 7).
registry: precision@k (k = min(100, true sites)), recall by site size and counts of a solar search per state, scored on
objects against USPVDB, OpenStreetMap or both (earthgrep_eval.registry_eval, docs/decisions.md D11; tests 8-10).
Default query: mean of the test-4 seeds; --probe scores a trained concept probe instead. Every reported false positive
comes with coordinates, a chip and a map link so it can be checked by hand. --ann K answers a linear probe through the
FAISS index instead of an exact scan (only the K best cells exist for the search; feasibility test 12).
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from earthgrep.concepts import Probe, latest
from earthgrep.config import Settings
from earthgrep.objects import DEFAULT_RULES
from earthgrep.regions import REGIONS, state_shapes, tiles_in
from earthgrep.runlog import get_logger, run
from earthgrep_eval import ann_bench, registry_eval
from earthgrep_index.backend import Backend, index_root
from earthgrep_index.backend import load as load_backend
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
    r.add_argument("--truth", choices=registry_eval.TRUTHS, default="uspvdb", help="sites counted as correct")
    r.add_argument("--probe", help="concept name (latest trained probe) or path to probe.json; default: mean of seeds")
    r.add_argument(
        "--ann", type=int, metavar="K", help="linear probe only: score just the K best cells of the FAISS index"
    )
    r.add_argument("--ann-nprobe", type=int, default=s.index_nprobe, help="IVF lists searched per zone")
    r.add_argument("--ann-rerank", type=int, default=s.index_rerank, help="exact re-rank of rerank x K candidates")
    r.add_argument("--ann-region", action="store_true", help="--ann per state, restricted to the state's tiles")
    r.add_argument(
        "--ann-recall", action="store_true", help="also scan exactly and report the ANN's recall of the top K"
    )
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


def _ann(
    args: argparse.Namespace, backend: Backend, layer: LayerView, probe: Probe, tile_nos: list[int] | None = None
) -> tuple[registry_eval.Scorer, dict]:
    """Scorer limited to the FAISS top K for a linear probe (over the layer, or a region's tiles), plus timing and
    optionally recall against an exact scan of the same cells."""
    t0 = time.time()
    scorer, hits = registry_eval.ann_scorer(layer, lambda q, k: backend.search(q, k, tile_nos), probe, args.ann)
    info: dict = {
        "k": args.ann,
        "nprobe": args.ann_nprobe,
        "rerank": args.ann_rerank,
        "tiles": len(tile_nos) if tile_nos is not None else len(layer.tiles),
        "seconds": round(time.time() - t0, 1),
        "returned": len(hits.ids),
    }
    if args.ann_recall:
        # The ANN's hits carry exact scores (re-ranked), so recall@j = share of the exact top j among them: hits scoring
        # at least the exact j-th best score (ties aside).
        w, _ = probe.linear_weights()
        q = w / np.linalg.norm(w)
        t0 = time.time()
        top = registry_eval.exact_top_scores(layer, q, args.ann, tile_nos=tile_nos)
        got = np.sort(layer.exact_scores(q, hits.ids))[::-1]
        info["exact_seconds"] = round(time.time() - t0, 1)
        for j in sorted({100, 1000, 10_000, 100_000, 1_000_000, args.ann}):
            if j <= min(args.ann, len(top)):
                info[f"recall_at_{j}"] = round(float((got[:j] >= top[j - 1]).sum()) / j, 4)
    log.info("ann", extra=info)
    return scorer, info


def _registry(args: argparse.Namespace, s: Settings, run_id: str) -> int:
    registry, truth_label = registry_eval.load_truth(s.data_dir / "labels", args.truth, args.states)
    layer = LayerView(s.layer_dir(args.year, args.level))
    shapes = state_shapes(s.cache_dir)
    meta: dict = {"run_id": run_id, "args": vars(args), "truth": truth_label}
    scorers: dict[str, registry_eval.Scorer] = {}  # per-state scorers (region-restricted ANN) override `scorer`
    if args.probe:
        path = Path(args.probe) if args.probe.endswith(".json") else latest(s.data_dir / "concepts", args.probe)
        probe = Probe.load(path)
        scorer = registry_eval.probe_scorer(layer, probe)
        if args.ann:
            if not probe.is_linear or probe.features != ["l80"]:
                raise ValueError("--ann needs a logistic probe on l80 (its weight vector is the query)")
            backend = load_backend(s, args.year, args.level, "faiss", nprobe=args.ann_nprobe, rerank=args.ann_rerank)
            meta["ann"] = {"factory": s.index_factory, "region": args.ann_region}
            if args.ann_region:  # one search per state, restricted to its tiles
                for st in args.states:
                    scorers[st], meta["ann"][st] = _ann(
                        args, backend, layer, probe, registry_eval.tiles_for(layer, shapes[st])
                    )
            else:
                scorer, meta["ann"]["national"] = _ann(args, backend, layer, probe)
        rules, seed_points, count_at = registry_eval.PROBE_RULES, [], round(probe.threshold_logit, 4)
        thresholds = tuple(sorted({0.0, 2.0, count_at}))  # logits: p = 0.5, 0.88, probe threshold
        where = "per state" if args.ann_region else "national"
        title = f"probe {probe.concept}@{probe.version}" + (f", ANN top {args.ann:,} cells {where}" if args.ann else "")
        query = (
            "Score = probe logit (log-odds); objects = cells within 0.5 probability of the peak; "
            f"counts at the probe threshold p = {probe.threshold:.6g} (logit {count_at:g})."
        )
        meta |= {"probe": str(path), "probe_version": probe.version}
    else:
        q, used = registry_eval.prototype(layer, ann_bench.TEST4_SEEDS)
        scorer = registry_eval.cosine_scorer(layer, q)
        seed_points = [(lat, lon) for name, lat, lon in ann_bench.TEST4_SEEDS if name in used]
        rules, count_at, thresholds = DEFAULT_RULES, 0.9, registry_eval.COUNT_THRESHOLDS
        title = f"mean of {len(used)} seeds"
        query = f"Score = cosine to the mean of the test-4 seeds ({', '.join(used)}); objects as in tests 5-6."
        meta |= {"seeds": used}
    results = [
        registry_eval.evaluate_state(
            layer,
            scorers.get(st, scorer),
            st,
            shapes[st],
            registry,
            args.year,
            seed_points,
            args.k_max,
            rules,
            thresholds,
        )
        for st in args.states
    ]
    out = s.data_dir / "runs" / run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(meta | {"states": results}, indent=1))
    report = registry_eval.report_md(results, title, query, args.year, args.level, count_at, truth_label)
    (out / "report.md").write_text(report)
    log.info("written", extra={"dir": str(out)})
    print(out / "report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
