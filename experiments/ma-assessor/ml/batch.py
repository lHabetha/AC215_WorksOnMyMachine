"""Run the detectors and the fused score over a whole view folder on a CPU server: one command, parallel, resumable.

    python batch.py <view folder> <out dir> --weights <ml-weights> --structures <structures.parquet> [--workers 64]

<view folder>: what `export_views.py` writes without --px (`<LOC_ID>_<view>_{a,b}.jpg`, `{a,b}n.png`, `views.jsonl`).
Writes <out dir>/{m,a,b,e,fused}.jsonl, one line per view, best candidate first. A view that fails gets
`"error"` and no candidates; it is never dropped. Work is done in parts of 32 views (<out dir>/parts/); a part is
renamed when it is complete, so running the same command again does only what is missing. Use a new <out dir> for
new weights. Every view uses the networks of its own fold (as in the evaluation) and the fusion model fitted on dev.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path
from typing import Any

for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[name] = "1"
os.environ["MA_DEVICE"] = "cpu"

PART = 32
METHODS = ("m", "a", "b", "e")
_S: dict[str, Any] = {}


def setup(folder: str, weights: str) -> None:
    import cv2
    import torch
    from b_seg import build_model
    from e_pair import pair_model

    from common import _structures

    cv2.setNumThreads(1)
    torch.set_num_threads(1)
    w = Path(weights)
    for fold in (0, 1):
        for tag, model, f in (("b", build_model(quiet=True), "b_unet"), ("e", pair_model(None), "e_pair")):
            state = torch.load(w / f"{f}_fold{fold}.pt", map_location="cpu", weights_only=True)
            model.load_state_dict(state)
            _S[f"{tag}{fold}"] = model.eval()
    _S.update(folder=Path(folder), sun=json.loads((w / "sun.json").read_text()), cpu=torch.device("cpu"))
    _S["fuse"] = json.loads((w / "fused.model.json").read_text())
    _structures().sindex  # noqa: B018  (builds the index once per worker)


def one(v: Any) -> dict[str, Any]:
    import a_classic
    import b_change
    import cv2
    import e_pair
    import m_record
    import numpy as np
    from b_seg import RES, fold_of, predict_img
    from fuse import apply, rows_of

    from common import read_pair

    sec: dict[str, float] = {}
    t = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal t
        sec[name] = round(time.perf_counter() - t, 3)
        t = time.perf_counter()

    a, b = read_pair(v, _S["folder"])
    k = v.m_per_px / RES
    size = (max(32, round(a.shape[1] * k)), max(32, round(a.shape[0] * k)))
    a3, b3 = (cv2.resize(x, size, interpolation=cv2.INTER_AREA) for x in (a, b))
    fold = fold_of(v.parcel_id)
    lap("read")
    out = {"m": m_record.detect(v)}
    lap("m")
    out["a"] = a_classic.detect(v, _S["sun"], (a, b))
    lap("a")
    # The same 8-bit rounding as the saved maps of the evaluation, so that both give the same numbers.
    pa, pb = ((predict_img(_S[f"b{fold}"], x[..., :3], _S["cpu"]) * 255).astype(np.uint8) / np.float32(255)
              for x in (a3, b3))  # fmt: skip
    out["b"] = b_change.detect(v, (pa, pb))[0]
    lap("b")
    p = (e_pair.predict_pair(_S[f"e{fold}"], a3, b3, _S["cpu"]) * 255).astype(np.uint8) / np.float32(255)
    out["e"] = e_pair.detect(v, p)
    lap("e")
    for cs in out.values():
        cs.sort(key=lambda c: -c["score"])
    f = _S["fuse"]
    outs = {n: {v.key: {"candidates": out[n.lower()]}} for n in f["names"]}
    cs, x, _ = rows_of(v.key, outs, f["names"])
    out["fused"] = sorted(apply(cs, x, np.array(f["coef"]), f["intercept"]), key=lambda c: -c["score"])
    lap("fused")
    return {"parcel_id": v.parcel_id, "view": v.view, "out": out, "sec": sec}


def part(job: tuple[int, list[Any], str]) -> int:
    i, views, parts = job
    target = Path(parts) / f"{i:05d}.jsonl"
    rows = []
    for v in views:
        try:
            rows.append(one(v))
        except Exception as e:
            rows.append(
                {"parcel_id": v.parcel_id, "view": v.view, "out": {}, "error": f"{type(e).__name__}: {e}"[:300]}
            )
    tmp = target.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in rows))
    tmp.replace(target)
    return len(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("views")
    ap.add_argument("out", type=Path)
    ap.add_argument("--weights", required=True)
    ap.add_argument("--structures", required=True)
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    os.environ["MA_STRUCTURES"] = str(Path(a.structures).resolve())  # read by common.py in the workers

    from common import load_views

    vs = load_views(Path(a.views))
    vs = vs[: a.limit] if a.limit else vs
    parts = a.out / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    plan = {"views": len(vs), "first": vs[0].key, "last": vs[-1].key, "part": PART}
    seen = a.out / "plan.json"
    if seen.exists() and json.loads(seen.read_text()) != plan:
        print(f"{a.out} holds results for another list of views: use a new output folder", file=sys.stderr)
        return 2
    seen.write_text(json.dumps(plan))
    jobs = [(i, vs[i * PART : (i + 1) * PART], str(parts)) for i in range((len(vs) + PART - 1) // PART)]
    todo = [j for j in jobs if not (parts / f"{j[0]:05d}.jsonl").exists()]
    print(f"{len(vs)} views, {len(jobs)} parts, {len(todo)} to do, {a.workers} workers", flush=True)
    t0, done = time.perf_counter(), 0
    if todo:
        ctx = mp.get_context("spawn")
        with ctx.Pool(min(a.workers, len(todo)), setup, (a.views, a.weights)) as pool:
            for n, got in enumerate(pool.imap_unordered(part, todo), 1):
                done += got
                if n % 20 == 0 or n == len(todo):
                    el = time.perf_counter() - t0
                    left = el / n * (len(todo) - n) / 60
                    print(f"{n}/{len(todo)} parts, {done / el:.1f} views/s, about {left:.0f} min left", flush=True)
    errors, sec = 0, {}
    files = {m: (a.out / f"{m}.jsonl.tmp").open("w") for m in (*METHODS, "fused")}
    for j in jobs:
        for line in (parts / f"{j[0]:05d}.jsonl").read_text().splitlines():
            r = json.loads(line)
            errors += "error" in r
            for k, s in r.get("sec", {}).items():
                sec[k] = sec.get(k, 0.0) + s
            for m, f in files.items():
                row = {"parcel_id": r["parcel_id"], "view": r["view"], "candidates": r["out"].get(m, [])}
                f.write(json.dumps(row | ({"error": r["error"]} if "error" in r else {})) + "\n")
    for m, f in files.items():
        f.close()
        (a.out / f"{m}.jsonl.tmp").replace(a.out / f"{m}.jsonl")
    per = {k: round(s / max(len(vs) - errors, 1), 3) for k, s in sec.items()}
    print(f"done in {time.perf_counter() - t0:.0f} s, {errors} views failed, CPU s per view {per}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
