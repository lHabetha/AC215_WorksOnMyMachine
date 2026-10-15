"""PCA moments (n, sum x, sum x x^T) of a stored layer, and its spectrum next to the l40 one.

    python -m bench40m.moments --level 20 [--year 2024 --workers 8 --data-dir /mnt/data]
                               [--follow-exit-file ~/bg/ingest-l20.exit] [--limit N]

The same quantities as experiments/first-tests/pca_spectrum.py, read from the layer on disk instead of the COGs.
With --follow-exit-file it runs next to the ingest: it handles each tile as soon as its sidecar appears (the data
is then still in the page cache) and stops after a last pass once the ingest's exit-code file exists; a failed
ingest stops it without a result. If the ingest dies without an exit code (watch_bg.sh: DIED), stop this job too.
The result (runs/{run_id}/moments.npz, spectrum.json) stays in the data dir. It becomes
results/pca_moments_l{level}_{year}.npz only by an explicit copy and commit (README): scripts/sync_to_vm.sh replaces
results/ on the VM, and a basis file must be created once (pca.basis_for).

Exact integer arithmetic: a cell de-quantises to x = sign(v) v^2 / 127.5^2 (dataset README,
https://developers.google.com/earth-engine/guides/aef_on_gcs_readme), so with w = sign(v) v^2, an integer with
|w| <= 128^2, the moments are sum w and sum w w^T divided by 127.5^2 and 127.5^4. A float64 matmul of integers is
exact while every partial sum stays below 2^53, which holds for chunks of up to MAX_CHUNK cells. Per-tile results are
int64, totals Python ints, so the result does not depend on BLAS summation order (it does in float32 on the VM).
"""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from bench40m import runinfo
from bench40m.pca import basis_files
from earthgrep.aef import DIM
from earthgrep.config import Settings
from earthgrep.layers import TileMeta, list_tiles, masked_rows, open_vectors

_V = np.arange(256, dtype=np.uint8).view(np.int8).astype(np.int64)
_W = (_V * np.abs(_V)).astype(np.float64)  # u8 view of v -> sign(v) v^2, exact in float64
MAX_CHUNK = 2**53 // 128**4  # cells per matmul with every partial sum of w_i w_j exact in float64
CHUNK = 1 << 20
KS = (8, 16, 24, 32, 48)
LEVELS = (0.8, 0.9, 0.95, 0.99)


def int_moments(v: np.ndarray) -> dict:
    """Moments of valid int8 rows v (n, 64) in units of w = sign(v) v^2, plus a (64, 256) histogram of the raw values
    (column i <-> int8 value i - 128, as pca_spectrum.py stores it)."""
    if len(v) > MAX_CHUNK:
        raise ValueError(f"{len(v)} rows: float64 sums of w_i w_j are only exact up to {MAX_CHUNK} rows")
    u = np.ascontiguousarray(v).view(np.uint8)
    w = _W[u]
    flat = (u.astype(np.int32) + 256 * np.arange(DIM, dtype=np.int32)).ravel()
    hist = np.bincount(flat, minlength=DIM * 256).reshape(DIM, 256)
    return {
        "n": len(v),
        "s1": w.sum(0).astype(np.int64),
        "s2": np.rint(w.T @ w).astype(np.int64),
        "hist": np.roll(hist, 128, axis=1),
    }


def to_float(m: dict) -> dict:
    """Moments in de-quantised units, as in results/pca_moments_l40_2024.npz."""
    return {
        "n": int(m["n"]),
        "s1": np.array(m["s1"], dtype=np.float64) / 127.5**2,
        "s2": np.array(m["s2"], dtype=np.float64) / 127.5**4,
        "hist": np.array(m["hist"], dtype=np.int64),
    }


def _add(a: dict, b: dict) -> dict:
    return {k: a[k] + b[k] for k in ("n", "s1", "s2", "hist")}


def tile_moments(layer_dir: Path, meta: TileMeta, chunk: int = CHUNK) -> dict:
    vectors = open_vectors(layer_dir, meta)
    out = int_moments(np.empty((0, DIM), np.int8))
    for start in range(0, len(vectors), chunk):
        block = np.asarray(vectors[start : start + chunk])
        out = _add(out, int_moments(block[~masked_rows(block)]))
    if out["n"] != meta.valid_cells:
        raise ValueError(f"{meta.tile_id}: {out['n']} valid cells, the sidecar says {meta.valid_cells}")
    return out


def _tile_file(work: Path, meta: TileMeta) -> Path:
    return work / meta.zone / f"{meta.tile_id}.npz"


def _save(work: Path, layer_dir: Path, meta: TileMeta) -> None:
    path = _tile_file(work, meta)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".npz.tmp")
    with open(tmp, "wb") as f:
        np.savez(f, **tile_moments(layer_dir, meta))
    os.replace(tmp, path)


def accumulate(layer_dir: Path, work: Path, workers: int, tiles: list[TileMeta] | None = None) -> int:
    """Moments of every complete tile without a result in work/ yet; returns how many tiles were done now."""
    todo = [t for t in (tiles if tiles is not None else list_tiles(layer_dir)) if not _tile_file(work, t).exists()]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda t: _save(work, layer_dir, t), todo))
    return len(todo)


