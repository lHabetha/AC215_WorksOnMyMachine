"""A synthetic index with the size and layout of the full CONUS 40 m index, made from the 320 m build.

40 m has 64 x the cells of 320 m (8 x 8). Each cluster block of each state is written `--factor` times (vectors,
then cell ids, as in the real format), so every cluster holds 64 x its cells and a 0.4 % scan reads the same number of
bytes from the same kind of file as the real 40 m index would (~385 GB for CONUS). Results are duplicates, so this
measures speed only (disk, decode, scoring, concurrency), never recall. The search service loads it like any build.
"""

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np

DIM = 64


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True, help="a finished 320 m build directory")
    ap.add_argument("--dst", type=Path, required=True)
    ap.add_argument("--factor", type=int, default=64)
    a = ap.parse_args()

    m = json.loads((a.src / "manifest.json").read_text())
    a.dst.mkdir(parents=True, exist_ok=True)
    shutil.copy(a.src / "centroids.f32", a.dst / "centroids.f32")
    regions = [r for r in m["regions"] if (a.src / f"{r}.bin").is_file()]
    t0, total = time.time(), 0
    for r in regions:
        t1 = time.time()
        off = np.fromfile(a.src / f"{r}.offsets", dtype="<u8").reshape(-1, 2)
        raw = np.memmap(a.src / f"{r}.bin", dtype=np.uint8, mode="r")
        new = np.zeros_like(off)
        pos = 0
        with (a.dst / f"{r}.bin").open("wb", buffering=64 << 20) as f:
            for c, (o, n) in enumerate(off.tolist()):
                new[c] = (pos, n * a.factor)
                if n:
                    vec = raw[o : o + n * DIM].tobytes()
                    ids = raw[o + n * DIM : o + n * (DIM + 8)].tobytes()
                    for _ in range(a.factor):
                        f.write(vec)
                    for _ in range(a.factor):
                        f.write(ids)
                pos += n * a.factor * (DIM + 8)
        new.astype("<u8").tofile(a.dst / f"{r}.offsets")
        total += pos
        print(json.dumps({"region": r, "bytes": pos, "s": round(time.time() - t1, 1)}), flush=True)
    m |= {
        "build_id": a.dst.name,
        "level_m": 40,
        "synthetic": f"each 320 m cluster block of {m['build_id']} written {a.factor} times",
    }
    (a.dst / "manifest.json").write_text(json.dumps(m, indent=1))
    s = time.time() - t0
    print(json.dumps({"summary": "synth40", "bytes": total, "s": round(s, 1), "GB_per_s": round(total / s / 1e9, 2)}))


if __name__ == "__main__":
    main()
