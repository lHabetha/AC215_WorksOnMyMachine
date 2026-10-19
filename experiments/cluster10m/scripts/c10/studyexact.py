"""Study step: exact top cells of every study query at one level, all queries in ONE pass (bench40m.exact_scan).

    python -m c10.studyexact --level 10

Top cells kept: st.TOP_N (the same 32 km2 of ground at every level). Output DATA/exact/l{level}.npz (ids, scores,
qids) and l{level}.json (scan seconds, cells), uploaded. Shards are deleted after the merge (they can be large).
--test-only: the same scan over the TEST tiles only (E2's held-out half; a global list filtered to those tiles can
run short when a query's best cells lie in the TRAIN tiles); ids are converted to the full subset's tile numbers;
output l{level}-test.npz.
"""

import argparse
import json
import shutil
import time

import numpy as np

from c10.common import DATA, log, upload, write_json
from c10.st import TOP_N, layer


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--level", type=int, required=True)
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--test-only", action="store_true")
    args = p.parse_args()
    from bench40m.exact import BINS, exact_scan
    from earthgrep_index.layerview import LayerView

    lay = layer(args.level)
    full_ids = lay.tile_ids
    tag = f"l{args.level}"
    if args.test_only:
        train = set(json.loads((DATA / "seeds" / "queries.json").read_text())["train_tiles"])
        lay = LayerView(lay.layer_dir, [t for i, t in enumerate(full_ids) if i not in train])
        tag += "-test"
    q = np.load(DATA / "seeds" / f"q-l{args.level}.npy")
    qids = [x["qid"] for x in json.loads((DATA / "seeds" / "queries.json").read_text())["queries"]]
    shard_dir = DATA / "work" / f"exact-{tag}"
    t0 = time.time()
    res = exact_scan(lay, q, TOP_N[args.level], BINS, args.workers, shard_dir)
    scan_s = time.time() - t0
    out = DATA / "exact"
    out.mkdir(parents=True, exist_ok=True)
    ids = res["ids"]
    if args.test_only:  # tile numbers of the test layer -> tile numbers of the full subset
        to_full = np.array([full_ids.index(t) for t in lay.tile_ids], np.int64)
        ok = ids >= 0
        ids = ids.copy()
        ids[ok] = (to_full[ids[ok] >> 32] << 32) | (ids[ok] & 0xFFFFFFFF)
    np.savez(out / f"{tag}.npz", ids=ids, scores=res["scores"], qids=np.array(qids))
    meta = {"level": args.level, "test_only": args.test_only, "tiles": len(lay.tiles), "queries": len(qids), "top_n": TOP_N[args.level], "n_valid": int(res["n_valid"]),
            "cells": int(sum(t.n_cells for t in lay.tiles)), "scan_s": round(scan_s, 1), "workers": args.workers,
            "shards_reused": int(res["shards_reused"])}
    write_json(out / f"{tag}.json", meta)
    shutil.rmtree(shard_dir, ignore_errors=True)
    upload(out / f"{tag}.npz", f"exact/{tag}.npz")
    upload(out / f"{tag}.json", f"exact/{tag}.json")
    log("done", **meta)


if __name__ == "__main__":
    main()
