# labels

**Milestone:** MS2

Seed places and ground truth.

## Inputs and outputs

In: Geofabrik `us-latest.osm.pbf` (osmium tags-filter), USPVDB, EIA-860, FAA NASR, MSHA. Out: `data/labels/osm/{concept}/`, `data/labels/{registry}/` (GeoParquet).

## Run

```bash
uv run python -m earthgrep_labels seeds --concept solar_farm
docker compose run --rm labels seeds --concept solar_farm   # if in compose, else: docker build -f src/labels/Dockerfile -t earthgrep-labels .
```

## Status

CLI skeleton. Overpass client for small interactive queries is in `experiments/first-osm-tests/osm.py`; bulk OSM must go through Geofabrik + osmium.

## Open

Concept list and tag mapping (CONTEXT §4.2). See `docs/decisions.md`.
