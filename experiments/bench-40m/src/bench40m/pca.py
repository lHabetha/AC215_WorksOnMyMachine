"""Phase D: does an uncentered PCA basis keep the rare targets? (PLAN Task 9)

    python -m bench40m.pca --seeds seeds/seeds-v1.json --exact-run RUN_ID [--level 40 --basis-level 40]
                           [--data-dir /mnt/data]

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
from bench40m.seeds import load_seeds, query_vectors
from earthgrep.aef import MASKED
from earthgrep.config import Settings
from earthgrep_index.layerview import LayerView, dequantise_rows, internal_ids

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


def basis_files(level: int, year: int = 2024) -> tuple[Path, Path]:
    """(moments, stored basis) of a layer level in results/: the moments come from pca_spectrum.py (l40) or
    bench40m.moments (other levels); the basis file is written from them on first use (basis_for)."""
    return RESULTS / f"pca_moments_l{level}_{year}.npz", RESULTS / f"pca_basis_l{level}_{year}.npz"


def basis_hash(basis: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(basis, np.float64).tobytes()).hexdigest()[:16]


def basis_for(moments: Path, path: Path) -> tuple[np.ndarray, np.ndarray, str]:
    """The basis every run uses: the stored file (basis_files), written once from the moments.
    eigh on another BLAS build (Accelerate on the Mac, OpenBLAS on the VM) gives the same basis to ~1e-13 but other
    bytes, so later runs load the file and only check it against a recomputation instead of rewriting it."""
    basis, eig = load_basis(moments)
    if not Path(path).exists():
        np.savez(path, basis=basis, eigenvalues=eig, basis_hash=basis_hash(basis))
        return basis, eig, basis_hash(basis)
    z = np.load(path)
    if not np.allclose(z["basis"], basis, rtol=0, atol=1e-9) or not np.allclose(z["eigenvalues"], eig, rtol=1e-9):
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
    """Per k: mean, median and min of the per-cell kept fraction. The mean over random cells is the comparable
    baseline: Sigma lambda_1..k / Sigma lambda is the norm-weighted mean over all cells, not a median."""
    return {
        str(k): {
            "mean": round(float(e[:, i].mean()), 4),
            "median": round(float(np.median(e[:, i])), 4),
            "min": round(float(e[:, i].min()), 4),
        }
        for i, k in enumerate(ks)
    }


def sample_valid_rows(layer: LayerView, n: int, seed: int, threads: int = 32) -> tuple[np.ndarray, np.ndarray]:
    """n (internal ids, int8 rows) drawn uniformly over valid cells: tiles weighted by their valid count, then random
    offsets in the tile with masked ones redrawn. Rows are read with parallel preads (bench40m.rerank.read_cells):
    single-threaded memmap page faults made a 20 M sample take ~30 min on the VM."""
    from bench40m.rerank import read_cells

    rng = np.random.default_rng(seed)
    w = np.array([t.valid_cells for t in layer.tiles], np.float64)
    need = np.bincount(rng.choice(len(layer.tiles), size=n, p=w / w.sum()), minlength=len(layer.tiles))
    got_ids: list[list[np.ndarray]] = [[] for _ in layer.tiles]
    got_rows: list[list[np.ndarray]] = [[] for _ in layer.tiles]
    for _ in range(100):
        active = np.flatnonzero(need > 0)
        if not len(active):
            break
        # expected valid hits per draw = valid fraction: draw ~2x what that needs (one tile was ~0.05 % valid on the VM)
        frac = np.array([layer.tiles[t].valid_cells / layer.tiles[t].n_cells for t in active])
        draws = np.minimum(np.maximum(np.ceil(2 * need[active] / frac), 8), 1 << 22).astype(np.int64)
        tiles = np.repeat(active, draws)
        offs = np.concatenate(
            [rng.integers(layer.tiles[t].n_cells, size=d) for t, d in zip(active, draws, strict=True)]
        )
        rows, _ = read_cells(layer, tiles, offs, threads, cold=False)
        ok = rows[:, 0] != MASKED
        ends = np.cumsum(draws)  # draws are grouped by tile (np.repeat), so each tile is one slice: O(draws) per round
        for t, a, b in zip(active, ends - draws, ends, strict=True):
            sel = a + np.flatnonzero(ok[a:b])[: need[t]]
            got_ids[t].append(internal_ids(int(t), offs[sel]))
            got_rows[t].append(rows[sel])
            need[t] -= len(sel)
    if need.sum():
        raise ValueError(f"could not draw {int(need.sum())} valid cells (tiles almost fully masked?)")
    ids = np.concatenate([a for parts in got_ids for a in parts])
    return ids, np.concatenate([r for parts in got_rows for r in parts])


def concept_row(
    concept: str,
    rarity: str,
    seed_ids: list[str],
    seed_e: np.ndarray,
    top_e: np.ndarray,
    ks: list[int],
    checks: dict | None,
) -> dict:
    """Stats of one concept; with a visual check, also over the seeds whose chip showed the concept ("ok")."""
    row = {
        "concept": concept,
        "rarity": rarity,
        "n_seeds": len(seed_ids),
        "seed_cells": _stats(seed_e, ks),
        "exact_top_of_mean": _stats(top_e, ks),
    }
    if checks is not None:
        ok = np.array([checks[sid]["status"] == "ok" for sid in seed_ids])
        row["seed_cells_visual_ok"] = {"n": int(ok.sum())} | (_stats(seed_e[ok], ks) if ok.any() else {})
    return row


def load_visual_check(path: Path, seeds_path: Path, seeds: dict) -> dict:
    """The by-eye check of a seeds file. Seed ids repeat across seeds versions (concept-index), so a check file must
    name the seeds file it was made for and cover exactly its seeds."""
    data = json.loads(Path(path).read_text())
    if data["seeds_file"] != Path(seeds_path).name:
        raise ValueError(f"{path} checks {data['seeds_file']}, not {Path(seeds_path).name}")
    if set(data["checks"]) != {s["seed_id"] for s in seeds["seeds"]}:
        raise ValueError(f"{path}: seed ids differ from {Path(seeds_path).name}")
    return data["checks"]


def check_exact_run(ex: dict, layer: LayerView, query_ids: list[str], q: np.ndarray) -> None:
    """The exact run must come from this layer and these queries, or its ids would point at other cells."""
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("exact run was computed on other tiles than this layer")
    if list(ex["query_ids"]) != query_ids or not np.allclose(ex["q"], q, atol=1e-6):
        raise ValueError("exact run was computed for other queries than this seeds file")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--exact-run", required=True, help="run_id of a bench40m.exact run")
    p.add_argument("--basis-level", type=int, default=40, help="the PCA basis of this level (results/)")
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--top", type=int, default=100, help="exact top cells per concept mean query")
    p.add_argument("--baseline", type=int, default=10_000, help="random valid cells for the US baseline")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--visual-check", type=Path, help="seeds/seeds-vN-visual-check.json: also report ok seeds only")
    args = p.parse_args()
    basis, eig, bh = basis_for(*basis_files(args.basis_level, args.year))
    runinfo.check_run(args.data_dir, args.exact_run, args.level)
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "pca")
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    seeds = load_seeds(args.seeds)
    ex = dict(np.load(args.data_dir / "runs" / args.exact_run / "exact.npz"))
    check_exact_run(ex, layer, *query_vectors(seeds, layer))
    qrow = {q: i for i, q in enumerate(ex["query_ids"].tolist())}
    ks = list(KS)
    base = energy_kept(dequantise_rows(sample_valid_rows(layer, args.baseline, args.seed)[1]), basis, ks)
    checks = load_visual_check(args.visual_check, args.seeds, seeds) if args.visual_check else None
    concepts = []
    for concept in dict.fromkeys(s["concept"] for s in seeds["seeds"]):
        mine = [s for s in seeds["seeds"] if s["concept"] == concept]
        ids = np.array([layer.locate(s["lat"], s["lon"]) for s in mine])
        top = ex["ids"][qrow[f"{concept}-mean"]][: args.top]
        seed_e = energy_kept(dequantise_rows(layer.gather(ids)), basis, ks)
        top_e = energy_kept(dequantise_rows(layer.gather(top)), basis, ks)
        concepts.append(
            concept_row(concept, mine[0]["rarity"], [s["seed_id"] for s in mine], seed_e, top_e, ks, checks)
        )
    out = {
        "run_id": run_id,
        "basis_hash": bh,
        "exact_run": args.exact_run,
        "seeds_version": seeds["version"],
        "top": args.top,
        "visual_check": str(args.visual_check) if args.visual_check else None,
        "us_average": dict(zip(map(str, ks), (round(v, 4) for v in us_average(eig, ks)), strict=True)),
        f"random_{args.baseline}_valid_cells": _stats(base, ks),
        "concepts": concepts,
    }
    (run_dir / "phaseD.json").write_text(json.dumps(out, indent=1))
    runinfo.finish(run_dir, {}, basis_hash=bh)
    print(json.dumps({"run_id": run_id, "basis_hash": bh, "us_average": out["us_average"]}))


if __name__ == "__main__":
    main()
