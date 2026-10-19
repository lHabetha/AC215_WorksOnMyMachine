"""Step 0: read/decode throughput at 10 m, k-means and HNSW assignment speed, disk and RAM.

    python -m c10.probe --out step0.json
"""

import argparse
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from c10.common import BLOCK, DATA, TILE, conus_tiles, log, write_json


def read_block(url: str, br: int, bc: int) -> np.ndarray:
    import rasterio
    from rasterio.windows import Window

    from earthgrep.aef import GDAL_ENV

    with rasterio.Env(**GDAL_ENV), rasterio.open(url) as src:
        return src.read(window=Window(bc * BLOCK, br * BLOCK, BLOCK, BLOCK))


def block_throughput(tiles: list, n: int, threads: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    jobs = [(tiles[int(rng.integers(len(tiles)))].url, int(rng.integers(8)), int(rng.integers(8))) for _ in range(n)]
    t0 = time.time()
    with ThreadPoolExecutor(threads) as pool:
        arrs = list(pool.map(lambda j: read_block(*j), jobs))
    s = time.time() - t0
    assert all(a.shape == (64, BLOCK, BLOCK) for a in arrs)
    return {"blocks": n, "threads": threads, "s": round(s, 1), "blocks_per_s": round(n / s, 2),
            "decoded_mb_per_s": round(n * 64 * BLOCK * BLOCK / s / 1e6)}


def tile_throughput(tiles: list, n: int, threads: int) -> dict:
    from earthgrep.aef import read_level

    t0 = time.time()
    with ThreadPoolExecutor(threads) as pool:
        out = list(pool.map(lambda t: read_level(t.url, 10).data.shape, tiles[:n]))
    s = time.time() - t0
    return {"tiles": n, "threads": threads, "s": round(s, 1), "shapes": [list(x) for x in out[:2]],
            "decoded_gb_per_s": round(n * 64 * TILE * TILE / s / 1e9, 2)}


def kmeans_speed(k: int, n: int) -> dict:
    import faiss

    rng = np.random.default_rng(0)
    c = rng.normal(size=(k, 64)).astype(np.float32)
    c /= np.linalg.norm(c, axis=1, keepdims=True)
    x = rng.normal(size=(n, 64)).astype(np.float32)
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    flat = faiss.IndexFlatIP(64)
    flat.add(c)
    t0 = time.time()
    flat.search(x, 1)
    s_flat = time.time() - t0
    hnsw = faiss.IndexHNSWFlat(64, 32, faiss.METRIC_INNER_PRODUCT)
    hnsw.hnsw.efConstruction = 200
    t0 = time.time()
    hnsw.add(c)
    build = time.time() - t0
    res = {"k": k, "n": n, "flat_s": round(s_flat, 2), "flat_points_per_s": round(n / s_flat),
           "s_per_iter_100M": round(1e8 / (n / s_flat)), "hnsw_build_s": round(build, 1), "hnsw": {}}
    for ef in (16, 32):
        hnsw.hnsw.efSearch = ef
        t0 = time.time()
        hnsw.search(x, 1)
        res["hnsw"][str(ef)] = round(n / (time.time() - t0))
    return res


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    import faiss

    faiss.omp_set_num_threads(os.cpu_count())
    DATA.mkdir(parents=True, exist_ok=True)
    tiles = conus_tiles()
    out: dict = {"tiles": len(tiles), "cpu": os.cpu_count(), "env_blas": os.environ.get("OPENBLAS_NUM_THREADS")}
    du = shutil.disk_usage(DATA)
    out["disk"] = {"total": du.total, "free": du.free}
    out["ram_bytes"] = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    t0 = time.time()
    read_block(tiles[700].url, 3, 3)
    out["one_block_s"] = round(time.time() - t0, 2)
    log("one block", s=out["one_block_s"])
    out["blocks"] = [block_throughput(tiles, 256, th, s) for s, th in ((1, 32), (2, 64), (3, 128))]
    log("blocks", res=out["blocks"])
    out["full_tiles"] = tile_throughput(tiles[100:], 16, 16)
    log("tiles", res=out["full_tiles"])
    out["kmeans"] = kmeans_speed(65_536, 1_000_000)
    log("kmeans", res=out["kmeans"])
    write_json(args.out, out)


if __name__ == "__main__":
    main()
