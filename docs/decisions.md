# Decisions

One entry per decision or explicitly open question, newest last. Legend as in `docs/CONTEXT.md`: **[fact] / [calc] / [decision] / [open] / [verify]**. When an entry changes something in CONTEXT.md, update CONTEXT.md too and bump its status line.

## D1. Monorepo as one uv workspace with a shared library [decision, 9 Oct 2026]

- `src/<component>/` each has `pyproject.toml`, `Dockerfile`, `README.md`, `earthgrep_<component>/`, `tests/` (course requirement, CONTEXT §9).
- All components are members of one uv workspace (root `pyproject.toml`, one `uv.lock`). Shared code lives in `src/common/` as the `earthgrep` package: AEF access, levels, cell ids, object growing, run logging, config, API schemas.
- Why: every component needs the same AEF/grid helpers; the experiments shared `aef.py` via `sys.path.insert`, which does not survive containers. One lock file keeps numpy/rasterio versions identical everywhere.
- Package names are prefixed (`earthgrep_api`, `earthgrep_mcp`) because `mcp` would shadow the official MCP SDK and `api` is too generic.
- Docker images build from the repo root (`docker build -f src/<c>/Dockerfile .`) and install only their own package with `uv sync --package`.
- `experiments/` stays outside the workspace, frozen as the record behind the feasibility reports. Reusable code was copied (not moved) into `earthgrep.aef`, `earthgrep.objects`, `earthgrep.links`.

## D2. Component set [decision, 9 Oct 2026; supersedes the table in CONTEXT §5.1 v1]

| Component | Kind | Milestone | Change vs CONTEXT v1 |
|---|---|---|---|
| `common` | library | MS2 | new (D1) |
| `ingest` | batch job | MS2 | writes per-level layers from COG overviews (D3, D5) |
| `labels` | batch job | MS2 | adds registries (USPVDB, EIA-860, FAA, MSHA) |
| `index` | build job + service | MS2 brute force, MS3 ANN | now explicitly an ANN index (D3) |
| `search` | service | MS2 | new: runs the search phases; object growing is a library call (`earthgrep.objects`) instead of a separate `objects` container |
| `api` | service | MS2 skeleton, MS3 | unchanged |
| `agents` | service | MS3 | merges `planner` and `verifier` and adds the seed check from the submitted proposal; they share the LLM client, chip rendering and prompts |
| `mcp` | service | MS3 | in core scope per the submitted proposal (D8) |
| `probes` | batch job | MS3 | unchanged |
| `eval` | batch job | MS3 | new: the MS1 success criteria are measured numbers, so evaluation gets its own container |
| `frontend` | static site | MS2 | D7 |
| `tiles` | | | dropped until needed (PMTiles) |

## D3. Multi-tier search with an ANN tier [decision on the shape; levels open, 9 Oct 2026]

Search runs coarse to fine:

1. **Coarse (optional):** exact brute force over a small layer in RAM, used to pick candidate regions.
2. **ANN:** approximate kNN over a mid-resolution layer, restricted to the phase-1 regions if there are any.
3. **Fine:** re-score the children of the ANN candidates at high resolution, then grow objects.

Levels are config (`EARTHGREP_COARSE_M`, `EARTHGREP_ANN_M`, `EARTHGREP_FINE_M`; `earthgrep.levels.SearchTiers`), never hard-coded. Provisional defaults: 320 / 80 / 20.

**[open]** fine tier 10 m or 20 m; ANN tier 40 m or 80 m; whether the 320 m coarse pass is needed at all. Decide from measurements: recall of ANN vs brute force at each level, query latency, and RAM/disk cost.

**[open]** ANN library and index type. Candidates: FAISS IVF-PQ or IVF-SQ8 (as in yagays/alphaearth-embeddings), or an on-disk graph index if RAM is the limit. HNSW in RAM is likely too large at billions of vectors. Whatever we pick, `eval` must report ANN recall@k against exact brute force on a sample region.

Sizes for one year, counting every cell in tiles touching CONUS (1,343,483,498 cells at 80 m from test 6, scaled by area) **[calc]**:

| level | cells | int8 vectors | PQ 16 B + 8 B id (ANN estimate) | float32 |
|---|---|---|---|---|
| l10 | 86 B | 5.5 TB | 2.1 TB | 22 TB |
| l20 | 21.5 B | 1.4 TB | 516 GB | 5.5 TB |
| l40 | 5.4 B | 344 GB | 129 GB | 1.4 TB |
| l80 | 1.34 B | 86 GB | 32 GB | 344 GB |
| l160 | 336 M | 21 GB | 8 GB | 86 GB |
| l320 | 84 M | 5.4 GB | 2 GB | 21 GB |

Implications: an ANN at l80 fits in RAM on one large VM; at l40 it needs on-disk or sharded indexes. The fine tier at l20 (1.4 TB) must live on disk or in the bucket. At l10 the fine tier is best read on demand from the source COGs. Those reads are slow per window: about 15 s for one small window over HTTPS (feasibility tests), so they only work batched per tile.

