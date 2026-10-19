"""Study E5: serving numbers. Object-storage streaming throughput from this VM, then full-US extrapolations.

    python -m c10.studye5

Throughput: parallel HTTP range reads (OAuth token of the VM's service account) of CHUNK_MB chunks from EXISTING
objects (the l40 layer tiles, ~268 MB each; nothing is uploaded), at 16 / 64 / 128 parallel streams; every stream
reads ROUNDS chunks; GB/s = bytes / wall time; time to first byte per request is recorded. Output
DATA/results/e5.json; the extrapolation tables are computed in the report from it and the v2 measurements.
"""

import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

from c10.common import DATA, log, upload, write_json

QUICK = bool(os.environ.get("C10_E5_QUICK"))  # smoke runs
CHUNK_MB = (64,) if QUICK else (64, 128, 256)
STREAMS = (16,) if QUICK else (16, 64, 128)
ROUNDS = 2
TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"


def token() -> str:
    return requests.get(TOKEN_URL, headers={"Metadata-Flavor": "Google"}, timeout=10).json()["access_token"]


def objects() -> list[tuple[str, int]]:
    out = subprocess.run(["gcloud", "storage", "ls", "-l", "gs://earthgrep-dev-layers/layers/2024/l40/**/*.npy"],
                         capture_output=True, text=True, check=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].startswith("gs://"):
            rows.append((parts[2], int(parts[0])))
    return rows


def read_range(sess: requests.Session, url: str, start: int, length: int, tok: str) -> tuple[int, float]:
    t0 = time.time()
    r = sess.get(url, headers={"Authorization": f"Bearer {tok}", "Range": f"bytes={start}-{start + length - 1}"},
                 stream=True, timeout=300)
    r.raise_for_status()
    ttfb, n = None, 0
    for piece in r.iter_content(16 << 20):
        if ttfb is None:
            ttfb = time.time() - t0
        n += len(piece)
    return n, ttfb or 0.0


def main() -> None:
    objs = objects()
    rng = np.random.default_rng(0)
    tok = token()
    results = []
    for chunk in CHUNK_MB:
        size = chunk << 20
        cand = [(u, s) for u, s in objs if s >= size]
        for streams in STREAMS:
            jobs = []
            for _ in range(streams * ROUNDS):
                u, s = cand[int(rng.integers(len(cand)))]
                start = int(rng.integers(0, s - size + 1))
                jobs.append(("https://storage.googleapis.com/" + u[5:], start))
            sessions = [requests.Session() for _ in range(streams)]
            t0 = time.time()
            with ThreadPoolExecutor(streams) as pool:
                got = list(pool.map(lambda ij, ss=sessions, n=streams, sz=size: read_range(ss[ij[0] % n], ij[1][0],
                                                                                         ij[1][1], sz, tok),
                                    enumerate(jobs)))
            wall = time.time() - t0
            total = sum(g[0] for g in got)
            row = {"chunk_mb": chunk, "streams": streams, "bytes": total, "wall_s": round(wall, 2),
                   "gb_per_s": round(total / wall / 1e9, 2), "ttfb_median_ms": round(1000 * float(np.median([g[1] for g in got])))}
            results.append(row)
            log("throughput", **row)
    out = DATA / "results" / "e5.json"
    write_json(out, {"throughput": results, "objects_pool": len(objs)})
    upload(out, "results/e5.json")


if __name__ == "__main__":
    main()
