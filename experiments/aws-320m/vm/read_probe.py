"""Read speed of the AEF mirror from inside us-west-2: Source Cooperative's CDN vs the S3 bucket directly.

Reads the same random CONUS 2024 tiles from both bases, whole tile at 320 m and (fewer tiles) at 40 m, first one at
a time, then 16 in parallel. One JSON line per read and one summary line per (base, level, mode).
"""

import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from earthgrep.aef import load_index, read_level

BASES = {
    "cdn": "https://data.source.coop/",
    "s3": "https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/",
}
PREFIX = "s3://us-west-2.opendata.source.coop/"
CONUS = (-125.0, 24.5, -66.9, 49.4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache-dir", type=Path, required=True)
    ap.add_argument("--tiles320", type=int, default=32)
    ap.add_argument("--tiles40", type=int, default=4)
    ap.add_argument("--parallel", type=int, default=16)
    a = ap.parse_args()

    idx = load_index(a.cache_dir, "sourcecoop")
    w, s, e, n = CONUS
    sel = idx[(idx.year == 2024) & (idx.wgs84_west > w) & (idx.wgs84_east < e) & (idx.wgs84_south > s)]
    sel = sel[sel.wgs84_north < n]
    paths = sorted(sel.path.tolist())
    random.Random(0).shuffle(paths)
    out = a.out.open("a")

    def emit(rec: dict) -> None:
        out.write(json.dumps(rec) + "\n")
        out.flush()
        print(json.dumps(rec), flush=True)

    def one(base: str, path: str, level: int) -> dict:
        t0 = time.time()
        try:
            layer = read_level(BASES[base] + path[len(PREFIX) :], level)
            rec = {"bytes": int(layer.data.nbytes), "shape": list(layer.data.shape), "ok": True}
        except Exception as exc:  # a failed read is a result too
            rec = {"ok": False, "error": repr(exc)[:200]}
        return {"base": base, "level": level, "tile": path.rsplit("/", 1)[-1], "s": round(time.time() - t0, 3)} | rec

    # Each (level, mode) gets its own tiles: GDAL caches blocks inside the process, so re-reading a tile would flatter
    # the second pass. Both bases read the same tiles (different URLs, so no shared cache).
    start = 0
    for level, count in ((320, a.tiles320), (40, a.tiles40)):
        for mode, workers in (("serial", 1), ("parallel", a.parallel)):
            tiles = paths[start : start + count]
            start += count
            for base in BASES:
                t0 = time.time()
                with ThreadPoolExecutor(workers) as ex:
                    recs = list(ex.map(lambda p, b=base, lv=level: one(b, p, lv), tiles))
                wall = time.time() - t0
                for r in recs:
                    emit(r | {"mode": mode})
                ok = [r for r in recs if r["ok"]]
                mb = sum(r["bytes"] for r in ok) / 1e6
                emit(
                    {
                        "summary": "read",
                        "base": base,
                        "level": level,
                        "mode": mode,
                        "tiles": len(tiles),
                        "ok": len(ok),
                        "wall_s": round(wall, 2),
                        "tiles_per_s": round(len(ok) / wall, 2),
                        "decoded_MB_per_s": round(mb / wall, 1),
                        "median_tile_s": sorted(r["s"] for r in ok)[len(ok) // 2] if ok else None,
                    }
                )


if __name__ == "__main__":
    main()
