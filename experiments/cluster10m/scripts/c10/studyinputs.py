"""Study step: inputs from the earlier runs (only read): the subset list, the study OSM tables, the v1/v2 result
JSONs the report compares (k = 65,536 early vs converged).

    python -m c10.studyinputs
"""

import os
import subprocess

from c10.common import BUCKET, DATA, log

V1 = os.environ["C10_V1_BUCKET"]
FILES = {
    f"{V1}/subset.json": "subset.json",
    f"{BUCKET}/osm/classes.parquet": "osm/classes.parquet",
    f"{BUCKET}/osm/context.parquet": "osm/context.parquet",
    f"{BUCKET}/osm/osm-summary.json": "osm/osm-summary.json",
    f"{V1}/eval-k65536/eval.json": "prev/v1-eval-k65536.json",
    f"{V1}/v2/eval-k65536/eval.json": "prev/v2-eval-k65536.json",
    f"{V1}/v2/train-k65536/train.json": "prev/v2-train-k65536.json",
    f"{V1}/v2/assign-k65536/assign.json": "prev/v2-assign-k65536.json",
    f"{V1}/v2/reingest.json": "prev/v2-reingest.json",
    f"{V1}/step0-probe.json": "prev/v1-step0-probe.json",
}


def main() -> None:
    for src, rel in FILES.items():
        dst = DATA / rel
        if dst.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", src, str(dst)], check=True)
    log("done", files=len(FILES))


if __name__ == "__main__":
    main()
