"""v2 inputs from the v1 results (never rewritten): sample, subset list, exact reference, early centroids and the
v1 result JSONs the report compares against. V1 = C10_V1_BUCKET.

    python -m c10.fetchv1
"""

import os
import subprocess

from c10.common import DATA, log

V1 = os.environ["C10_V1_BUCKET"]
FILES = {
    "sample/sample-int8.npy": "sample/sample-int8.npy",
    "sample/sample-ids.npy": "sample/sample-ids.npy",
    "sample/sub-25000000.npy": "sample/sub-25000000.npy",
    "sample/sample.json": "sample/sample.json",
    "subset.json": "subset.json",
    "exact/exact.npz": "exact-v1/exact.npz",
    "exact/exact-summary.json": "exact-v1/exact-summary.json",
    "step0-probe.json": "v1/step0-probe.json",
}
for label in ("k65536", "k131072", "k65536-sub25000000"):
    k = label.split("-")[0][1:]
    FILES[f"train-{label}/centroids-k{k}.npy"] = f"v1/train-{label}/centroids-k{k}.npy"
    FILES[f"train-{label}/train.json"] = f"v1/train-{label}/train.json"
    FILES[f"eval-{label}/eval.json"] = f"v1/eval-{label}/eval.json"
    FILES[f"assign-{label}/assign.json"] = f"v1/assign-{label}/assign.json"


def main() -> None:
    for rel, local in FILES.items():
        dst = DATA / local
        if dst.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", f"{V1}/{rel}", str(dst)], check=True)
    log("done", files=len(FILES))


if __name__ == "__main__":
    main()
