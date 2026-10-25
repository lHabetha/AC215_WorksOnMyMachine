# labels

> **MS2 status: not in the serving path.** Downloads the USPVDB solar registry used as ground truth in feasibility test 8; in MS2 the agent finds seeds live through `src/tools` (PostGIS OSM). It stays for reference and for MS3; the live MS2 system is described in [`docs/ms2/README.md`](../../docs/ms2/README.md).

**Milestone:** MS2

Seed places and ground truth.

## Inputs and outputs

- **`registry --name uspvdb`** (implemented): downloads USPVDB v4.0 (USGS/LBNL, public domain) and writes `data/labels/uspvdb/v4_0_20260414.parquet` (GeoParquet, WGS84). Columns: `facility_id`, `name`, `state`, `county`, `year`, `cap_ac_mw`, `sys_type`, `img_date`, `area_ha`, `geometry` (array footprint). Used as solar truth (`docs/decisions.md` D11).
- **`registry --name eia860 | faa | msha`:** not yet.
- **`seeds --concept ...`:** Geofabrik `us-latest.osm.pbf` → `osmium tags-filter` → seed places per concept in `data/labels/osm/{concept}/`. Not yet; the Overpass client for small interactive queries is in `experiments/first-osm-tests/osm.py`, and bulk OSM must go through Geofabrik + osmium.

## Run

```bash
uv run python -m earthgrep_labels registry --name uspvdb
```

## Attribution

USPVDB: "U.S. Large-Scale Solar Photovoltaic Database (USGS and LBNL), https://energy.usgs.gov/uspvdb", doi:10.5066/P9IA3TUS. OSM: "(c) OpenStreetMap contributors" (ODbL).
