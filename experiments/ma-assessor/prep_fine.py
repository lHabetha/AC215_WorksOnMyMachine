"""The 2025 photos at their own 7.5 cm (RGB, 1,500 m tiles of 20,000 px), for sharp pictures and close looks."""

import collections
import glob
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

os.environ.update(GDAL_NUM_THREADS="2", GDAL_CACHEMAX="256")
import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from prep_tiles import key, vsi  # noqa: E402

OUT, RAW, N, R = "/nvme/fine", "/nvme/raw/coq2025_jp2", 20000, 0.075


def job(name: str, x: int, y: int, zips: list[str]) -> str:
    out = f"{OUT}/{name}.tif"
    if os.path.exists(out):
        return "have"
    prof = {"driver": "GTiff", "width": N, "height": N, "count": 3, "dtype": "uint8", "crs": "EPSG:6348",
            "tiled": True, "blockxsize": 512, "blockysize": 512, "interleave": "pixel", "photometric": "RGB",
            "transform": rasterio.transform.from_origin(x, y + 1500, R, R)}  # fmt: skip
    a = np.zeros((3, N, N), np.uint8)
    for z in zips:
        with rasterio.open(vsi(z)) as d:
            if abs(d.res[0] - R) > 1e-6:
                return f"{name}: {d.res[0]} m photo, left out"
            c0, r0 = round((d.bounds.left - x) / R), round((y + 1500 - d.bounds.top) / R)
            q = d.read([1, 2, 3])
            cs, rs = max(0, c0), max(0, r0)
            ce, re_ = min(N, c0 + q.shape[2]), min(N, r0 + q.shape[1])
            a[:, rs:re_, cs:ce] = q[:, rs - r0 : re_ - r0, cs - c0 : ce - c0]
    with rasterio.open(out + ".tmp", "w", **prof) as o:
        o.write(a)
    os.rename(out + ".tmp", out)
    return "ok"


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    g = collections.defaultdict(list)
    for z in glob.glob(f"{RAW}/*.zip"):
        g[key(z)].append(z)
    t0, c = time.time(), collections.Counter()
    with ProcessPoolExecutor(24) as ex:
        for f in as_completed([ex.submit(job, *k, zs) for k, zs in g.items()]):
            try:
                c[f.result()] += 1
            except Exception as e:
                c["BAD " + repr(e)[:200]] += 1
    print(dict(c), round(time.time() - t0), "s")
    sys.exit(0)
