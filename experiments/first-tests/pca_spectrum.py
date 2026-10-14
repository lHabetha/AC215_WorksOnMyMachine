"""PCA / explained-variance spectrum of the AlphaEarth embeddings over the contiguous US.

Reads one internal overview level per tile (factor 4 -> 2048^2 cells of 40 m, factor 32 -> 256^2 of 320 m),
drops masked cells, de-quantises, and accumulates in float64: n, sum(x) (64), sum(x x^T) (64x64) and a
64x256 histogram of the raw int8 values. One small .npz per tile goes to <out>/pca_f<factor>/tiles/, so a
crashed or preempted run resumes by skipping finished tiles. Embeddings themselves are never stored.

    uv run python pca_spectrum.py --factor 32 --workers 16                    # Google's bucket (on GCP)
    uv run python pca_spectrum.py --factor 4 --limit 3 --source sourcecoop    # laptop smoke test
    uv run python pca_spectrum.py --factor 4 --finalize-only                  # re-aggregate existing tiles

Finalize: M = sum(x x^T)/n (uncentered; search ranks by dot product, so this is the relevant one) and
C = M - mu mu^T (centered). Writes spectrum.json and spectrum.png. Sanity: trace(M) ~ 1 (unit vectors).
"""
from __future__ import annotations

import os

# one BLAS thread per worker process: parallelism comes from the process pool
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import functools
import json
import multiprocessing
import resource
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import requests
from rasterio.windows import Window
from shapely.geometry import box

import aef

print = functools.partial(print, flush=True)

GS_PREFIX = "gs://alphaearth_foundations/"
GS_HTTPS = "https://storage.googleapis.com/alphaearth_foundations/"
GS_INDEX_URL = GS_HTTPS + "satellite_embedding/v1/annual/aef_index.parquet"
GS_INDEX_PATH = aef.DATA / "aef_index_gs.parquet"
NE_US = aef.HERE.parent / "first-osm-tests" / "data" / "ne_us.parquet"  # written by test6_airport_search.py
CONUS = (24.4, -125.0, 49.4, -66.9)  # south, west, north, east (= osm.CONUS)
CHUNK_PX = 65_536  # cells per float64 sub-strip: 64 x 65k x 8 B = 34 MB
GDAL_CACHEMAX_MB = 64  # strips are block-aligned, so the block cache only needs to be small
TRIES = 4  # first attempt + 3 retries

# u8 view of the int8 value -> de-quantised float64 (same formula as aef.dequantise, in double precision)
_V = np.arange(256, dtype=np.uint8).view(np.int8).astype(np.float64)
LUT = (_V / 127.5) ** 2 * np.sign(_V)
assert np.allclose(LUT, aef.dequantise(np.arange(256, dtype=np.uint8).view(np.int8)), atol=1e-6)


# ---------------- tile selection ----------------

def load_gs_index() -> gpd.GeoDataFrame:
    aef.DATA.mkdir(exist_ok=True)
    if not GS_INDEX_PATH.exists():
        print(f"downloading Google tile index -> {GS_INDEX_PATH}")
        r = requests.get(GS_INDEX_URL, timeout=600)
        r.raise_for_status()
        GS_INDEX_PATH.write_bytes(r.content)
    return gpd.read_parquet(GS_INDEX_PATH)


def select_tiles(year: int, source: str) -> gpd.GeoDataFrame:
    """Same selection as test6: tiles of `year` touching US land inside the CONUS box (1,532 for 2024)."""
    if source == "gcs":
        idx = load_gs_index()
        to_url = lambda p: GS_HTTPS + p[len(GS_PREFIX):]  # public objects, anonymous HTTPS range reads
    else:
        idx = aef.load_index()
        to_url = aef.s3_to_https
    us = gpd.read_parquet(NE_US).geometry.iloc[0].intersection(box(CONUS[1], CONUS[0], CONUS[3], CONUS[2]))
    tiles = idx[(idx.year == year) & idx.intersects(us)].copy()
    tiles["url"] = tiles.path.map(to_url)
    tiles["key"] = tiles.utm_zone + "_" + tiles.path.map(lambda p: Path(p).stem)
    return tiles.sort_values(["utm_zone", "path"]).reset_index(drop=True)


