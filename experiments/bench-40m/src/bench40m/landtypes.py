"""Phase F4: the "land-type map" of a clustering: per cluster its size and a few example cells to look at.

    python -m bench40m.landtypes --train-run RUN --k 4096 [--level 40 --n 3 --seed 0 --data-dir /mnt/data]

Examples are random members (fixed seed) taken from the cluster-ordered layout written by `clusters assign`
(order-1.npy, offsets-1.npy: each cell under its nearest centroid), so no pass over the layer is needed. Each comes
with lat/lon and a Google Maps link to check it by eye. Centroids are not copied: the training run's
centroids-k{k}.npy holds them, row = cluster id.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from bench40m import clusters, firstpass, runinfo
from bench40m.fsweep import check_assignment
from earthgrep.config import Settings
from earthgrep.links import gmaps_link
from earthgrep_index.layerview import LayerView


def examples(order: np.ndarray, offsets: np.ndarray, n: int, seed: int) -> list[dict]:
    """Per cluster: size and up to n member ranks drawn without replacement (all members of smaller clusters)."""
    rng = np.random.default_rng(seed)
    out = []
    for c in range(len(offsets) - 1):
        lo, size = int(offsets[c]), int(offsets[c + 1] - offsets[c])
        if size <= n:
            ranks = np.asarray(order[lo : lo + size])
        else:
            ranks = np.asarray(order[lo + rng.choice(size, n, replace=False)])
        out.append({"cluster": c, "size": size, "ranks": [int(r) for r in ranks]})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--train-run", required=True)
    p.add_argument("--k", type=int, default=4096)
    p.add_argument("--n", type=int, default=3, help="example cells per cluster")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    args = p.parse_args()
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    work = clusters.work_dir(args.data_dir, args.level, args.k)
    check_assignment(work, args.train_run, args.k, layer.n_valid, args.level)
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "landtypes")
    rows = examples(np.load(work / "order-1.npy", mmap_mode="r"), np.load(work / "offsets-1.npy"), args.n, args.seed)
    vi = firstpass.valid_index_cached(layer, firstpass.valid_index_path(args.data_dir, args.level))
    ranks = np.array([r for row in rows for r in row["ranks"]], np.int64)
    tiles, offs = firstpass.rank_to_cell(vi, ranks)
    lat, lon = layer.latlon((tiles.astype(np.int64) << 32) | offs)
    i = 0
    for row in rows:
        row["share"] = round(row["size"] / layer.n_valid, 7)
        row["examples"] = []
        for _ in row.pop("ranks"):
            la, lo = round(float(lat[i]), 5), round(float(lon[i]), 5)
            row["examples"].append({"lat": la, "lon": lo, "gmaps": gmaps_link(la, lo)})
            i += 1
    res = {
        "run_id": run_id,
        "k": args.k,
        "train_run": args.train_run,
        "centroids": f"runs/{args.train_run}/centroids-k{args.k}.npy (row = cluster)",
        "n_valid": layer.n_valid,
        "clusters": sorted(rows, key=lambda r: -r["size"]),
    }
    (run_dir / "landtypes.json").write_text(json.dumps(res, separators=(",", ":")))
    runinfo.finish(run_dir, {})
    print(json.dumps({"run_id": run_id, "clusters": len(rows)}))


if __name__ == "__main__":
    main()
