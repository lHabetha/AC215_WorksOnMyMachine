# Earthgrep — team "Works on my Machine"

Harvard AC215 / APCOMP 215, Advanced Practical Data Science (MLOps & LLMOps), Fall 2026.

> Status: MS1 submitted ([`MS1/Earthgrep-MS1-Submitted.pdf`](MS1/Earthgrep-MS1-Submitted.pdf)); feasibility tests 1–8 done ([`docs/feasibility.md`](docs/feasibility.md)); Experiments 1–5 on GCP done ([`docs/experiments.md`](docs/experiments.md)); ingest, ANN index and evaluation working in `src/`, other components are skeletons; working towards MS2 (20 Oct).
> Everything in this repo is a starting point and open for adjustment.

## What we are building

Earthgrep is a search engine for the physical world. Click on a solar farm on a map and get every place in the US that looks like one. Type "greenhouses in Spain built since 2020" and get polygons, a count per region and a confidence, in seconds. The same thing is callable from a REST API and from an AI agent through MCP. The name says what it is: `grep`, but over the ground instead of over text.

The heavy lifting is done by Google's **AlphaEarth Foundations Satellite Embedding** dataset: for every 10 m × 10 m patch of land, for every year 2017–2025, a 64-number unit vector in which physically similar places point in nearly the same direction. We do not train a foundation model. We build the instrument on top of it:

- **Ingest:** read the public COGs once, write pooled 300 m and 100 m layers for the contiguous US (Europe later), versioned with DVC.
- **Labels:** OpenStreetMap tags (solar farms, greenhouses, quarries, ports, airfields, …) and EIA generator records, spatially joined to our grid.
- **Concepts:** tiny logistic-regression "probes" on the 64 numbers, trained from OSM positives, versioned with their evaluation and threshold.
- **Objects:** connected components of high-scoring cells → polygons with area, centroid and confidence.
- **Change:** "high concept score in 2025, low in 2019", validated against EIA commissioning dates.
- **Language:** an LLM planner maps text to tags + region + seeds; a vision-model verifier checks Sentinel-2 chips of the top hits. LLMs never touch the vector layers.
- **Serving:** FastAPI, MapLibre frontend, MCP server, Docker, GitHub Actions CI, Cloud Run, one index VM, GKE for the final deployment.

The trained model is small and the system around it is large, by design. There is no GPU in the serving path.

Longer descriptions live in [`docs/project-description.md`](docs/project-description.md) (narrative) and [`docs/CONTEXT.md`](docs/CONTEXT.md) (the shared context for teammates and their coding agents: data specs, architecture, conventions, evaluation, open decisions). [`docs/ideas-shortlist.md`](docs/ideas-shortlist.md) is the shortlist we picked from.

## Team

| Name | GitHub |
|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) |
| Luca Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) |
| Anthony Sciola | [@asciola](https://github.com/asciola) |
| _teammates: add yourselves_ | |

## Resources

### Data (all public)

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

### Compute and infrastructure (planned)

- **Laptops + Docker** for development against `data/sample/` (course requires `docker compose up` on sample data).
- **GCS bucket** as the shared data store and DVC remote (~300–500 GB for two years at 100 m).
- **One shared VM** (medium CPU, 32 GB RAM, 0.5–1 TB disk) for pooling jobs and the in-RAM 300 m index; switched off when idle.
- **Cloud Run** for API, planner, verifier, frontend; **Vertex AI** for the probe-training pipeline and Gemini; **GKE** for the final deployment.
- **GitHub Actions** for CI/CD, **Weights & Biases** for experiment tracking.
- Estimated semester cost: $300–700 on GCP, within course credits. Which GCP project/account we use is still open.

### Tooling

Python 3.14 (experiments: 3.12), [uv](https://docs.astral.sh/uv/), rasterio/GDAL, numpy/scipy, geopandas, DuckDB, FastAPI, MapLibre GL, DVC, Docker.

### Prior work we build on (and must beat)

- Google Earth Engine tutorials and the BigQuery vector-search tutorial for this dataset.
- [`yagays/alphaearth-embeddings`](https://github.com/yagays/alphaearth-embeddings): FAISS similarity search with a web UI over one region. Click-to-find-similar is table stakes, not our contribution.
- Full reference list in [`docs/CONTEXT.md`](docs/CONTEXT.md#15-references).

## Milestones

| Milestone | Due (21:00 ET) | Branch |
|---|---|---|
| MS1 Project proposal | 29 Sep 2026 | — (PDF on Canvas) |
| MS2 MLOps infrastructure | 20 Oct 2026 | `milestone2` |
| MS3 Integration & deployment | 12 Nov 2026 | `milestone3` |
| MS4 Design & development | 1 Dec 2026 | `milestone4` |
| MS5 Deployment & final delivery | 11 Dec 2026 | `main` |

## Repository layout

```
pyproject.toml, uv.lock   uv workspace root: one lock file, shared ruff/pytest config
Makefile                  make sync | lint | fmt | test | up | down | build
docker-compose.yml        local stack on data/sample: map :3000, API :9000
.env.example              EARTHGREP_* settings (copy to .env, never commit values)
src/
  common/                 `earthgrep` library: AEF access, levels, cell ids, objects, run logging, config, schemas
  ingest/       MS2       COG overviews -> per-level layers (l320, l80/l40, l20)
  labels/       MS2       OSM seeds (Geofabrik + osmium) and registry truth tables
  index/        MS2/MS3   ANN index build + kNN service (brute force first)
  search/       MS2       search phases: coarse -> ANN -> fine -> objects
  api/          MS2/MS3   public FastAPI (the only thing frontend and MCP talk to)
  frontend/     MS2       static MapLibre page behind nginx
  agents/       MS3       LLM planner, seed check, verifier
  mcp/          MS3       MCP server over the API
  probes/       MS3       concept probes (W&B, Vertex AI)
  eval/         MS3       precision/recall vs registries, ANN recall, LLM ablations
data/                     git-ignored local data (layout in data/README.md); data/sample/ via DVC
infra/                    GCP scripts and manifests (from MS2 on)
docs/                     CONTEXT.md (shared spec), decisions.md, experiments.md, feasibility.md, speed-plan.md, reports/, meetings/
experiments/              feasibility tests 1–6 and Experiments 1–5 (separate uv projects)
MS1/                      proposal source, built PDF, submitted PDF, change notes
```

Each `src/<component>/` has `pyproject.toml`, `Dockerfile`, `README.md`, `earthgrep_<component>/` and `tests/`. Why it looks like this: [`docs/decisions.md`](docs/decisions.md) D1–D8.

### Getting started

Needs uv ≥ 0.12 and Docker.

```bash
make sync      # uv sync --all-packages (Python 3.14 workspace)
make hooks     # once per clone: pre-commit hooks (ruff, ty, lock check, large files, private keys)
make check     # lint + types + lock, as in CI
make test      # unit tests with coverage floor; `make test-network` for tests that read real data
make up        # docker compose up --build, then open http://localhost:3000
make smoke     # compose up, check health end to end, compose down (as in CI)
```

## How we work

- `main` is protected; work on feature branches and open PRs. `milestoneN` branches are tagged at each submission.
- Every component ships with a Dockerfile, `pyproject.toml`, README and tests, and runs offline on `data/sample/`.
- Decisions go in `docs/CONTEXT.md` (bump the status line) and `docs/decisions.md`; feasibility results go in `docs/feasibility.md`.
- Secrets never enter the repo.