# ---------------- per tile (worker process) ----------------

def _accumulate(url: str, factor: int, rows: int) -> dict:
    """Reads one COG block window at a time (1024 x 1024 x 64 bands = 64 MB int8) and processes it in
    sub-strips of CHUNK_PX cells. Measured 14 Oct 2026: 256-row full-width strips re-download every
    block 4x (GDAL does not keep the decoded block row between reads; 332 s vs 76 s per tile), and full
    block-row strips (128 MB) push a worker to 553 MB peak RSS, so windows follow the block grid."""
    level = int(np.log2(factor)) - 1  # overview_level 0 = 1/2, 1 = 1/4, ..., 4 = 1/32
    n = n_masked = n_partial = raw_bytes = 0
    s1 = np.zeros(64)
    s2 = np.zeros((64, 64))
    hist_u8 = np.zeros((64, 256), np.int64)
    env = dict(aef.GDAL_ENV, GDAL_CACHEMAX=GDAL_CACHEMAX_MB, GDAL_HTTP_MAX_RETRY=3, GDAL_HTTP_RETRY_DELAY=2)
    with rasterio.Env(**env), rasterio.open(url, overview_level=level) as src:
        H, W = src.height, src.width
        assert (H, W) == (8192 // factor, 8192 // factor) and src.count == 64, (H, W, src.count)
        bh, bw = src.block_shapes[0]
        rows = rows or bh
        windows = [Window(c0, r0, min(bw, W - c0), min(rows, H - r0))
                   for r0 in range(0, H, rows) for c0 in range(0, W, bw)]
        for win in windows:
            a = src.read(window=win)  # (64, h, w) int8
            raw_bytes += a.nbytes
            sub = max(1, CHUNK_PX // a.shape[2])
            for s0 in range(0, a.shape[1], sub):
                blk = a[:, s0:s0 + sub].reshape(64, -1)  # view, no copy
                m0 = blk[0] == aef.MASKED
                mask = (blk == aef.MASKED).any(0)
                n_partial += int(mask.sum() - m0.sum())  # README: masked in one band -> in all; count if not
                n_masked += int(mask.sum())
                X = blk[:, ~mask].view(np.uint8)  # (64, n) raw values as u8 for bincount / LUT indexing
                for b in range(64):
                    hist_u8[b] += np.bincount(X[b], minlength=256)
                D = LUT[X]  # (64, n) float64
                s1 += D.sum(1)
                s2 += D @ D.T
                n += X.shape[1]
            del a
    hist = np.roll(hist_u8, 128, axis=1)  # column i <-> int8 value i - 128
    return dict(n=n, n_masked=n_masked, n_partial=n_partial, s1=s1, s2=s2, hist=hist, raw_bytes=raw_bytes, H=H, W=W)


def peak_rss_mb() -> float:
    """This process's peak RSS. Linux: VmHWM (ru_maxrss survives fork+exec, so a spawned worker would report
    the parent's peak from loading the 1 GB index); macOS: ru_maxrss in bytes."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10)


def process_tile(key: str, url: str, factor: int, rows: int, tile_dir: str) -> dict:
    t0 = time.time()
    err = None
    for attempt in range(1, TRIES + 1):
        try:
            res = _accumulate(url, factor, rows)
            break
        except Exception:
            err = traceback.format_exc(limit=3)
            if attempt < TRIES:
                time.sleep(5 * attempt)
    else:
        return dict(key=key, url=url, ok=False, error=err, seconds=time.time() - t0)
    secs = time.time() - t0
    tmp = Path(tile_dir) / f"{key}.tmp.npz"
    np.savez(tmp, url=url, seconds=secs, attempts=attempt, **res)
    os.replace(tmp, Path(tile_dir) / f"{key}.npz")
    rss_mb = peak_rss_mb()
    return dict(key=key, ok=True, seconds=secs, attempts=attempt, n=res["n"], raw_bytes=res["raw_bytes"], rss_mb=rss_mb)


# ---------------- driver ----------------

def net_rx_bytes() -> int | None:
    """Bytes received on all non-loopback interfaces (Linux only; None elsewhere)."""
    try:
        lines = Path("/proc/net/dev").read_text().splitlines()[2:]
    except OSError:
        return None
    return sum(int(l.split(":")[1].split()[0]) for l in lines if not l.strip().startswith("lo:"))


def run(tiles: gpd.GeoDataFrame, args, run_dir: Path, log) -> dict:
    tile_dir = run_dir / "tiles"
    tile_dir.mkdir(parents=True, exist_ok=True)
    for f in tile_dir.glob("*.tmp.npz"):
        f.unlink()  # half-written by a killed run
    todo = tiles[~tiles.key.map(lambda k: (tile_dir / f"{k}.npz").exists())]
    log(f"{len(tiles)} tiles selected, {len(tiles) - len(todo)} already done, {len(todo)} to do, "
        f"factor {args.factor} ({10 * args.factor} m), {args.workers} workers, {args.rows or 'block'}-row windows")
    t0, rx0 = time.time(), net_rx_bytes()
    done = raw = 0
    rss = 0.0
    failed = []
    # spawn, not fork: forked workers inherit the ~1 GB tile index (measured 1.1 GB peak RSS per worker)
    with ProcessPoolExecutor(args.workers, mp_context=multiprocessing.get_context("spawn")) as ex:
        futs = [ex.submit(process_tile, r.key, r.url, args.factor, args.rows, str(tile_dir)) for r in todo.itertuples()]
        for i, fut in enumerate(as_completed(futs), 1):
            res = fut.result()
            if res["ok"]:
                done += 1
                raw += res["raw_bytes"]
                rss = max(rss, res["rss_mb"])
            else:
                failed.append(res)
                log(f"FAILED {res['key']} after {TRIES} tries: {res['error'].strip().splitlines()[-1]}")
            if i % args.log_every == 0 or i == len(futs):
                dt = time.time() - t0
                rx = net_rx_bytes()
                net = f", net {(rx - rx0) / dt / 1e6:.0f} MB/s" if rx is not None else ""
                eta = (len(futs) - i) / (i / dt) / 60
                log(f"[{i}/{len(futs)}] {done / dt * 60:.1f} tiles/min, raw int8 {raw / dt / 1e6:.0f} MB/s{net}, "
                    f"last tile {res['seconds']:.1f}s, worker peak RSS {rss:.0f} MB, {len(failed)} failed, elapsed {dt / 60:.1f} min, ETA {eta:.1f} min")
    dt = time.time() - t0
    rx = net_rx_bytes()
    with open(run_dir / "failures.jsonl", "a") as f:
        for r in failed:
            f.write(json.dumps(dict(r, time=time.strftime("%Y-%m-%dT%H:%M:%S"))) + "\n")
    stats = dict(started=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0)), wall_s=round(dt, 1),
                 workers=args.workers, rows=args.rows, source=args.source, tiles_attempted=len(todo),
                 tiles_done=done, tiles_failed=len(failed), raw_MB=round(raw / 1e6),
                 raw_MB_s=round(raw / dt / 1e6, 1) if dt else None,
                 net_MB=round((rx - rx0) / 1e6) if rx is not None else None,
                 net_MB_s=round((rx - rx0) / dt / 1e6, 1) if rx is not None and dt else None,
                 tiles_per_min=round(done / dt * 60, 2) if dt else None, worker_peak_rss_MB=round(rss))
    runs_path = run_dir / "runs.json"
    runs = json.loads(runs_path.read_text()) if runs_path.exists() else []
    runs_path.write_text(json.dumps(runs + [stats], indent=1))
    log(f"run finished: {json.dumps(stats)}")
    return stats


def k_for(cum: np.ndarray, t: float) -> int:
    return int(np.searchsorted(cum, t - 1e-12) + 1)


def spectrum(S: np.ndarray) -> dict:
    ev = np.clip(np.linalg.eigvalsh(S)[::-1], 0, None)
    cum = np.cumsum(ev) / ev.sum()
    return dict(eigenvalues=ev.tolist(), cumulative_fraction=cum.tolist(),
                k={f"{int(t * 100)}%": k_for(cum, t) for t in (0.8, 0.9, 0.95, 0.99)})


def percentile_from_hist(h: np.ndarray, q: float) -> np.ndarray:
    cdf = np.cumsum(h, 1) / np.maximum(h.sum(1, keepdims=True), 1)
    return (cdf >= q).argmax(1) - 128


def finalize(tiles: gpd.GeoDataFrame, args, run_dir: Path, log) -> dict:
    tile_dir = run_dir / "tiles"
    n = n_masked = n_partial = 0
    s1, s2, hist = np.zeros(64), np.zeros((64, 64)), np.zeros((64, 256), np.int64)
    found = 0
    for k in tiles.key:
        p = tile_dir / f"{k}.npz"
        if not p.exists():
            continue
        z = np.load(p)
        found += 1
        n += int(z["n"]); n_masked += int(z["n_masked"]); n_partial += int(z["n_partial"])
        s1 += z["s1"]; s2 += z["s2"]; hist += z["hist"]
    assert n > 0, "no finished tiles"
    mu = s1 / n
    M = s2 / n
    C = M - np.outer(mu, mu)
    var = np.diag(C)
    out = dict(year=args.year, factor=args.factor, cell_m=10 * args.factor, source=args.source,
               tiles_selected=len(tiles), tiles_done=found, tiles_missing=len(tiles) - found,
               n_cells=n, n_masked=n_masked, n_partial_masked=n_partial,
               trace_M=float(np.trace(M)), trace_C=float(np.trace(C)), mean_norm_sq=float(mu @ mu),
               uncentered=spectrum(M), centered=spectrum(C),
               per_band=dict(mean=mu.tolist(), variance=var.tolist(),
                             raw_p01=percentile_from_hist(hist, 0.01).tolist(),
                             raw_p50=percentile_from_hist(hist, 0.50).tolist(),
                             raw_p99=percentile_from_hist(hist, 0.99).tolist()))
    runs_path = run_dir / "runs.json"
    out["runs"] = json.loads(runs_path.read_text()) if runs_path.exists() else []
    (run_dir / "spectrum.json").write_text(json.dumps(out, indent=1))
    np.savez(run_dir / "moments.npz", n=n, s1=s1, s2=s2, hist=hist)  # aggregate only: 64x64 + 64x256 numbers
    log(f"finalize: {found}/{len(tiles)} tiles, {n:,} cells ({n_masked:,} masked, {n_partial} partial), "
        f"trace(M) = {out['trace_M']:.5f}, |mu|^2 = {out['mean_norm_sq']:.4f}, trace(C) = {out['trace_C']:.4f}")
    log(f"  k uncentered {out['uncentered']['k']}  centered {out['centered']['k']}")
    if abs(out["trace_M"] - 1) > 0.01:
        log(f"  WARNING: trace(M) = {out['trace_M']:.4f} is not ~1; vectors are not unit length?")
    plot(out, run_dir / "spectrum.png")
    return out


def plot(o: dict, path: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, ink2, grid = "#0b0b0b", "#52514e", "#e4e3df"
    blue, orange = "#2a78d6", "#eb6834"
    plt.rcParams.update({"font.size": 10, "axes.edgecolor": ink2, "axes.labelcolor": ink, "xtick.color": ink2,
                         "ytick.color": ink2, "axes.spines.top": False, "axes.spines.right": False})
    fig, axes = plt.subplots(3, 1, figsize=(9, 11), gridspec_kw=dict(height_ratios=[1.4, 1, 1]))
    fig.patch.set_facecolor("#fcfcfb")
    k = np.arange(1, 65)

    ax = axes[0]
    for t in (0.9, 0.95, 0.99):
        ax.axhline(t, color=grid, lw=1, zorder=0)
        ax.text(64.5, t, f"{t:.0%}", va="center", ha="left", color=ink2, fontsize=8)
    for name, col, lab, off, ha in (("uncentered", blue, "uncentered  (x xᵀ, dot-product search)", (-8, 10), "right"),
                                    ("centered", orange, "centered  (covariance)", (8, -16), "left")):
        cum = np.asarray(o[name]["cumulative_fraction"])
        ax.plot(k, cum, color=col, lw=2, marker="o", ms=3, label=lab)
        k95 = o[name]["k"]["95%"]
        ax.plot(k95, cum[k95 - 1], "o", color=col, ms=8, markeredgecolor="#fcfcfb", markeredgewidth=2)
        ax.annotate(f"k = {k95} at 95%", (k95, cum[k95 - 1]), xytext=off, textcoords="offset points",
                    ha=ha, color=ink, fontsize=8)
    ax.set_xlim(0.5, 64.5); ax.set_ylim(0, 1.01)
    ax.set_xlabel("number of components k"); ax.set_ylabel("cumulative explained fraction")
    ax.legend(loc="lower right", frameon=False)
    ax.set_title(f"AlphaEarth {o['year']}, contiguous US, {o['cell_m']} m cells: {o['n_cells'] / 1e6:,.0f} M cells, "
                 f"{o['tiles_done']}/{o['tiles_selected']} tiles · trace(M) = {o['trace_M']:.4f}",
                 loc="left", color=ink, fontsize=10)

    b = np.arange(64)
    ax = axes[1]
    ax.bar(b, o["per_band"]["variance"], color=blue, width=0.8)
    ax.set_xlim(-0.8, 63.8); ax.set_ylabel("variance (de-quantised)")
    ax.set_title("per-band variance", loc="left", color=ink, fontsize=10)

    ax = axes[2]
    p1, p50, p99 = (np.asarray(o["per_band"][q]) for q in ("raw_p01", "raw_p50", "raw_p99"))
    ax.vlines(b, p1, p99, color=blue, lw=2)
    ax.plot(b, p50, "o", color=blue, ms=3, markeredgecolor="#fcfcfb")
    ax.axhline(0, color=grid, lw=1, zorder=0)
    ax.set_xlim(-0.8, 63.8); ax.set_ylim(-128, 127)
    ax.set_xlabel("band (A00 … A63)"); ax.set_ylabel("raw int8 value")
    ax.set_title("per-band raw int8 range: 1st–99th percentile (line), median (dot)", loc="left", color=ink, fontsize=10)
    for ax in axes:
        ax.set_facecolor("#fcfcfb")
        ax.grid(axis="y", color=grid, lw=0.6)
        ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--factor", type=int, choices=(4, 32), required=True)
    p.add_argument("--workers", type=int, default=os.cpu_count())
    p.add_argument("--out", type=Path, default=aef.OUT)
    p.add_argument("--limit", type=int, default=0, help="only the first N selected tiles (tests)")
    p.add_argument("--offset", type=int, default=0, help="skip the first N selected tiles (worker tuning)")
    p.add_argument("--rows", type=int, default=0, help="rows per read window (default: COG block height; windows are one block wide)")
    p.add_argument("--source", choices=("gcs", "sourcecoop"), default="gcs")
    p.add_argument("--log-every", type=int, default=10)
    p.add_argument("--finalize-only", action="store_true")
    p.add_argument("--no-finalize", action="store_true")
    args = p.parse_args()

    run_dir = args.out / f"pca_f{args.factor}"
    run_dir.mkdir(parents=True, exist_ok=True)
    logf = open(run_dir / "run.log", "a")

    def log(msg: str):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line)
        logf.write(line + "\n"); logf.flush()

    tiles = select_tiles(args.year, args.source)
    log(f"{len(tiles)} {args.year} tiles touch the contiguous US ({args.source})")
    tiles = tiles.iloc[args.offset:]
    if args.limit:
        tiles = tiles.head(args.limit)
    if not args.finalize_only:
        run(tiles, args, run_dir, log)
    if not args.no_finalize:
        finalize(tiles, args, run_dir, log)


if __name__ == "__main__":
    main()
