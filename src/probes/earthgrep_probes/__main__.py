"""python -m earthgrep_probes train --concept solar_farm [--features l80 l320 n3] [--model mlp|logistic] [--seed N]
python -m earthgrep_probes ensemble --probes data/concepts/solar_farm/{a,b,c}/probe.json

Trains a concept probe (earthgrep_probes.train; default an MLP on l80, the best in feasibility test 11) on registry
footprints from all CONUS states except the validation and test states, picks its threshold on the validation states,
and writes data/concepts/{concept}/{version}/probe.json. ensemble averages the logits of probes trained on the same
data (e.g. several seeds) and re-chooses the threshold on their validation states. Evaluate it with:
  python -m earthgrep_eval registry --concept solar_farm --probe solar_farm --states TX NC CO
"""

import argparse
import sys

import geopandas as gpd

from earthgrep.concepts import Probe
from earthgrep.config import Settings
from earthgrep.features import BLOCKS, stream_level
from earthgrep.regions import state_shapes
from earthgrep.runlog import get_logger, run
from earthgrep_eval import registry_eval
from earthgrep_index.layerview import LayerView
from earthgrep_probes.train import train, validate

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
    t.add_argument(
        "--labels",
        choices=["uspvdb", "osm"],
        default="uspvdb",
        help="positives: the registry, or OpenStreetMap solar sites (labels osm; undated ones = operating)",
    )
    t.add_argument(
        "--osm-undated",
        choices=["operating", "dont-care"],
        default="operating",
        help="OSM sites without start_date (about half): positives, or neither positive nor negative",
    )
    t.add_argument(
        "--min-site-ha",
        type=float,
        default=0.0,
        help="smaller sites are neither positives nor negatives (OSM maps many sub-cell arrays)",
    )
    t.add_argument("--stream-missing", action="store_true", help="stream levels missing on disk (e.g. l40) from COGs")
    e = sub.add_parser("ensemble", help="average the logits of trained probes (e.g. several seeds)")
    e.add_argument("--probes", nargs="+", required=True, help="probe.json paths; same concept, features, data")
    e.add_argument("--target-precision", type=float, default=0.8)
    e.add_argument("--stream-missing", action="store_true", help="stream levels missing on disk (e.g. l40) from COGs")
    return p.parse_args(argv)


OSM_LABELS = "osm-solar"


def _labels(
    s: Settings, kind: str, concept: str, states: list[str], osm_undated: str = "operating"
) -> tuple[gpd.GeoDataFrame, str]:
    """(sites, name for the manifest). OSM: about half the sites have no start_date. "operating": they count as
    operating in the layer year (a 2025-26 build mapped without a date becomes a noisy positive); "dont-care": they are
    neither positives nor negatives (year = inf). Dated sites follow their start year."""
    if kind.startswith(OSM_LABELS) or kind == "osm":
        osm = registry_eval.load_osm(s.data_dir / "labels", states)
        osm["year"] = osm["year"].fillna(
            float("inf") if osm_undated == "dont-care" or "undated dont-care" in kind else 0
        )
        # OSM often maps every panel row (one site: 306k vertices; 2.3M in all, 4x USPVDB), which made buffering the
        # exclusion zones run out of memory. At 80 m cells only the array outline matters: close gaps < 40 m (rows
        # into blocks, as USPVDB draws footprints) and simplify to 10 m.
        eq = osm.geometry.to_crs(5070)
        osm["geometry"] = eq.buffer(20).buffer(-20).simplify(10).to_crs(4326)
        return osm, OSM_LABELS + (", undated dont-care" if osm_undated == "dont-care" else "")
    name = REGISTRIES[concept]
    files = sorted((s.data_dir / "labels" / name).glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"no {name} labels; run: python -m earthgrep_labels registry --name {name}")
    path = files[-1] if kind == name else s.data_dir / "labels" / name / kind
    return gpd.read_parquet(path), path.name


def _ensemble(args: argparse.Namespace, s: Settings) -> Probe:
    members = [Probe.load(p) for p in args.probes]
    ref = members[0].manifest
    for m in members[1:]:
        if m.manifest.get("states") != ref.get("states") or m.manifest.get("layer") != ref.get("layer"):
            raise ValueError(
                f"probe {m.version} was trained on other states or another layer than {members[0].version}"
            )
    layer_m = ref["layer"]
    manifest = {k: ref[k] for k in ("registry", "layer", "features", "states") if k in ref}
    manifest["ensemble_of"] = [m.version for m in members]
    probe = Probe.ensemble(members, manifest=manifest)
    probe.metrics = {"members": {m.version: m.metrics.get("cv_average_precision") for m in members}}
    shapes = state_shapes(s.cache_dir)
    registry, _ = _labels(s, ref["registry"], probe.concept, sorted(st for st in shapes if st not in NOT_CONUS))
    validate(
        probe, LayerView(s.layer_dir(layer_m["year"], layer_m["level_m"])), registry, shapes,
        ref["states"]["validation"], layer_m["year"], args.target_precision,
        fetch=stream_level if args.stream_missing else None,
    )  # fmt: skip
    return probe


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    s = Settings()
    with run():
        log.info("start", extra=vars(args))
        if args.cmd == "ensemble":
            probe = _ensemble(args, s)
            out = probe.save(s.data_dir / "concepts")
            log.info("written", extra={"path": str(out), "threshold": probe.threshold, "version": probe.version})
            print(out)
            return 0
        shapes = state_shapes(s.cache_dir)
        conus = sorted(st for st in shapes if st not in NOT_CONUS)
        kind = REGISTRIES[args.concept] if args.labels == "uspvdb" else args.labels
        registry, registry_name = _labels(s, kind, args.concept, conus, args.osm_undated)
        if args.min_site_ha > 0:
            # year = inf: never operating before the layer year, so not a positive, but still inside the exclusion zone
            # (no random or hard negatives on it) and don't-care when the threshold is chosen
            registry.loc[registry["area_ha"] < args.min_site_ha, "year"] = float("inf")
            registry_name += f", sites >= {args.min_site_ha:g} ha"
        held = set(args.test_states) | set(args.val_states)
        train_states = sorted(st for st in shapes if st not in NOT_CONUS | held)
        probe = train(
            args.concept, LayerView(s.layer_dir(args.year, args.level)), registry, shapes, train_states,
            args.val_states, args.test_states, args.year, registry_name, args.features, args.model, args.per_site,
            args.random_rate, args.hard_per_tile, args.target_precision, args.seed,
            fetch=stream_level if args.stream_missing else None,
        )  # fmt: skip
        out = probe.save(s.data_dir / "concepts")
        log.info("written", extra={"path": str(out), "threshold": probe.threshold, "version": probe.version})
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
