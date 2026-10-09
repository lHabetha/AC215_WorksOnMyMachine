# ingest

**Milestone:** MS2

Reads the AEF COGs once and writes the per-level layers the search tiers use.

## Inputs and outputs

In: AEF COGs (Source Cooperative HTTPS mirror; Google's bucket from a same-region VM). Out: `data/layers/{year}/l{level}/` int8 vectors per tile + transform/CRS.

## Run

```bash
uv run python -m earthgrep_ingest --year 2024 --levels 320 80 20 --bbox -120.5 35 -119.5 36
docker compose run --rm ingest --year 2024 --levels 320 80 20 --bbox -120.5 35 -119.5 36   # if in compose, else: docker build -f src/ingest/Dockerfile -t earthgrep-ingest .
```

## Status

CLI skeleton. Next: port the tile loop from `experiments/first-osm-tests/test6_airport_search.py` onto `earthgrep.aef.read_level`, parallel readers, resume, then produce `data/sample/`.

## Open

Storage format (D4). Whether l20 is stored or l10 read on demand (D3). See `docs/decisions.md`.
