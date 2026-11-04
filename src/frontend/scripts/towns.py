"""Writes public/towns.json, the towns /app2 names its places by ("6 km NW of Amherst, MA"): every populated place of
5,000 people or more in GeoNames' cities5000 (https://download.geonames.org/export/dump/, CC BY 4.0) in the 43
countries of the index's regions (src/tools/earthgrep_tools/data/region_outlines.json.gz). City sections, historical,
abandoned and destroyed places are left out. Columns, not objects: name, lat, lon (2 decimals, about 1 km) and the
area a name is followed by (the state for the US, else the country).

Run from the repo root with the unzipped dump: uv run python src/frontend/scripts/towns.py cities5000.txt
"""

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REGIONS = ROOT / "src/tools/earthgrep_tools/data/region_outlines.json.gz"
TARGET = ROOT / "src/frontend/public/towns.json"
SKIP = {"PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"}  # GeoNames feature codes: section, historical, abandoned, destroyed


def main(source: Path) -> None:
    countries = {r.split("-")[0] for r in json.loads(gzip.decompress(REGIONS.read_bytes()))["fine"]}
    cols: dict[str, list[str | float]] = {"name": [], "lat": [], "lon": [], "area": []}
    for line in source.read_text(encoding="utf-8").splitlines():
        f = line.split("\t")  # geonameid, name, asciiname, alternatenames, lat, lon, class, code, country, cc2, admin1
        if f[8] not in countries or f[7] in SKIP:
            continue
        cols["name"].append(f[1])
        cols["lat"].append(round(float(f[4]), 2))
        cols["lon"].append(round(float(f[5]), 2))
        cols["area"].append(f[10] if f[8] == "US" else f[8])
    out = {"source": "GeoNames cities5000 (CC BY 4.0)", **cols}
    TARGET.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(cols['name']):,} towns in {len(countries)} countries, {TARGET.stat().st_size:,} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
