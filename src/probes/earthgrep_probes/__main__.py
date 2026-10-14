"""python -m earthgrep_probes train --concept solar_farm [--features l80 l320 n3] [--model mlp|logistic] [--seed N]

Trains a concept probe (earthgrep_probes.train; default an MLP on l80, the best in feasibility test 11) on registry
footprints from all CONUS states except the validation and test states, picks its threshold on the validation states,
and writes data/concepts/{concept}/{version}/probe.json. Evaluate it with:
  python -m earthgrep_eval registry --concept solar_farm --probe solar_farm --states TX NC CO
"""

import argparse
import sys

import geopandas as gpd

from earthgrep.config import Settings
from earthgrep.features import BLOCKS, stream_level
from earthgrep.regions import state_shapes
from earthgrep.runlog import get_logger, run
from earthgrep_index.layerview import LayerView
from earthgrep_probes.train import train

log = get_logger("probes")
NOT_CONUS = {"AK", "HI", "PR", "DC"}
REGISTRIES = {"solar_farm": "uspvdb"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    s = Settings()
    p = argparse.ArgumentParser(prog="earthgrep_probes")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train", help="train and validate one concept probe")
    t.add_argument("--concept", required=True, choices=sorted(REGISTRIES))
    t.add_argument("--year", type=int, default=s.years[0])
    t.add_argument("--level", type=int, default=s.ann_m)
    t.add_argument("--test-states", nargs="+", default=["TX", "NC", "CO"], help="never used for training or tuning")
    t.add_argument("--val-states", nargs="+", default=["GA", "NM"], help="used only to choose the threshold")
    t.add_argument("--per-site", type=int, default=50, help="max positive cells per registry site")
    t.add_argument("--random-rate", type=float, default=2e-4, help="share of cells drawn as random negatives")
    t.add_argument("--hard-per-tile", type=int, default=100, help="max hard negatives per tile")
    t.add_argument("--target-precision", type=float, default=0.8)
    t.add_argument("--features", nargs="+", default=["l80"], choices=BLOCKS, help="feature blocks (earthgrep.features)")
    t.add_argument("--model", choices=["logistic", "mlp"], default="mlp", help="mlp: best in test 11")
    t.add_argument("--seed", type=int, default=0, help="sampling and model initialisation")
    t.add_argument("--stream-missing", action="store_true", help="stream levels missing on disk (e.g. l40) from COGs")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run():
        log.info("start", extra=vars(args))
        name = REGISTRIES[args.concept]
        files = sorted((s.data_dir / "labels" / name).glob("*.parquet"))
        if not files:
            raise FileNotFoundError(f"no {name} labels; run: python -m earthgrep_labels registry --name {name}")
        registry = gpd.read_parquet(files[-1])
        shapes = state_shapes(s.cache_dir)
        held = set(args.test_states) | set(args.val_states)
        train_states = sorted(st for st in shapes if st not in NOT_CONUS | held)
        probe = train(
            args.concept, LayerView(s.layer_dir(args.year, args.level)), registry, shapes, train_states,
            args.val_states, args.test_states, args.year, files[-1].name, args.features, args.model, args.per_site,
            args.random_rate, args.hard_per_tile, args.target_precision, args.seed,
            fetch=stream_level if args.stream_missing else None,
        )  # fmt: skip
        out = probe.save(s.data_dir / "concepts")
        log.info("written", extra={"path": str(out), "threshold": probe.threshold, "version": probe.version})
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
