"""Writes public/us-states.json, the outlines the map draws around the states a search covers: the 49 searchable
regions (48 states and DC) of src/tools/earthgrep_tools/data/states_2024.geojson.gz (US Census 2024 cartographic
boundaries, public domain), simplified to 0.004 degrees (about 400 m), sharp enough for Rhode Island seen whole.

Run from the repo root: uv run python src/frontend/scripts/us_states.py
"""

import gzip
import json
from pathlib import Path
from typing import Any

from shapely.geometry import mapping, shape

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "src/tools/earthgrep_tools/data/states_2024.geojson.gz"
TARGET = ROOT / "src/frontend/public/us-states.json"
TOLERANCE = 0.004


def rounded(coords: Any) -> Any:
    return [round(coords[0], 3), round(coords[1], 3)] if isinstance(coords[0], float) else [rounded(c) for c in coords]


def main() -> None:
    features = []
    for f in json.loads(gzip.decompress(SOURCE.read_bytes()))["features"]:
        if not f["properties"]["searchable"]:
            continue
        g = mapping(shape(f["geometry"]).simplify(TOLERANCE, preserve_topology=True))
        rid = f["properties"]["id"]
        features.append({"type": "Feature", "id": rid, "properties": {"id": rid},
                         "geometry": {"type": g["type"], "coordinates": rounded(g["coordinates"])}})  # fmt: skip
    TARGET.write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")))
    print(f"{len(features)} regions, {TARGET.stat().st_size:,} bytes -> {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