def total(layer_dir: Path, work: Path, tiles: list[TileMeta] | None = None) -> dict:
    """Sum over the layer's tiles (Python ints: exact at any size); a tile without moments raises."""
    metas = tiles if tiles is not None else list_tiles(layer_dir)
    if not metas:
        raise FileNotFoundError(f"no tiles in {layer_dir}")
    acc = {"n": 0, "s1": np.zeros(DIM, object), "s2": np.zeros((DIM, DIM), object), "hist": np.zeros((DIM, 256), int)}
    for t in metas:
        path = _tile_file(work, t)
        if not path.exists():
            raise FileNotFoundError(f"no moments for tile {t.tile_id} ({path})")
        z = np.load(path)
        acc = _add(
            acc, {"n": int(z["n"]), "s1": z["s1"].astype(object), "s2": z["s2"].astype(object), "hist": z["hist"]}
        )
    return acc | {"tiles": len(metas)}


def _k_for(cum: np.ndarray, t: float) -> int:
    return int(np.searchsorted(cum, t - 1e-12) + 1)  # as pca_spectrum.py


def _spectrum_of(s: np.ndarray) -> dict:
    ev = np.clip(np.linalg.eigvalsh(s)[::-1], 0, None)
    cum = np.cumsum(ev) / ev.sum()
    return {
        "k": {f"{round(t * 100)}%": _k_for(cum, t) for t in LEVELS},
        "eigenvalues": ev.tolist(),
        "cumulative_fraction": cum.tolist(),
    }


def spectrum(m: dict) -> dict:
    """Uncentered M = s2 / n (search ranks by dot product) and centered C = M - mu mu^T, as pca_spectrum.py."""
    n = int(m["n"])
    big_m = np.asarray(m["s2"], np.float64) / n
    mu = np.asarray(m["s1"], np.float64) / n
    return {
        "n": n,
        "trace_M": float(np.trace(big_m)),
        "uncentered": _spectrum_of(big_m),
        "centered": _spectrum_of(big_m - np.outer(mu, mu)),
    }


def basis_energy(big_m: np.ndarray, basis: np.ndarray, ks: list[int]) -> list[float]:
    """Share of trace(M) inside the span of the first k basis columns: what a PCA-k code keeps of this layer."""
    return [float(np.trace(basis[:, :k].T @ big_m @ basis[:, :k]) / np.trace(big_m)) for k in ks]


def compare(level_m: dict, l40: dict, l40_basis: np.ndarray) -> dict:
    """This level's spectrum next to l40's, and how much of this level the l40 PCA basis keeps."""
    own, ref = spectrum(level_m), spectrum(l40)
    big_m = np.asarray(level_m["s2"], np.float64) / int(level_m["n"])
    eig = np.asarray(own["uncentered"]["eigenvalues"])
    return {
        "k": {
            "uncentered": {"this": own["uncentered"]["k"], "l40": ref["uncentered"]["k"]},
            "centered": {"this": own["centered"]["k"], "l40": ref["centered"]["k"]},
        },
        "energy_kept": {
            str(k): {"own_basis": round(float(eig[:k].sum() / eig.sum()), 5), "l40_basis": round(e, 5)}
            for k, e in zip(KS, basis_energy(big_m, l40_basis, list(KS)), strict=True)
        },
        "trace_M": {"this": own["trace_M"], "l40": ref["trace_M"]},
        "spectrum": own,
    }


def require_success(exit_file: Path) -> None:
    """The followed ingest must have finished with exit code 0 (scripts/bg.sh), or the layer may be incomplete."""
    code = exit_file.read_text().strip()
    if code != "0":
        raise RuntimeError(f"{exit_file}: ingest exit code {code or '(empty)'}, not 0; no moments from a partial layer")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--level", type=int, required=True)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--follow-exit-file", type=Path, help="keep picking up new tiles until this file exists")
    p.add_argument("--poll", type=int, default=30, help="seconds between scans in follow mode")
    p.add_argument("--limit", type=int, help="only the first N tiles (smoke runs)")
    args = p.parse_args()
    layer_dir = args.data_dir / "layers" / str(args.year) / f"l{args.level}"
    work = args.data_dir / "work" / f"moments-l{args.level}-{args.year}"
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "moments")
    t0, done = time.time(), 0

    def tiles() -> list[TileMeta]:
        return list_tiles(layer_dir)[: args.limit]

    if args.follow_exit_file:
        while not args.follow_exit_file.exists():
            done += accumulate(layer_dir, work, args.workers, tiles())
            time.sleep(args.poll)
        require_success(args.follow_exit_file)
    done += accumulate(layer_dir, work, args.workers, tiles())
    t1 = time.time()
    m = to_float(total(layer_dir, work, tiles()))
    moments40, basis40 = basis_files(40, args.year)
    z = np.load(moments40)
    l40 = {"n": int(z["n"]), "s1": z["s1"], "s2": z["s2"]}
    out = {"run_id": run_id, "level_m": args.level, "year": args.year, "tiles": len(tiles()), "n_valid": m["n"]}
    out |= compare(m, l40, np.load(basis40)["basis"])
    np.savez(run_dir / "moments.npz", **m)
    (run_dir / "spectrum.json").write_text(json.dumps(out, indent=1))
    runinfo.finish(run_dir, {"tiles_s": round(t1 - t0, 1), "total_s": round(time.time() - t1, 1)}, tiles_done=done)
    print(json.dumps({k: out[k] for k in ("run_id", "tiles", "n_valid", "k", "energy_kept")}))


if __name__ == "__main__":
    main()
