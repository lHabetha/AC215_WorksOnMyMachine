"""Atlas P0.5: profile the fast exact engine (256 queries) at 40 m (resident) and 10 m (streamed from the SSD).

    python -m c10.benchexact

Queries: 256 random valid 40 m cells' vectors (the same at 10 m). k = 20,000 at 40 m and 320,000 at 10 m (the study's
equal-ground-area depths). "Before": the study's bench40m.exact passes (study/exact/l*.json, 119 queries).
Output DATA/perf/bench.json (stage seconds, GMAC/s, GB/s).
"""

import json
import os
import subprocess
import time

import numpy as np

from c10.common import DATA, log, upload, write_json
from c10.fastexact import resident_blocks, resident_dir, search, stream_blocks


def main() -> None:
    rng = np.random.default_rng(0)
    vec = np.load(resident_dir(40) / "vectors.npy", mmap_mode="r")
    pick = np.sort(rng.choice(len(vec), 256, replace=False))
    q = np.asarray(vec[pick]).astype(np.float32)
    q = (q / 127.5) ** 2 * np.sign(q)
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    res = {"queries": 256, "threads": os.cpu_count()}
    for level, k, src in ((40, 20_000, "resident"), (10, 320_000, "stream")):
        for attempt in ("cold", "warm") if level == 40 else ("cold",):
            if attempt == "cold":
                subprocess.run(["sudo", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], check=False)
            blocks = resident_blocks(level) if src == "resident" else stream_blocks(level, readers=24)
            t0 = time.time()
            _, _, st = search(blocks, q, k, workers=48 if level == 40 else 40)
            wall = time.time() - t0
            st["wall_s"] = round(wall, 1)
            st["gb_per_s_int8"] = round(st["cells"] * 64 / wall / 1e9, 2)
            res[f"l{level}-{attempt}"] = st
            log("bench", level=level, attempt=attempt, **{k2: st[k2] for k2 in ("wall_s", "gmac_per_s_wall", "gb_per_s_int8", "cells")})
    before = {}
    v1 = os.environ["C10_V1_BUCKET"]
    for lv in (40, 20, 10):
        r = subprocess.run(["gcloud", "storage", "cat", f"{v1}/study/exact/l{lv}.json"], capture_output=True, text=True)
        if r.returncode == 0:
            m = json.loads(r.stdout)
            m["gmac_per_s_wall"] = round(m["n_valid"] * m["queries"] * 64 / m["scan_s"] / 1e9, 1)
            m["gb_per_s_int8"] = round(m["cells"] * 64 / m["scan_s"] / 1e9, 2)
            before[f"l{lv}"] = m
    res["before_study_passes"] = before
    out = DATA / "perf" / "bench.json"
    write_json(out, res)
    upload(out, "perf/bench.json")


if __name__ == "__main__":
    main()
