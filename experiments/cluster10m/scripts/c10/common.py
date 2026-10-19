"""Shared paths and helpers of the cluster10m night run (k-means centroids at full 10 m resolution).

Data: AlphaEarth Foundations Satellite Embedding V1, annual 2024, read at native 10 m from Google's bucket over
https://storage.googleapis.com (earthgrep.aef: anonymous reads work from the VM, measured 14 Oct 2026). The
AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).
"""

import json
import os
import subprocess
import time
from pathlib import Path

DATA = Path(os.environ.get("C10_DATA", "/mnt/data/c10"))
BUCKET = os.environ.get("C10_BUCKET", "")  # gs://earthgrep-dev-layers/cluster10m-<ts>
CACHE = Path(os.environ.get("C10_CACHE", "/mnt/data/cache"))
YEAR = 2024
BLOCK = 1024  # COG block size at 10 m (earthgrep.aef.read_window: 1024x1024 px, zstd, one block per band)
TILE = 8192


def log(msg: str, **kw: object) -> None:
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "msg": msg, **kw}), flush=True)


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(path)


def gsutil(*args: str) -> None:
    subprocess.run(["gcloud", "storage", *args], check=True)


def upload(local: Path, rel: str) -> None:
    """Copy a file or directory to BUCKET/rel (never deletes anything in the bucket)."""
    if not BUCKET:
        return
    if local.is_dir():
        gsutil("rsync", "--recursive", str(local), f"{BUCKET}/{rel}")
    else:
        gsutil("cp", str(local), f"{BUCKET}/{rel}")


def fetch(rel: str, local: Path) -> bool:
    """Download BUCKET/rel to local if it exists there; True when local now exists."""
    if local.exists():
        return True
    if not BUCKET:
        return False
    local.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["gcloud", "storage", "cp", f"{BUCKET}/{rel}", str(local)], capture_output=True)
    return r.returncode == 0 and local.exists()


def conus_tiles() -> list:
    """The 1,532 CONUS tiles of 2024 (earthgrep.regions.conus_land, as in every earlier test), Google's URLs."""
    from earthgrep.regions import conus_land, tiles_in_shape

    return tiles_in_shape(CACHE, YEAR, conus_land(CACHE), "gcs")
