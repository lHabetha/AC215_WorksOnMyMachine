"""Phase D: does an uncentered PCA basis keep the rare targets? (PLAN Task 9)

    python -m bench40m.pca --seeds seeds/seeds-v1.json --exact-run RUN_ID [--data-dir /mnt/data]

The basis is the eigenvectors of the UNCENTERED second-moment matrix M = sum(x x^T) / n of all 5.37 B valid l40
cells (results/pca_moments_l40_2024.npz, from experiments/first-tests/pca_spectrum.py): search ranks by dot
product, and for a query q the score q.x splits over these directions. For each concept the report gives the
fraction of squared norm kept in the first k components by its seed cells and by the exact top-100 cells of its
mean query, next to the US average sum(lambda_1..k) / sum(lambda).
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from bench40m import runinfo
from bench40m.seeds import load_seeds
from earthgrep.config import Settings
from earthgrep_index.layerview import LayerView, dequantise_rows

RESULTS = Path(__file__).resolve().parents[2] / "results"
KS = (8, 16, 24, 32, 48)


def load_basis(moments: Path) -> tuple[np.ndarray, np.ndarray]:
    """Columns = eigenvectors of M, by descending eigenvalue. Each column's sign is fixed so that its largest-|.|
    entry is positive (eigh's sign is arbitrary), which makes the basis and its hash reproducible."""
    z = np.load(moments)
    m = z["s2"] / int(z["n"])
    eig, vec = np.linalg.eigh(m)
    eig, vec = eig[::-1], vec[:, ::-1]
    big = np.abs(vec).argmax(0)
    vec = vec * np.sign(vec[big, np.arange(vec.shape[1])])
    return np.ascontiguousarray(vec), eig


def basis_hash(basis: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(basis, np.float64).tobytes()).hexdigest()[:16]


def basis_for(moments: Path, path: Path) -> tuple[np.ndarray, np.ndarray, str]:
    """The basis every run uses: the stored file (results/pca_basis_l40_2024.npz), written once from the moments.
    eigh on another BLAS build (Accelerate on the Mac, OpenBLAS on the VM) gives the same basis to ~1e-13 but other
    bytes, so later runs load the file and only check it against a recomputation instead of rewriting it."""
    basis, eig = load_basis(moments)
    if not Path(path).exists():
        np.savez(path, basis=basis, eigenvalues=eig, basis_hash=basis_hash(basis))
        return basis, eig, basis_hash(basis)
    z = np.load(path)
    if not np.allclose(z["basis"], basis, rtol=0, atol=1e-9):
        raise ValueError(f"{path} does not match the basis recomputed from {moments}")
    return z["basis"], z["eigenvalues"], basis_hash(z["basis"])


def us_average(eig: np.ndarray, ks: list[int]) -> list[float]:
    cum = np.cumsum(eig) / eig.sum()
    return [float(cum[k - 1]) for k in ks]


def energy_kept(x: np.ndarray, basis: np.ndarray, ks: list[int]) -> np.ndarray:
    """(n, len(ks)): ||B_k^T x||^2 / ||x||^2 for each row x."""
    y2 = (np.asarray(x, np.float64) @ basis) ** 2
    cum = np.cumsum(y2, axis=1) / y2.sum(axis=1, keepdims=True)
    return cum[:, [k - 1 for k in ks]]


def _stats(e: np.ndarray, ks: list[int]) -> dict:
    return {
        str(k): {"median": round(float(np.median(e[:, i])), 4), "min": round(float(e[:, i].min()), 4)}
        for i, k in enumerate(ks)
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--exact-run", required=True, help="run_id of a bench40m.exact run")
    p.add_argument("--moments", type=Path, default=RESULTS / "pca_moments_l40_2024.npz")
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--top", type=int, default=100, help="exact top cells per concept mean query")
    args = p.parse_args()
    basis, eig, bh = basis_for(args.moments, RESULTS / "pca_basis_l40_2024.npz")
    run_id, run_dir = runinfo.start({k: str(v) for k, v in vars(args).items()}, args.data_dir, "pca")
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    seeds = load_seeds(args.seeds)
    ex = np.load(args.data_dir / "runs" / args.exact_run / "exact.npz")
    qrow = {q: i for i, q in enumerate(ex["query_ids"].tolist())}
    concepts = []
    for concept in dict.fromkeys(s["concept"] for s in seeds["seeds"]):
        mine = [s for s in seeds["seeds"] if s["concept"] == concept]
        ids = np.array([layer.locate(s["lat"], s["lon"]) for s in mine])
        seed_e = energy_kept(dequantise_rows(layer.gather(ids)), basis, list(KS))
        top = ex["ids"][qrow[f"{concept}-mean"]][: args.top]
        top_e = energy_kept(dequantise_rows(layer.gather(top)), basis, list(KS))
        concepts.append(
            {
                "concept": concept,
                "rarity": mine[0]["rarity"],
                "n_seeds": len(mine),
                "seed_cells": _stats(seed_e, list(KS)),
                f"exact_top{args.top}_of_mean": _stats(top_e, list(KS)),
            }
        )
    out = {
        "run_id": run_id,
        "basis_hash": bh,
        "exact_run": args.exact_run,
        "seeds_version": seeds["version"],
        "us_average": dict(zip(map(str, KS), (round(v, 4) for v in us_average(eig, list(KS))), strict=True)),
        "concepts": concepts,
    }
    (run_dir / "phaseD.json").write_text(json.dumps(out, indent=1))
    runinfo.finish(run_dir, {}, basis_hash=bh)
    print(json.dumps({"run_id": run_id, "basis_hash": bh, "us_average": out["us_average"]}))


if __name__ == "__main__":
    main()
