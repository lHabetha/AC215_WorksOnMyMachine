# Resources

Data sources, compute, tooling and prior work. Moved here from the root README on 19 Oct 2026, unchanged. The data table is current. The compute plan is from Sep 2026, and Experiments 1–5 (`experiments.md`) and D12 (`decisions.md`) replace it.

## Data (all public)

| Resource | What | Where | Notes |
|---|---|---|---|
| AlphaEarth Satellite Embedding V1 | 64-d int8 embeddings, 10 m, 2017–2025 | Earth Engine `GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL` | needs a registered Cloud project |
| same, as Cloud Optimized GeoTIFFs | 8192×8192 px tiles per year and UTM zone, with overview pyramids | `gs://alphaearth_foundations/satellite_embedding/v1/annual/{year}/{zone}/` | bucket is publicly listable; billing mode ("provider pays") to verify |
| same, HTTPS mirror | identical COGs plus `aef_index.parquet` tile index | `https://data.source.coop/tge-labs/aef/v1/annual/` | no login, plain range reads; what the first tests use |
| Format README | bucket layout, file naming, de-quantisation | https://developers.google.com/earth-engine/guides/aef_on_gcs_readme | de-quantise with `((v/127.5)**2) * sign(v)`, −128 = masked |
| OpenStreetMap | polygons for solar, wind, greenhouse, quarry, port, airfield, … | Geofabrik `north-america/us-latest.osm.pbf` | ODbL; bulk via `osmium`, never Overpass |
| EIA-860 / 860M | every US generator with coordinates and operating date | https://www.eia.gov/electricity/data/eia860/ | change-query ground truth |
| Sentinel-2 L2A | true-colour chips for the UI and the verifier | AWS Open Data `sentinel-cogs` / Planetary Computer / Earth Engine | not used for modelling |

Required attribution wherever the data or derived layers are shown: *"The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind."* (CC-BY 4.0)

## Compute and infrastructure (planned)

- **Laptops + Docker** for development against `data/sample/` (course requires `docker compose up` on sample data).
- **GCS bucket** as the shared data store and DVC remote (~300–500 GB for two years at 100 m).
- **One shared VM** (medium CPU, 32 GB RAM, 0.5–1 TB disk) for pooling jobs and the in-RAM 300 m index; switched off when idle.
- **Cloud Run** for API, planner, verifier, frontend; **Vertex AI** for the probe-training pipeline and Gemini; **GKE** for the final deployment.
- **GitHub Actions** for CI/CD, **Weights & Biases** for experiment tracking.
- Estimated semester cost: $300–700 on GCP, within course credits. Which GCP project/account we use is still open.

## Tooling

Python 3.14 (experiments: 3.12), [uv](https://docs.astral.sh/uv/), rasterio/GDAL, numpy/scipy, geopandas, DuckDB, FastAPI, MapLibre GL, DVC, Docker.

## Prior work we build on (and must beat)

- Google Earth Engine tutorials and the BigQuery vector-search tutorial for this dataset.
- [`yagays/alphaearth-embeddings`](https://github.com/yagays/alphaearth-embeddings): FAISS similarity search with a web UI over one region. Click-to-find-similar is table stakes, not our contribution.
- Full reference list in [`docs/CONTEXT.md`](CONTEXT.md#15-references).