## D4. Layer storage format [open]

Candidates: per-tile int8 `.npy` plus a JSON sidecar (transform, CRS) for the simplest memory-mapping; per-zone Zarr; Parquet keyed by cell id (CONTEXT §5.13 v1). Decide in `ingest` before the first full-CONUS write. Whatever is chosen, files sit under `layers/{year}/l{level}/`.

## D5. Levels are 10 m times a power of two, named `l{metres}` [decision, 9 Oct 2026]

- Allowed levels: l10, l20, l40, l80, l160, l320 (and coarser). The dataset README says the COG overviews are re-normalised means of the child vectors, so every level is read from an overview with no pooling code of ours **[fact, README]**.
- This supersedes the l300 / l100 levels (pooling factors 30 and 10) in CONTEXT §5.2, §5.3 and §5.13 v1, and matches the submitted proposal (320 m and 80 m).

## D6. Cell id packing [open; provisional implementation in `earthgrep.grid`]

- Provisional: zone-wide grid per level from UTM coordinates (`col = floor(easting / level_m)`, `row = floor(northing / level_m)`, using the cell centre). Packed as hemisphere 1 bit | zone 6 | level index 4 | row 24 | col 24. Cells nest exactly across levels.
- **[verify]** whether AEF tile origins are multiples of the coarsest stored level. If not, overview cells straddle grid cells and ingest must assign them by centre.
- **[verify]** UTM-zone overlap rule (CONTEXT §5.2).

## D7. MS2 frontend is a static MapLibre page [decision, 9 Oct 2026]

Plain HTML + JS with MapLibre GL from a CDN, served by nginx. nginx passes `/api/` through to the API, so the browser needs no CORS. No build step. Framework choice (if any) is revisited at MS4.

## D8. The submitted MS1 PDF is the scope reference [decision, 9 Oct 2026]

`MS1/Earthgrep-MS1-Submitted.pdf` differs from `MS1/proposal.html` (v2) and from `MS1/change-notes.md`. Where they disagree, the submitted PDF wins:
- 320 m and 80 m layers;
- an LLM seed check;
- MCP in core scope;
- target precision@k ≥ 0.8 with k = min(100, true sites in the region);
- found-site count within 20 % of the registry count.

## D9. Python 3.14 for the workspace [decision, 9 Oct 2026]

- All `src/` components require Python 3.14 (`requires-python = ">=3.14,<3.15"`, root `.python-version`). Docker images use `ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim`; CI pins uv 0.12.24.
- Why: 3.12 only gets security fixes (since April 2025) and python.org no longer ships installers for it. 3.14 gets bug fixes until about October 2027. Every dependency we use or plan to use has 3.14 wheels (checked on PyPI 9 Oct 2026: numpy, scipy, rasterio, pyproj, shapely, pyarrow, pydantic-core, faiss-cpu, duckdb).
- Not 3.15: released days earlier. duckdb has no 3.15 wheels yet and faiss-cpu is untested there. Revisit after MS4 at the earliest.
- `experiments/` stays on 3.12, so the feasibility reports reproduce exactly as they ran.

## D10. Tooling: make, pydantic, ruff, ty, pre-commit, CI [decision, 9 Oct 2026]

- **make, not just:** make is preinstalled on every Mac, Linux box and CI runner and the targets are one-liners; revisit if recipes need arguments or logic.
- **pydantic** at boundaries: API models and the planner output (`earthgrep.schemas`, `QueryPlan` with `extra="forbid"`), and settings (`pydantic-settings`, `EARTHGREP_*`). Not for arrays or small internal value types (dataclasses).
- **ruff** rules `E F I B UP RUF SIM PT ANN`; `ANN` means every function in `src/` is annotated (tests exempt).
- **ty** as the type checker (Astral, same toolchain as uv/ruff). It is pre-1.0 (0.0.85); one false positive is suppressed in `earthgrep.aef.read_window`. If it becomes a burden, switch to mypy.
- **pre-commit** (`make hooks`; prek also reads the file): ruff, ty and `uv lock --check` via `uv run` (same versions as the lock), large-file guard (2 MB; data goes to DVC), merge-conflict, TOML/YAML and private-key checks. No tests in hooks.
- **gitleaks** runs in CI over the full history, not as a hook (its hook builds Go on every laptop).
- **CI** (`.github/workflows/ci.yml`): checks (lock, ruff, ty), tests with coverage floor 70 % (course target for MS5; raise, never lower), gitleaks, per-component docker builds with GitHub Actions layer cache, compose smoke test. Branch protection on `main` should require these checks (GitHub repo setting).
- **Docker**: dependencies install in their own layer from `uv.lock` only, so code changes rebuild in seconds.
- **Tests that need the internet** are marked `@pytest.mark.network` and deselected by default (`make test-network`).
