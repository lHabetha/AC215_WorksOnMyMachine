# first-osm-tests — seeds from OpenStreetMap, search over the contiguous US

Test 6: airports. ~50 `aeroway=aerodrome` outlines from OSM become seed vectors; the mean seed vector is scored
against every 80 m cell of the contiguous US (1,532 tiles, 2024) and objects are ranked without a threshold;
the top objects are matched back against every OSM aerodrome for precision/recall. No model filters anything.

```bash
cd experiments/first-osm-tests
uv sync
uv run python -u test6_airport_seeds.py      # aerodrome fetch (Overpass, cached under data/osm/), outlines via the OSM API, rule-based seed pick, 3 seed strategies + LOO comparison
uv run python -u test6_airport_search.py     # the country-wide run: 1,532 tiles, 64 min with 3 parallel readers; checkpoints every 50 tiles
uv run python -u test6_airport_search.py --resume   # continue after an interruption
uv run report6.py                            # -> out/test6_report.html (reads out/test6_reading.html for the hand-written reading)
```

- `osm.py`: Overpass client (POST, retries, three servers, 2 s pacing, JSON cache keyed by query hash) for the bulk
  aerodrome list in 5°×5° chunks with `out center tags` (chunks that time out are quartered; never ask Overpass for
  `bb`), the main OSM API v0.6 for outlines of selected elements (`/way/{id}/full.json`, reliable), plus unused
  runway-fetch and Overture (OSM-derived GeoParquet via DuckDB) routes.
- Results of the 24 Sep 2026 run: `out/test6_seeds.json`, `out/test6_airports.json` (git-ignored, regenerable);
  the report is copied to `docs/reports/`. See `docs/feasibility.md` for the summary and `docs/speed-plan.md` for
  why a run takes an hour and how to make it seconds.
- `objects.py`: the object rules of test 5 (grow with 500 m gap bridging, 1 km pad, greedy ranking) plus rasterising
  WGS84 outlines onto a tile grid.
- Shared AEF helpers are imported from `../first-tests/aef.py`.
- Attribution: AlphaEarth Foundations Satellite Embedding dataset by Google and Google DeepMind (CC-BY 4.0);
  map data (c) OpenStreetMap contributors (ODbL).
