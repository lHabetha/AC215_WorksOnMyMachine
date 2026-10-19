"""Atlas inputs from the earlier runs (only read): the subset list, the study OSM tables, the study seeds/groups.

    python -m c10.atlasinputs
"""

import os
import subprocess

from c10.common import DATA, log

V1 = os.environ["C10_V1_BUCKET"]
FILES = {
    f"{V1}/subset.json": "subset.json",
    f"{V1}/study/osm/classes.parquet": "osm/classes.parquet",
    f"{V1}/study/osm/context.parquet": "osm/context.parquet",
    f"{V1}/study/osm/area.geojson": "osm/area.geojson",
}


def main() -> None:
    for src, rel in FILES.items():
        dst = DATA / rel
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["gcloud", "storage", "cp", src, str(dst)], check=True)
    log("done", files=len(FILES))


if __name__ == "__main__":
    main()
