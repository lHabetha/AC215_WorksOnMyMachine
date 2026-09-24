# first-tests — feasibility tests on a laptop, no GCP

Reads the AlphaEarth Satellite Embedding COGs straight from the Source Cooperative
HTTPS mirror (no login, range reads only). Under 1 GB of disk, no GPU.

```bash
cd experiments/first-tests
uv sync                                   # installs rasterio, geopandas, scipy, folium, ...
uv run test1_topaz_similar.py             # click-to-find-similar inside one tile, threshold sweep, map
uv run test1_topaz_similar.py --lat 34.20 --lon -119.18 --name oxnard   # another concept, another tile
uv run test2_far_transfer.py              # same click scored on tiles 200-700 km away + multi-seed prototype
uv run test3_timeseries.py                # year-by-year vector drift at a few points (slow, ~10 min)
```

Outputs go to `out/` (HTML maps on a satellite basemap plus JSON), the 78 MB tile index
is cached in `data/`. Both are git-ignored.

- `aef.py`: tile lookup from `aef_index.parquet`, s3→https URL mapping, overview reads,
  de-quantisation, connected components, folium map. Data specs cite the dataset README.
- `test1_topaz_similar.py`, `test2_far_transfer.py`, `test3_timeseries.py`: see the docstrings.

Results so far are recorded in [`docs/feasibility.md`](../../docs/feasibility.md).
Coordinates of the far-away farms in test 2/3 are from memory and marked `[verify]`;
replace them with EIA-860 records when we have them.
