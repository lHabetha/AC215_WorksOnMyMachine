# first-osm-tests — seeds from OpenStreetMap, search over the contiguous US

Test 6: airports. ~50 `aeroway=aerodrome` outlines from OSM become seed vectors; the mean seed vector is scored
against every 80 m cell of the contiguous US (1,532 tiles, 2024) and objects are ranked without a threshold;
the top objects are matched back against every OSM aerodrome for precision/recall. No model filters anything.

```bash
cd experiments/first-osm-tests
uv sync
uv run python -u test6_airport_seeds.py      # Overpass fetch (cached under data/osm/), seed pick, 3 seed strategies, LOO comparison  (~15-60 min, Overpass-bound)
uv run python -u test6_airport_search.py     # the country-wide run, ~1-2.5 h; checkpoints every 50 tiles to out/test6_checkpoint.json
uv run python -u test6_airport_search.py --resume   # continue after an interruption
uv run report6.py                            # -> out/test6_report.html (reads out/test6_reading.html for the hand-written reading)
```

- `osm.py`: Overpass client (POST, retries, three servers, 2 s pacing, JSON cache keyed by query hash), bulk aerodrome
  fetch in 5°×5° chunks with `out center tags` (never ask Overpass for `bb`: it times out), outline fetch with
  `out geom` for the few selected elements, runway/taxiway/apron fetch, and an Overture Maps (OSM-derived GeoParquet
  on S3, via DuckDB) fallback that was not needed.
- `objects.py`: the object rules of test 5 (grow with 500 m gap bridging, 1 km pad, greedy ranking) plus rasterising
  WGS84 outlines onto a tile grid.
- Shared AEF helpers are imported from `../first-tests/aef.py`.
- Attribution: AlphaEarth Foundations Satellite Embedding dataset by Google and Google DeepMind (CC-BY 4.0);
  map data (c) OpenStreetMap contributors (ODbL).
