"""Study E4 / E7: a converged index (train -> assign -> layout -> recall eval) for one label.

    python -m c10.studyidx --label k131072                # E4
    python -m c10.studyidx --label k65536-sub25000000     # E7

The v2 pipeline queued exactly these chains with the converged procedure (c10.train2: explicit iterations, float64
check metric, relative change < 1e-4 twice, max 50, empty clusters re-seeded; all 100M points, no FAISS subsampling)
before the study took over. If v2 finished a chain (its eval_<label>.ok marker), its results are used; otherwise the
chain runs here with the same modules, under DATA/e4 and BUCKET/e4. Writes DATA/results/index-<label>.json with the
prefix that holds the results (read by c10.studye3 and the report).
"""

import argparse
import os
import subprocess
import sys

from c10.common import BUCKET, DATA, log, upload, write_json

V1 = os.environ["C10_V1_BUCKET"]
V2 = V1 + "/v2"


def exists(url: str) -> bool:
    return subprocess.run(["gcloud", "storage", "ls", url], capture_output=True).returncode == 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True, choices=["k131072", "k65536-sub25000000"])
    args = p.parse_args()
    label = args.label
    k = label.split("-")[0][1:]
    if exists(f"{V2}/steps/eval_{label}.ok"):
        prefix = V2
    else:
        prefix = f"{BUCKET}/e4"
        e4 = DATA / "e4"
        env = os.environ | {"C10_DATA": str(e4), "C10_BUCKET": prefix, "OPENBLAS_NUM_THREADS": "64", "OMP_NUM_THREADS": "64"}
        out = e4 / f"train-{label}"
        init = e4 / "v1" / f"train-{label}" / f"centroids-k{k}.npy"
        sub = ["--sub", str(e4 / "sample" / "sub-25000000.npy")] if "sub" in label else []
        py = [sys.executable, "-m"]
        steps = [
            [*py, "c10.fetchv1"],
            [*py, "c10.train2", "--k", k, "--init", str(init), "--out", str(out), *sub],
            [*py, "c10.assign", "--label", label, "--centroids", str(out / f"centroids-k{k}.npy")],
            [*py, "c10.layout", "--label", label],
            [*py, "c10.evalivf", "--label", label, "--centroids", str(out / f"centroids-k{k}.npy"),
             "--exact", str(e4 / "exact-v1" / "exact.npz")],
        ]
        for cmd in steps:
            log("run", cmd=" ".join(cmd[2:4]))
            blas = "64" if cmd[3] in ("c10.train2", "c10.assign") else "1"
            subprocess.run(cmd, env=env | {"OPENBLAS_NUM_THREADS": blas, "OMP_NUM_THREADS": blas}, check=True)
            if cmd[3] == "c10.train2":
                subprocess.run(["gcloud", "storage", "rsync", "--recursive", str(out), f"{prefix}/train-{label}"], check=True)
        # free the SSD: the cluster-ordered copy is only needed for the latency measurement just done
        subprocess.run(["rm", "-rf", str(e4 / "work" / f"layout-{label}" / "vectors.npy"),
                        str(e4 / "work" / f"layout-{label}" / "ids.npy")], check=True)
    for rel, name in ((f"eval-{label}/eval.json", "eval.json"), (f"train-{label}/train.json", "train.json"),
                      (f"assign-{label}/assign.json", "assign.json")):
        dst = DATA / "idx" / label / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", f"{prefix}/{rel}", str(dst)], check=True)
    res = {"label": label, "prefix": prefix}
    write_json(DATA / "results" / f"index-{label}.json", res)
    upload(DATA / "results" / f"index-{label}.json", f"results/index-{label}.json")
    log("done", **res)


if __name__ == "__main__":
    main()
