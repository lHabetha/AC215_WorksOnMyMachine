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
uv run report.py                          # -> out/report.html: explanations, exact numbers, satellite chips, Google Maps links
uv run python -u test4_seed_search.py     # 8 confirmed solar seeds, 117 tiles (S. CA / NV / AZ), top-20 distinct hits, ~9 min
uv run report4.py                         # -> out/test4_report.html: write-up, seed + hit chips, Google/Apple Maps links, plots
uv run python -u test5_seed_objects.py    # test 4 redone at object level: seed farms excluded as objects, top-30 objects, leave-one-out recall, ~10 min
uv run report5.py                         # -> out/test5_report.html (reads out/test5_reading.html for the hand-written reading section)
```

## How to check a result

Every number the tests produce is tied to a coordinate, and every coordinate can be opened in independent imagery:

1. `out/report.html` explains each test in plain words, lists every result with its lat/lon, shows a 3 km Esri
   satellite chip with a ring at the exact point, and links the point in Google Maps (satellite) and Google Earth.
2. The interactive maps (`out/test1_*.html`, `out/test2_*.html`) draw the similarity heatmap (red ≥ 0.9, orange ≥ 0.85,
   yellow ≥ 0.8, pale ≥ 0.75) over satellite imagery; toggle layers top-right, click any circle for coordinates and a
   Google Maps link, click anywhere on the map to read lat/lon.
3. The JSON next to each map holds the raw numbers (component centres, similarities, sizes, tile URLs).

Outputs go to `out/` (HTML maps on a satellite basemap plus JSON), the 78 MB tile index
is cached in `data/`. Both are git-ignored.

- `aef.py`: tile lookup from `aef_index.parquet`, s3→https URL mapping, overview reads,
  de-quantisation, connected components, folium map. Data specs cite the dataset README.
- `test1_topaz_similar.py`, `test2_far_transfer.py`, `test3_timeseries.py`: see the docstrings.

Results so far are recorded in [`docs/feasibility.md`](../../docs/feasibility.md).
Coordinates of the far-away farms in test 2/3 are from memory and marked `[verify]`;
replace them with EIA-860 records when we have them.

## Making a shareable PDF of a report

The HTML reports load their satellite chips live from Esri. To get a single file with the images baked in and the map
links still clickable: embed the chips as data URIs into a print copy (see the snippet used for test 5, kept in the
git history of `docs/reports/`), then print it with headless Chrome:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --no-pdf-header-footer \
  --virtual-time-budget=30000 --print-to-pdf=out/test5_report.pdf "file://$PWD/out/test5_report_print.html"
```

Finished reports live in `docs/reports/` as both `.html` and `.pdf`.
