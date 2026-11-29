# Decisions

One entry per decision or explicitly open question, newest last. Legend as in `docs/CONTEXT.md`: **[fact] / [calc] / [decision] / [open] / [verify]**. When an entry changes something in CONTEXT.md, update CONTEXT.md too and bump its status line.

> **MS2 as built (20 Oct 2026):** the serving design that was actually built (40 m instead of the D12 proposal of 20 m;
> one global k-means with k = 65,536; state-sharded files; a live agent instead of probes) is recorded with reasons in
> [`ms2/ground-truth.md`](ms2/ground-truth.md) section 15. It will be added here as D19 after MS2 (D16–D18 are
> the probe decisions from PR #9).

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

## D3. Multi-tier search with an ANN tier [decision on the shape 9 Oct 2026; ANN tier and index 11 Oct 2026]

Search runs coarse to fine:

1. **Coarse (optional):** exact brute force over a small layer in RAM, used to pick candidate regions.
2. **ANN:** approximate kNN over a mid-resolution layer, restricted to the phase-1 regions if there are any.
3. **Fine:** re-score the children of the ANN candidates at high resolution, then grow objects.

Levels are config (`EARTHGREP_COARSE_M`, `EARTHGREP_ANN_M`, `EARTHGREP_FINE_M`; `earthgrep.levels.SearchTiers`), never hard-coded. Provisional defaults: 320 / 80 / 20.

**[decision, 11 Oct 2026, from feasibility test 7]**
- **ANN tier is l80.** One FAISS index per UTM zone: `IVF16384_HNSW32,PQ32`, inner product, 10× exact re-rank from the int8 layer, nprobe 128, HNSW `efSearch` = max(128, nprobe), memory-mapped, zones searched in parallel. These are the defaults in `earthgrep.config.Settings`.
- **Measured over CONUS 2024** (1.63 B cells):
  - index 60.9 GB, built in 2.55 h on a laptop;
  - recall@100 0.989 for seed prototypes, 0.998 for seed cells, 0.993 for random cells (re-measured 13 Oct after the orientation fix);
  - 26 ms p50 with a warm page cache, against 85 s for exact search.
- **Exact search remains the reference.** Use it for small regions (2.3 s for 123 M cells in RAM) and for full-scan scoring such as probes and counts, where top-k is not the question.
- **Which queries use the ANN** (tests 12–13, 14–15 Oct; proposed, team to confirm; written in parallel with the D12 proposal, before MS2 built the 40 m k-means index of `ms2/ground-truth.md` §15):
  - **concept in a region:** scan the region exactly or read the concept's score layer. An exact scan of a state takes 1–2 s, while a region-filtered ANN search needs nprobe 2048 for full recall and takes 1.4–7.7 s;
  - **national, small K** ("more like this", the top 1,000): the ANN;
  - **national, whole category:** a precomputed score layer per concept, because a national top K is barely faster than a scan and leaves out states that score low nationally.
  `FaissIndex.search(q, k, tile_nos)` supports region filters (an ID selector over the tiles' id ranges) for cases that need them.
- **A coarse l320 pass is not needed for kNN.** It may still serve regional statistics and the low-zoom map.
- **Still [open]:**
  - the fine tier (l20 stored, about 1.4 TB/yr, or l10 read on demand);
  - l40 as the ANN tier: not measured, about 245 GB of PQ32 and about 10 h to build on the laptop [calc];
  - query-time bbox filtering in the index.
- **Serving needs one server** with ≥ 96 GB of RAM to keep the 61 GB index resident, plus about 120 GB of SSD for the l80 layer used in re-ranking.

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

## D4. Layer storage format [decision, provisional, 10 Oct 2026]

- One int8 `.npy` per AEF tile and level, shape (H, W, 64) channel-last, plus a JSON sidecar (`earthgrep.layers.TileMeta`: tile id, EPSG, zone, the stored array's affine transform, size, valid cells, source URL): `layers/{year}/l{level}/{zone}/{tile_id}.{npy,json}`.
- Rows are kept in the source order. **AEF tiles are stored south-up** (positive y pixel size; row 0 is the southern edge; measured on all 1,924 CONUS tiles, 12 Oct 2026), so no code may assume an orientation: everything goes through the stored transform.
- Why: a tile memory-maps straight to an (H·W, 64) matrix for brute-force scans and FAISS builds, with no format library; tiles are the unit ingest downloads, resumes and retries; the JSON is written last, so its presence marks a complete tile.
- Values are the source quantisation, unchanged; masked cells stay as −128.
- Provisional: revisit (Zarr, or Parquet keyed by cell id) if the bucket/DVC workflow or partial reads need it. Other candidates were per-zone Zarr and Parquet keyed by cell id (CONTEXT §5.13 v1).

## D5. Levels are 10 m times a power of two, named `l{metres}` [decision, 9 Oct 2026]

- Allowed levels: l10, l20, l40, l80, l160, l320 (and coarser). The dataset README says the COG overviews are re-normalised means of the child vectors, so every level is read from an overview with no pooling code of ours **[fact, README]**.
- This supersedes the l300 / l100 levels (pooling factors 30 and 10) in CONTEXT §5.2, §5.3 and §5.13 v1, and matches the submitted proposal (320 m and 80 m).

## D6. Cell id packing [decision, 10 Oct 2026; [verify] outside CONUS]

- Zone-wide grid per level anchored at easting 160 m, northing 0: `col = floor((easting − 160) / level_m)`, `row = floor(northing / level_m)`. Packed as hemisphere 1 bit | zone 6 | level index 4 | row 24 | col 24 (`earthgrep.grid`).
- Measured on the AEF tile index, all 1,924 tiles touching the CONUS bounding box, every year 2017–2025 **[fact, measured 10 Oct 2026]**:
  - tile origins satisfy `(west − 160) % 640 == 0` and `north % 640 == 0` (the stored COG origin is the south-west corner, and `south % 640 == 0` too);
  - tiles are 81,920 m squares on an 81,920 m step; the grid is the same in every year;
  - no tile reaches outside its zone's 6° band.

  So with the 160 m anchor, every level from l10 to l640 aligns exactly with the tiles. No cell is in two tiles or two zones, so no overlap rule is needed (this closes the CONTEXT §5.2 [verify]).
- **Data check:** on real tiles, each l80 cell matches the normalised mean of its four l40 children under `Cell.children()` (cosine similarity median 0.99992, minimum 0.995, 1,998 cells). This confirms both the nesting and the README's statement that overviews are means.
- **Not yet checked:** tiles outside CONUS, before we ingest other regions.

## D7. MS2 frontend is a static MapLibre page [decision, 9 Oct 2026]

Plain HTML + JS with MapLibre GL from a CDN, served by nginx. nginx passes `/api/` through to the API, so the browser needs no CORS. No build step. Framework choice (if any) is revisited at MS4.

## D8. The submitted MS1 PDF is the scope reference [decision, 9 Oct 2026]

`docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf` differs from `docs/milestones/ms1/proposal.html` (v2) and from `docs/milestones/ms1/change-notes.md`. Where they disagree, the submitted PDF wins:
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

## D11. Solar evaluation protocol against USPVDB [decision, 12 Oct 2026]

- **Truth:** USPVDB v4.0 (USGS/LBNL, 14 Apr 2026). 6,611 facilities of ≥ 1 MW with array footprints digitised from imagery and their initial year of operation. Public domain; acknowledge USGS/LBNL. Written by `python -m earthgrep_labels registry --name uspvdb` to `data/labels/uspvdb/`.
- **Unit:** objects grown from the score grid (`earthgrep.objects`, rules of tests 5–6), ranked by peak score. An object is correct if any of its cells falls within a true footprint buffered by one cell.
- **What counts:**
  - True: facilities operating before the layer year.
  - Don't-care: facilities from the layer year on (possibly half-built in that year's image), and the seed facilities.
  - An object touching only don't-care footprints is dropped from the ranking, not counted as wrong.
- **Metrics, per state** (MS1 success criteria):
  - precision@k with k = min(100, true sites), plus P@10, P@30, P@100;
  - recall of facilities at K = n and 3n, broken down by site size, plus capacity-weighted;
  - object counts above score thresholds, against the registry count.
- **Held out:** seeds or training sites come from other states than the ones scored. The test-4 seeds are in CA, NV and AZ, so TX, NC and CO are held-out states; CA is reported as a non-held-out reference.
- **Registry gaps:** USPVDB misses sites under 1 MW and rooftop arrays, so some false positives are real panels. Reports list the first false positives with chips and map links, and the registry miss rate is estimated from a hand-checked sample.
- **Known limitation:** an object cut by a tile edge counts as two objects.
- **Truth options, added 13 Oct 2026** (`--truth`):
  - **`uspvdb`** (default): the registry.
  - **`osm`:** OpenStreetMap ground-mounted solar sites (`labels osm`). A site without a `start_date` takes the year of the registry site it overlaps, so newly registered sites stay don't-care; otherwise an unknown year counts as true.
  - **`union`:** all registry sites, plus the OSM sites that touch no registry footprint. Comparing `union` with `uspvdb` measures how much of a search's apparent error is registry gaps.

## D12. Serve one 20 m int8 cluster index for all queries [PROPOSED, 19 Oct 2026; needs team agreement]

**Status: proposed, not decided.** It conflicts with D3, which makes l80 (FAISS IVF-HNSW-PQ32) the ANN tier. If it is accepted, D3's tiers are replaced, not extended.

- **Proposal:** one int8 cluster index at l20 (k-means, about 65,536 clusters, scanning 0.1–0.4 % of cells per query), used for every query. There is no separate coarse, ANN or fine tier.
- **Evidence** (concept atlas, Experiment 5, 370 concepts, `experiments/cluster10m/atlas/ATLAS_REPORT.md`):
  - Mean precision@50 of the best probe is 0.171 at 10 m, 0.167 at 20 m and 0.163 at 40 m. 80 m and 160 m are clearly worse.
  - 20 m is 4× smaller than 10 m: about 1.4 TB int8 for CONUS against 5.5 TB (D3 size table).
- **Supporting results** (`docs/experiments.md`):
  - The cluster index costs almost nothing against exact search: recall@50 0.996 at 0.1 % scanned at 10 m (Experiment 3), and −0.002 to −0.004 precision@50 at 0.4 % (Experiment 5).
  - Query construction matters more than resolution: a probe beats a single seed by about 1.7× (Experiments 4–5).
- **Query pipeline:** seeds → probe → index search → spatial filters → image check → feedback.
  - Seeds come from a concept list, from maps or registries as outlines, or from a user click.
  - The probe is a logistic regression trained in seconds; its 64 weights are the query vector.
  - The image check (a vision model on aerial chips) is not tested yet.
  - Feedback is right/wrong marks that retrain the probe.
- **Open:**
  - the l20 CONUS build (not run yet; about $20–40);
  - whether 40 m is enough for a first release;
  - what happens to the l80 FAISS work in `src/index` (keep it as a fallback, or retire it).

## D13. Benchmark layers l40 + l320 on local SSD, ingested from Google's bucket [decision, 14 Oct 2026]

- For the vector-search benchmark (`experiments/bench-40m`, PLAN.md) the 1,532 tiles touching US land in the CONUS box (`earthgrep.regions.conus_land`, the selection of test 6 and `pca_spectrum.py`) are ingested at l40 and l320 in the D4 format to the bench VM's local NVMe RAID0, with `gs://earthgrep-dev-layers/layers/2024/l{40,320}` as the backup.
- Source: Google's `alphaearth_foundations` bucket over anonymous HTTPS (`--source gcs`). Its README says requester-pays, but anonymous reads work and are the fast path from us-central1 **[fact, measured]**. Source Cooperative stays the default everywhere else.
- Executor: the ingest job's existing threads with 48 workers; no process pool. Threads reached 112.7 tiles/min at 24 workers and 127.0 at 48, with a CPU load of 2.7 of 12 at 24 workers, against 81 tiles/min for `pca_spectrum.py`'s processes (`experiments/bench-40m/results/phaseB-executor.json`).
- **Measured:**
  - whole layer: 3 runs, 636 s wall, 0 failures; the main run (1,436 tiles) logged 0 retries (`results/phaseB-ingest-20261014T195912Z-9a4ae759.json`);
  - on disk: l40 411 GB, l320 6.4 GB;
  - totals equal the PCA run: 5,373,953,730 valid and 1,051,719,998 masked l40 cells;
  - 20 random cells per level are byte-identical to the COG overviews (`results/phaseB-verify-*.json`).

## D14. UTM zones overlap by about 100 m: tile rasters reach past their zone band [fact, measured 14 Oct 2026]

- **Measurement** (`experiments/bench-40m/results/phaseB-verify-l40-20261014T202456Z-9266e8b7.json`): 1,946,447 valid l40 cells (0.036 % of 5.37 B) have their centre outside their zone's 6° band.
  - They sit in all 414 tiles that cross a band edge, up to 107.8 m beyond it (median 48 m).
  - 1,986 of 2,000 sampled are duplicated: the tile of the zone that contains the point also has a valid cell there (cosine median 0.995). The other 14 have no such tile in the selection.
- D6's alignment results stand. Its "no tile reaches outside its band" holds for the tile index footprints only. The tile rasters themselves reach past the band: 414 tiles have corners outside it, measured from each tile's own transform, and all 414 hold valid cells there. So "no overlap rule is needed" is wrong. Out-of-band cell centres reach 108 m (l40) and 247 m (l320) past the edge.
- **Rule** (CONTEXT §5.2, re-instated): a cell belongs to the zone whose band contains its centre, and the other copy is dropped.
  - `LayerView.locate` already applies this to point lookups.
  - Search results and counts should drop out-of-band cells. That is cheap at result time (K cells), or done once by marking them masked at index build. **[open]** which one; owner of `src/index`.
- The benchmark keeps both copies. The exact reference and every compressed variant see the same cells, so recall is unaffected. How often a duplicate lands in a top-K list is reported with the exact pass (Phase C).

## D15. CONUS tile counts: 1,924 (bounding box) vs 1,532 (US land) [fact, measured 19 Oct 2026]

- Both numbers select AEF tiles whose index footprint intersects a shape. They differ only in the shape, not in years, footprint test or zone overlap. Both counts are the same for 2017, 2024 and 2025.
  - **1,924:** tiles touching the CONUS bounding box `REGIONS["conus"]` = (−125.0, 24.4, −66.9, 49.4). These are used by test 7, the l80 ANN index, D3's size table, D6's grid check and `ingest --region conus` (the default).
  - **1,532:** tiles touching US land (Natural Earth 1:110m) inside that box, `earthgrep.regions.conus_land`. These are used by test 6, `pca_spectrum.py`, `bench-40m`, `cluster10m` and `ingest --region conus-land`.
  - **1,937:** all US land, including Alaska and Hawaii.
- The 392 extra bounding-box tiles: 251 have their centre south of 32.5° N (Mexico, Gulf of Mexico), 66 north of 47° N (Canada), and 75 are coastal or lake tiles that touch no US land at 1:110m.
- **Rule:** when quoting a CONUS number, name the selection (bbox or land). For US-only search and evaluation, use `conus-land`.

## D16. Probe training protocol [decision, 13 Oct 2026]

- **Model:** logistic regression on de-quantised 64-d vectors, `class_weight="balanced"`, stored as JSON: 64 weights, bias and threshold, plus manifest and metrics (`earthgrep.concepts.Probe`). The version is a hash of the weights and manifest.
- **States are split three ways, and never overlap:**
  - **test:** the held-out states of the evaluation (default TX, NC, CO);
  - **validation:** used only to choose the threshold (default GA, NM: one humid, one arid);
  - **training:** every other CONUS state.
- **Positives:** registry footprints of sites operating before the layer year, eroded by half a cell, at most 50 cells per site.
- **Negatives:**
  - random valid cells at least 500 m from any registry footprint;
  - plus one round of hard negatives: the first model's top cells outside that zone, at most 100 per tile.
- **C:** chosen by state-grouped cross-validation on average precision.
- **Threshold:** the lowest object peak probability with object precision ≥ 0.8 on the validation states, using the D11 protocol. If precision never reaches 0.8, the most precise prefix of at least 10 objects is used.
- **Why registry positives, not OSM:** the full OSM extract (~10 GB) did not fit on the development machine. Registry positives are valid as long as the evaluation states are disjoint from the training states. OSM positives are the path for concepts without a registry.
- **Known noise:** unregistered real panels can be drawn as negatives.

## D17. Multi-scale features and non-linear probes [decision on the mechanism, 13 Oct 2026; results in feasibility test 11: an MLP on `l80` is best; `l320`, `n3` and `l40sd` did not help measurably over three seeds]

- **Why:** test 9 showed a linear probe on a cell's own 64 numbers confuses solar with farmland: cross-validated average precision is 0.46 against hard negatives.
- **Feature blocks** (`earthgrep.features`), 64 numbers each:
  - `l80`: the cell itself;
  - `l320`: the coarse cell containing it, i.e. the surroundings;
  - `n3`: mean of the 3×3 neighbourhood at 80 m;
  - `l40sd`: per-dimension standard deviation of the four 40 m children, i.e. texture within the cell.
  All levels of one AEF tile share origin and orientation, so parents and children are found by exact integer factors.
- **One code path:** training (`probes`) and scoring (`eval`, later `search`) call the same `FeatureBuilder.tile`, so a probe sees identical features in both.
- **Models**, stored in `probe.json` and applied with numpy only (no pickles, no scikit-learn at inference):
  - `ensemble` (added 14 Oct): the mean of several members' logits, e.g. one configuration trained with 3 seeds; the default after test 11;
  - logistic, or a one-hidden-layer MLP (64 ReLU units, classes balanced by sample weights, early stopping);
  - both on standardised features.
  A logistic probe on `["l80"]` keeps the fast one-matrix-product scoring path. Older `probe.json` files (top-level weights/bias) still load.
- **40 m data:**
  - stored only for the validation and test states (TX, NC, CO, GA, NM: 354 tiles, about 91 GB); on 14 Oct also for the training states (1,173 more tiles, about 300 GB, test 11 phase 2);
  - for training tiles, `FeatureBuilder` takes a fetcher that streams a tile's level when it is not on disk;
  - all of CONUS at 40 m (about 480 GB) would not fit with a safe margin on the development machine.

## D18. Probe scores as logits; strict object criterion [decision, 14 Oct 2026; proposed as the primary metric, team to confirm]

- **Why** (feasibility test 11):
  - **Saturation:** in float32 a probe's probability rounds to exactly 1.0 above a logit of about 17. The MLP probes put hundreds of objects at 1.0, so their order, and every precision@k, was arbitrary.
  - **Giant objects:** objects are grown down to half the peak probability and bridged across 500 m gaps, up to the 10 km search box. A probe that lights up whole farming regions makes objects of 1,000–30,000 ha, and D11 counts an object correct if any of its cells touches a footprint. Test 9's NC P@100 of 0.76 is 0.31 when only the object's peak counts.
- **Scores:** `registry_eval.probe_scorer` returns logits. The object rule is unchanged, expressed on the logit scale (`PROBE_RULES`: cells within 0.5 probability of the peak). `Probe.threshold` stays a probability but is stored unrounded; `Probe.threshold_logit` converts it.
- **Strict criterion**, reported next to the D11 numbers (`strict` in `results.json`, a second table in each report):
  - an object is correct only if its **peak cell** lies in a true footprint (buffered by one cell);
  - it then finds only that one site;
  - an object whose peak lies in a don't-care footprint is dropped;
  - the median area of the top 100 objects is reported too.
- **Proposal:** use the strict numbers as the primary metric from test 11 on, because a user looks at the peak of a hit. The D11 numbers remain as an upper bound.
- **Still open:** a size cap or a fixed probability floor for growing objects. Peaks are what the strict metric scores, so it is not needed for the evaluation, but it is needed before objects are shown on the map.

## D21. User accounts: email + password, invite only [decision, 28 Oct 2026; D19/D20 are reserved for the AWS/Pulumi docs]

- **What:** the shared app password is replaced by accounts (`users`, `invites` in Postgres, migration `0003_users.sql`; code `src/api/earthgrep_api/accounts.py`). Sign-in is email + password (argon2id); a password needs only 4 characters, no other rules (Linus, 28 Oct: keep it easy). There is no public sign-up and no email sending: an admin makes an invite link (or, for an existing email, a password reset link) on `/app/users` and sends it themselves; links work once for 7 days and only their sha256 is stored.
- **First admin:** while `users` is empty, `POST /session/setup` creates an admin, unlocked by the old shared password (`EARTHGREP_APP_PASSWORD_HASH`). After that the shared password does nothing.
- **Sessions:** the signed `eg_session` cookie carries the user id and the user's `session_version`; disabling a user or changing their password bumps the version, which ends their sessions on every App VM within 30 s (the per-process user cache).
- **Per-user cost (for later):** jobs carry `user_id` (Redis job hash) and `query_runs.user_id` records it, so spend can be summed per user. Jobs belong to the user, not the browser session; the per-hour job limit is per user.
- **Not now:** Google sign-in (needs an OAuth app), email delivery (SES), spend limits and billing.

## D22. Multiyear search and change queries start on New England, not Germany [decision, 27 Oct 2026 (Anthony); team to confirm. D19/D20 are reserved for the AWS/Pulumi docs]

- **What:** the first region for searching years other than the current one, and for change queries ("became X between year A and year B"), is New England (US-ME, US-NH, US-VT, US-MA, US-RI, US-CT). This replaces the idea of adding Germany for the most recent five years first. Plan, steps and evaluation: [`multiyear-new-england.md`](multiyear-new-england.md).
- **Why:**
  - **Imagery:** the agent checks every seed and result on a NAIP aerial photo, and NAIP covers only the US. NAIP campaigns 2016, 2018, 2021 and 2023 cover every New England state (Maine from 2018; none after 2023) **[fact, checked 27 Oct]**, so a change result can be shown and checked as a before/after pair. Germany has no equivalent source at this resolution.
  - **OSM:** all US OSM is already in PostGIS (MS2 decision 19); Germany would need an import and new tag checks.
  - **Dated truth:** USPVDB lists 879 New England solar facilities with polygons and operating years (2010–2025), about 520 of them from 2018–2025 **[fact]**. Change can be measured, not just shown.
  - **Scope:** change queries are core MS1 scope; Europe is stretch, "only if US is serving by early November" (CONTEXT §8).
  - **Data:** the world build (#37) already holds 40 m and 320 m layers for 2017–2025, and #44 lets a request pick the layer; New England is 107.3 M cells, 7.7 GB per year at 40 m (70 GB for nine years), and every year's build has its six shards **[fact, manifests checked 27 Oct]**, so all nine years fit on the search box.
- **Method:** concept first, then years (CONTEXT §5.7, signal 1): score every cell with the seed vector in every year, joining years by cell id (the same cells and ids in every build, checked on US-RI), and call a cell new when its year-A score falls below the seeds' own year-A scores while its year-B score is above. Developed and evaluated on Anthony's research VM (`infra/aws/research/`); the service gets the variant the evaluation picks. The generic change score of atlas P7 (0 of 733 new EIA plants) is used only as a baseline.
- **Go/no-go (3 Nov, task T2b):** change queries ship if the method at least halves the share of pre-existing sites in the top 50 compared with a plain year-B search, while keeping ≥ 70 % of the new sites that search finds. Otherwise only per-year search ships, with a before/after view.
- **Rejected:** Germany first (no image check, no OSM loaded, no dated truth at hand); all of CONUS first (each 40 m year other than the current one is ≈ 385 GB and read from S3 on demand, too slow to iterate on).
- **Germany later:** its 16 Länder are in every world build (223 M cells, 16 GB per year at 40 m) **[fact]**, so search-only queries through `/v1/search` need no new data; the agent there needs OSM and an imagery source first.

## Search agent v2 (D23–D33) [decisions, 29 Oct 2026 (Linus); D22 is reserved for the multiyear plan in PR #78]

The search agent is rebuilt as one loop over a few tools, with chats, searches and labels kept in Postgres. The full
proposal was reviewed by Linus on 29 Oct; how the agent works today, file by file, is in
[`agent/README.md`](agent/README.md), and the binding interfaces are in [`agent/CONTRACTS.md`](agent/CONTRACTS.md).
The numbers below live in `earthgrep.agent_schemas` (constants) and `AgentSettings` (flags); change them there.

## D23. One loop, seven tools; the model does language and eyes, code does numbers [decision, 29 Oct 2026]

- **What:** every agent message is one loop: `set_scope` (where, 40 m or 320 m) → `find_examples` (OSM, then
  Wikidata, then the web; Haiku checks each) → `search` (initial: mean of the accepted examples) → `check` (Haiku
  scores every result) → refine (`search` type `refine`, logistic regression) or `show` → final message. Tools:
  `set_scope`, `set_polygon`, `find_examples`, `search`, `check`, `show`, `find_feedback`, plus Anthropic's web search
  and web fetch. Every tool result ends with `status`, a one-sentence `next` hint and the remaining `budget`.
- **No forced order:** the system prompt gives the default path and the freedoms (ask the user, search the web, refine
  at any time); hard rules are gates in code (D30). Forced tool choice is not used.
- **Where it runs:** only where `AGENT_HARNESS=v2` (the dev stack first); the MS2 harness stays the default, the new
  app lives at `/app2` until a cutover PR, and search service changes are additive.
- **Why not:** the MS2 fixed pipeline reruns every step on a follow-up; a planner + executor cannot react mid-message;
  the Claude Agent SDK and Managed Agents are built for code sandboxes and our ledger must be ours; sub-agents add
  nothing because the only fan-out (image checks) is already parallel Haiku calls inside `check`.

## D24. Chats hold searches; labels belong to one search [decision, 29 Oct 2026]

- A chat holds a list of searches, one per thing the user asked for; the last one worked on is active. Each search
  owns its scope, its rounds (up to 500 results each) and its labels (Haiku's scores and the user's marks).
- **No label sharing** between searches for now: `labels.search_id NOT NULL` and the store's only label read is
  `labels_for_search(search_id)`. A test and an eval check it. Sharing and reusing seeds come later.
  *Update 4 Nov 2026 (Linus):* seeds can be reused now. `find_examples(source="results")` takes the checked yes
  results of a search in the same chat as examples and copies their labels into the target search as new rows, so
  verified places seed "now give me 500" or a related new search without being checked or paid for again. No label row
  is shared; across chats and all-time reuse is still later. The agent decides from the user's words when to use it
  (the prompt and tool doc give examples only as descriptions).
- Every user message starts a **fresh model conversation**: earlier messages as text plus one line per search
  (`s1 Golf courses in MA · round 2 · 94 shown · 40 m · 2025`). Tool history reaches the model only via
  `find_feedback`, so prompt edits during dev cannot break old chats.
- **Routing** (which search a message belongs to): no search yet → new; the user clicked a search or result → that
  one; the message clearly refers to one ("try again") → that one; reads as a new request → new; unsure → ask. A
  follow-up keeps its search's year and region unless the user says otherwise.
- The model sees handles (`s1`, `e7`, `r2.15`); the database and API use uuids.

## D25. Year 2025 only; 100 potential results, 500 at most, 250 shown [decision, 29 Oct 2026]

- Code sets `years=[2025]`; `set_scope` has no year field. A request for another year runs on 2025, shows normally,
  and the final message says "I can only search the newest year (2025) for now". Change over time is "can't answer".
- Potential results per round: 100 by default, 500 at most, and only the user's words raise it. At most 250 shown.
- `show` filters: `default` hides only "sure no"; `all`; `sure` = sure + likely yes ("only the highly correct ones"),
  keeping the unsure ones where images are too coarse for "sure", with a note. The agent leans towards showing more.
- The search is not possible (answered at once, no search spend) outside the 43 countries, below 16 cells in scope,
  for things yearly 10 m embeddings cannot see, or for change over time. A security slot exists but stays empty.

## D26. Scan depth is set by the search service, never by the user or the agent [decision, 29 Oct 2026]

- Initial search: `max(0.6 % of the scope's cells, n)`; refine: `max(base, min(4 % of the scope's cells, 200 M))` (cap 400 M until 29 Oct: E1 measured ~10 M cells/s on the search box, so 400 M took 41 s; one LR call has 40 s, `LR_DEADLINE_S`).
  `n` is what a 0.5 s query scans: 6,000,000 cells until experiment E1 measures it on the search box. Small scopes are
  scanned in full. Code: `earthgrep.search_v2.scan_cells`.
- Why: 0.6 % only beats `n` above about 1 B cells (US, Canada, Brazil, Argentina, Mexico, multi-country scopes); a
  fixed `n` keeps state-sized searches at about 0.5 s, and the cap keeps an all-countries LR scan near 20 s.

## D27. Check: five labels from −1 to +1, every result checked [decision, 29 Oct 2026]

- Labels and scores: `sure_yes` +1, `likely_yes` +0.5, `unsure` 0, `likely_no` −0.5, `sure_no` −1 (`unchecked` is
  display only). UI words live in the frontend's `lib/words.ts`, so they can be renamed without touching the enum.
- Haiku sees the concept card (the thing, its features, its look-alikes) and one image with the place outlined in
  yellow; never the name, coordinates, OSM tags or expected count. Code caps the score when the image is too coarse
  (a small thing on 10 m Sentinel-2 never reaches ±1); experiment E3 sets the caps.
- Every potential result is checked (100 by default, up to 500 in about 2–3 min); a place already checked in this
  search keeps its label; a running check always finishes, even past the per-message stop. Afterwards code compares
  found vs expected and gives a diagnosis and a suggested next step; refine is always offered. "Try again" can re-check
  with a bias (strict, lenient, excluding a look-alike).

## D28. Refine is an anchored logistic regression on the search box [decision, 29 Oct 2026]

- **Model:** `score = w·x + γ·(m·x) + b`, where `x` is a cell's 64 numbers and `m` the initial direction; only `w` is
  regularized, so with few labels LR stays close to the initial search. Fit under 1 s (numpy, scipy).
- **Training data** (the search's resolution, 2025): accepted examples (an outline gives up to 20 cells closest to its
  own average, a point the cell under it) = yes, 1 per example; checked results' best ≤ 10 cells, yes at 1 / 0.5 and no
  at 0.5 / 1 by label; unsure and unchecked left out; 20,000 background cells from the scope (the same set every round,
  none within 500 m of a yes) = weak no, together as heavy as all yes places. Each place's weight is split over its
  cells, so one big outline does not outweigh ten small places.
- **Where:** `POST /v1/lr` on the search box fits, scans (clusters best-first plus those holding the yes cells, the D26
  refine depth) and deletes the model in one call; vectors never leave the box. At most 2 LR scans at once; at most 3
  refine rounds per message. The round keeps only the 65-number direction (64 effective weights, then the bias), so
  `find_feedback` can explain it and it can be repeated.
- **Time:** about 2–3 s for one state, about 25 s worst case (all 43 countries); the target is under 45 s everywhere
  (checked before CP4). With fewer than 5 checked negatives it still runs, leaning on background cells, and warns.
- Experiment E2 (golf in MA, solar in TX, runways in CO; anchor and background on/off; 0.6 % vs 4 % recall) tests it.

## D29. Any area that is not a whole region gets a polygon mask [decision, 29 Oct 2026]

- `set_scope` takes countries, states, the other index regions and named groups ("New England") directly; anything
  else answers "needs a polygon" and `set_polygon` builds it: an OSM admin boundary, a theme recipe per country
  (national parks, protected areas, military land, forests, islands, lakes), a Wikidata cross-check, PAD-US for US
  public land, combinations (union, intersect, minus, buffer such as "within 5 km of the coast"), or a list from the web.
- The polygon is stored in the search service as a mask (`/v1/scopes`); searches scan only cells inside it, and the
  old limit of 60 regions per search goes away. An ambiguous name ("Georgia") makes the agent ask.
- In the app database outlines are GeoJSON in `jsonb` (table `scopes`), not PostGIS, so the laptop and CI Postgres
  (plain postgres:16) keep working. Behind `AGENT_POLYGONS` until the masks are live.

## D30. Gates in code, `next` hints in every result, $2 / 20 min per message [decision, 29 Oct 2026]

- Gates: G1 nothing but `set_scope` before a scope and nothing after `search_possible=false`; G2 an initial search
  needs 3 accepted examples; G3 a refine needs 3 positives; G4 no round identical to an earlier one (fingerprint over
  examples, labels, bias, scope, resolution, type); G5 a follow-up goes through `find_feedback` first; G6 a warning only
  (3 example rounds or 45 s before the first search); G7 each message wraps up at 18 min and stops at 20 min or $2.
- A refusal is the tool's normal output with `status=refused`, the gate and what to do instead; MS2 showed the model
  recovers from that. "Reply now" (no tools on the next call) is used after `search_possible=false`, for a question
  to the user and at the budget end.
- The $2 stop replaces the $1 of the earlier draft (final proposal, 29 Oct).

## D31. One metered Anthropic client and a ledger that is never deleted [decision, 29 Oct 2026]

- Every Anthropic call goes through the `Meter`: reserve an estimate on a Redis counter, call, settle the real cost,
  and write one `llm_calls` row keyed on Anthropic's message id (a retry never books twice; rows spool if Postgres is
  down). Each row carries user, chat, message, search, step and purpose, so parallel Haiku checks are never booked to
  the wrong user.
- `llm_calls` has no foreign keys and a trigger refuses DELETE. Deleting a chat hides it at once and purges content
  after 30 days; cost rows and step timings stay, so per-user totals stay exact. Each message's cost shows in the app.
- `agent_steps` records every model and tool call with input, output, duration and ids; `find_feedback` reads it.

## D32. Follow-ups: read the record, write a diagnosis, then change something real [decision, 29 Oct 2026]

- `find_feedback(search_id)` returns the search's whole record from Postgres with no model call (paged, never cut):
  scope, every round's tool calls, every result with tier, score and reason, what was shown, and an `untried` list.
- `find_feedback(search_id, diagnosis)` is the forced analysis: what the user wants, the complaint, which step caused
  it, the evidence, what to change and keep. Code refuses any change to the search until a valid diagnosis is in.
- "Try again" must change something real (G4): re-running LR on the same labels is refused; new examples, a check
  bias, a new scope or resolution are not. The final message says what changed, plus a line code builds from the
  difference between rounds. Show-only follow-ups ("show all of them") also go through `find_feedback` (Linus).

## D33. Built by 11 agents against frozen contracts, in tagged checkpoints [decision, 29 Oct 2026]

- Agent 0 wrote the contracts first (P01–P08: shared enums and records, tool schemas, migrations 0004–0007,
  `ChatStore`, API 1.3.0, frontend fixtures, search service models, agent interfaces and fakes); ten agents then build
  in parallel, each PR under 500 lines with tests and an offline path. Contracts change only through a `contract:` PR.
- Checkpoints are tags on main: `v2-cp0` contracts; `v2-cp1` pieces on fakes; `v2-cp2` one full message on a laptop
  with the scripted model (polygon scope, examples, search, check, one LR refine, show, final message in `/app2`);
  `v2-cp3` live on dev.earthgrep.com with real Sonnet and Haiku (about 10 live prompts); `v2-cp4` evals pass, LR under
  45 s everywhere, cost and time per message from the ledger. app.earthgrep.com changes only after Linus's OK.
- Experiments set numbers, they do not block code: E1 scan speed on the search box (sets `n`, the LR cap), E2 LR
  quality, E3 check calibration (sets the sureness caps).

## D34. CI on a minutes budget: one job per PR, slow suites nightly [decision, 4 Nov 2026 (Linus)]

- GitHub Free gives the private repo 2,000 Actions minutes a month, billed per job rounded up to the minute. The MS2
  CI (18 jobs, about 33 billed minutes) ran on every PR push and again on every merge to `main`; at about 10 PR runs and
  5 merges a day that is roughly 15,000 minutes a month.
- Now: `ci.yml` is one job per PR push (lint, types, lock, contract, gitleaks over the PR's commits, unit tests, about
  3 minutes); `frontend.yml` and `docs.yml` run only on their paths (about 2 and 1). PostGIS, compose e2e + smoke and
  the 10 image builds move to `full.yml`: nightly on what `main` changed that day, on PRs touching build or stack
  files, and on demand. No CI on pushes to `main`. Drafts skip tests. Expected about 1,500 minutes a month at the
  current pace (rough).
- Trade-off: a change that breaks only the compose stack or a Docker build without touching build files is caught the
  next night, not on its PR. If that bites, or the pace grows, the next step is a self-hosted runner on AWS credits.

## D35. Years in the agent: set_scope kind newest | older_year | change [decision, 5 Nov 2026 (Linus, 4 Nov)]

Amends D25 ("year 2025 only"). Built from Linus's plan in the thread "Plan multi-year search from Anthony's work"
and [`agent/multiyear.md`](agent/multiyear.md):
- `set_scope(kind=...)`: `newest` (2025, the default), `older_year` (`year` 2017-2024: that year's full layer,
  read by cluster from S3 on the search box), `change` (`year_from` -> `year`, `direction` gained or lost: the
  change store on the search box NVMe, 40 m only). Code checks the years (`year_not_served` otherwise).
- Examples describe the ground today: older-year and change rounds keep only the accepted examples whose vector in
  each searched year agrees with 2025 (cos >= 0.90, `SAME_THING_COS`), and G2 counts those.
- A change round is `search(type="initial")` on a change scope (no new search type): q = mean of the kept examples
  in the year the thing must be in, each year's line = the 10th percentile of q · v over the examples' cells then,
  `POST /v1/change`. The result score is the change. An optional second concept (`search(was="s2")`) adds the
  generic condition "was the thing of search s2 in the earlier year", from that search's own examples. Nothing is
  hardcoded: concepts come from examples only.
- Refine (LR) stays newest-year only for now.

## D36. Isolated monitoring with explicit source health [decision, 5 Nov 2026 (Nic; team access: Linus)]

- Use Grafana OSS with provisioned dashboards for operations, model/AWS costs, host health and security. It runs
  separately from API/agent requests, with bounded connections, statement timeouts and container resources.
- Support app/dev databases through restricted monitoring views; the inspected live app database has no application
  schema, so current live provisioning enables dev only. Prefer v2 messages for job state and `llm_calls`
  for v2 spending; include legacy rows only without v2 overlap. Unknown costs remain unknown. No raw prompts, user
  emails, traces or secrets are exposed. An opaque identifier permits per-user cost grouping.
- A separate collector stores cached AWS summaries in a dedicated monitoring database. Source errors/disabled
  collection/staleness are displayed explicitly. Cost Explorer is not called on dashboard refresh.
- Team access (Linus, 5 Nov 2026): **https://ops.earthgrep.com** behind Cloudflare Access with an email allowlist
  (teammates and mentor sign in with a one-time code or Google; no Cloudflare account), Grafana verifying the Access
  JWT (JWKS, issuer, AUD) and auto-creating Viewers, listed emails Admin. Grafana runs on the data box at
  10.40.1.11:3300, reached by a route on the existing earthgrep-app tunnel (App VMs' connectors, no new connector)
  and one security group rule from the App VMs, owned by the monitoring project. Rejected: admin pages in the app
  (the monitor would fail with the app; app/dev user databases differ). Steps: `infra/aws/monitoring/ops.md`.
- Fleet view (Linus, 6 Nov 2026): the home dashboard **Earthgrep / Fleet** lists every VM tagged Project=earthgrep
  (type, vCPU, RAM size and % used, CPU %, disk size and % used per drive) and every us-west-2 bucket's size, in
  Boston time. The collector's `fleet` source (every 5 min) reads EC2, CloudWatch and S3 daily storage metrics into
  `earthgrep_monitoring`; samples are kept 14 days. RAM/disk come from the CloudWatch agent, installed on every
  matching VM by one daily SSM State Manager association (`eg-cloudwatch-agent`, also catches VMs launched later),
  capped by systemd at 10 % of one CPU and 200 MB. This supersedes the "agent deferred" point below. Rough cost
  (list prices): ~5 custom metrics per VM plus API calls, ~$15-25/month for the usual fleet.
- Infrastructure uses a separate `earthgrep-monitoring/prod` Pulumi project, never imported by the main stack.
  Inventory confirmed no existing trails/detectors; authorized deployment created 38 AWS resources and changed
  no existing resources. A refreshed preview converged to zero changes. No new VM or live bootstrap change is introduced. Local fixtures run
  without production credentials. See `infra/aws/monitoring/README.md` and the component test instructions.
- Nic prioritized avoiding additional server load, so persistent CloudWatch agent and Grafana/collector host
  installation remains deferred. The local live dashboard uses SSM and restricted encrypted credential handoff;
  its collection requires the laptop to run. Memory/disk metrics and external notification delivery are not claimed.
  These are Nic-authorized implementation choices, not a merged team decision. Cloudflare analytics, Security Hub
  and automated query-risk classification remain out of this first version.

## D37. Agent result quality = precision of the shown places and recall against frozen OSM truth, tracked in W&B [decision, 8 Nov 2026 (Luca)]

- The v2 agent had no end-to-end quality number: `scripts/bench.py` judged spec rules only, and the live set went
  4/10 then 9/10 on the same build (`Agents_Docs/agent-overview.html` §5). Seed and prompt work needs a metric first.
- Metric per query (one new search, one message): **precision** = shown places (the last `show`, minus the examples
  the show adds) whose centre lies in or within 150 m (300 m for small things) of any OSM object of the concept;
  **recall** = distinct held-out OSM objects hit / held-out objects, where held-out = the truth minus the agent's own
  examples (by OSM id, and anything within 200 m of an example centre for Wikidata and web examples) minus objects
  under the concept's `min_area_m2` (they still count for precision). Also `precision_yes` over the places Haiku
  labelled sure_yes / likely_yes. Code: `earthgrep_agents.v2.evals.quality`.
- Truth is frozen in git: `scripts/truth/<query>.geojson.gz` (every matching object from the team's PostGIS, outlines
  simplified to 50 vertices) plus `manifest.json` (counts, sha256, OSM import date); the manifest's sha is the truth
  version in every run. A bucket path is not a version (course L13). Rebuilt only on purpose, with a new version.
- Query set: `scripts/bench_queries.py`, 20 new searches in the US and the EU (golf, solar incl. Texas, airports,
  campgrounds, quarries, nuclear plants in France, military, cemeteries, landfills, marinas, prisons, wastewater,
  data centres); a CORE of 8 for iteration (2 repeats ≈ $2.5), the full set with 3 repeats (≈ $10–12) for baseline and
  final runs. Luca's budget for the whole effort is about $75 on his own key (`bench.py spend`).
- Tracking: Weights & Biases (the course's tool), opt-in (`--wandb`, `scripts/bench_wandb.py`): one W&B run per bench
  run with build sha, prompt hash, truth version and flags as config, macro metrics as the summary, a per-query table
  and the run files as an artifact. Vertex AI was not chosen: GCP is retired and the lab runs on AWS.
- Known limits: OSM under-tags new solar farms and many quarries, so precision is a floor (unmatched shown places are
  kept per row for spot checks); the agent is not deterministic, so `compare` marks changes within the repeats'
  spread with `~`; PostGIS and the search box are reachable only from the lab VM, so truth is built there.

## D38. Seed finding: censored imagery is evidence, chips up to 4 km; picking OSM candidates by size rejected [decision, 10 Nov 2026 (Luca)]

- The baseline (D37, `docs/agent/experiment-log.md`) showed the seed problem upstream of the search: on the hard
  concepts Haiku accepted few examples (military NV 7 of 152, military FR 4 of 120, nuclear FR 11 of 45, prisons TX
  15 of 59) for three reasons seen in the events: French IGN pixelates sensitive sites and Haiku read the mosaic as
  rubble or housing; OSM candidates were a random sample (motor pools, range parcels, grass strips); chips were at
  most 2 km wide, so a 7.6 km airport outline showed farmland at its centre.
- Censored imagery (E1): the checker's system prompt says what censoring looks like and that at a sensitive kind of
  thing (nuclear plant, military site, prison, some airports) a censored patch with fitting surroundings is
  `likely_yes`, seen `limited`, reason "censored: ..."; without such surroundings `unsure`, never `sure_no`; at a
  non-sensitive thing `likely_no`. When Haiku is still unsure on a censored chip, code looks once more at twice the
  width (`AGENT_CHECK_CENSORED_RETRY`, on by default; the blurry case may take longer, Luca 10 Nov), and an
  unsure trusted-source example on censored imagery is accepted like one on coarse imagery (`checking.lenient`).
  Offline (R0, 19 nuclear and 16 military OSM polygons as polygons and as points): real sites labelled yes
  7/3/3/1 -> 12/7/5/5, look-alikes yes 0 of 44 both times.
- OSM candidates (E2), **rejected**: `find_examples` asked the source for three times the candidates and kept the
  ones whose outline is nearest the concept card's `typical_size_m` (log scale; points after polygons). The final
  run lost precision beyond the spread on datacenter_va (0.49 -> 0.27) and solar_ma (0.78 -> 0.71), and a bisect
  with it off brought both and quarry_vt back to the baseline. Picking by size makes the examples deterministic and
  all of one size; the random sample's spread of sizes was a feature. It ran behind `AGENT_EXAMPLES_SIZED` (off)
  until 11 Nov and was then removed before the merge to `main`; the code is in commit e89d8cb.
- Chips (E3): `CHIP_MAX_M` and the imagery tool's `MAX_SIZE_M` 2,000 -> 4,000 m (1,024 px, 3.9 m per pixel; the
  coarse-image cap still applies).
- Measured on the SEED set (8 queries x 2, $4.78): example acceptance doubled on every hard concept (nuclear FR 24 %
  -> 37 %, military FR 3 % -> 24 %, military NV 5 % -> 15 %, prisons 25 % -> 52 %, airports CO 33 % -> 47 %); shown
  precision moved within each query's spread; 2.8 -> 3.4 min per prompt, cost unchanged. Final 23 x 3 run and the
  E2 bisect: E1 and E3 kept, E2 off (above); numbers in `docs/agent/experiment-log.md`.
- Not fixed, seen: with good examples the 40 m search still returns industrial estates for French nuclear plants and
  schools for prisons (the embedding, not the seeds); the agent's last auto-show can be a refine round Haiku fully
  rejected, so nothing is shown although an earlier round was good (loop policy, next). 11 Nov: the cause was code, not
  loop policy: `finalize()` showed the latest round on top of the round the agent chose; fixed (experiment log,
  "Loop collapse"). k (potential results) stays
  as it is (Luca): the recall ceiling column (E4, `recall_ceiling = shown / held-out`) makes that limit visible.
- Recall queries (Luca, 10 Nov): three `all_*` queries ("All golf courses in Massachusetts", "All solar farms in
  Extremadura, Spain", "All cemeteries in Rhode Island") ask the agent for every match, so it raises
  `potential_results` to its maximum of 500 (a test showed the agent kept 100 and offered to raise it, so the
  set_scope doc now says "all", "every" or a number in the request sets it); they share the truth of their base query (manifest `same_as`), on
  concepts whose search works (baseline precision >= 0.74) and whose non-small truth (340, 249, 149) fits in 500
  results. They measure recall at the agent's reach; the base queries measure it at the default 100. The truth
  version moves from `89ed6b275b` to `857983a39e` (new manifest entries; every existing file is unchanged).

## D39. MS3 training and workflow: a SageMaker Pipeline that retrains k-means on the newest year, at toy scale [decision, 10 Nov 2026 (Linus)]

- The rubric asks for serverless training on Vertex AI (or a documented equivalent) and one automated ML workflow.
  GCP is retired (`infra/aws/README.md`), so the equivalent is SageMaker: Processing and Training Jobs in a SageMaker Pipeline.
- What is trained is the model the product already has: spherical k-means over AEF cells (`docs/ms2/model.md`). A new
  AEF year means the same steps every year (pull, check, retrain, evaluate, publish), so the pipeline is that
  workflow. Toy scale on purpose (Linus): the Netherlands at 40 m, k = 4,096, about 23 M cells, instead of the world
  at k = 65,536. Rejected: a probe or LR model (the agent already fits LR per query), fine-tuning a vision LLM.
- Evaluation is the simplest number that says the model fits: mean cosine of held-out cells to their nearest
  centroid, gate >= 0.9 (measured 0.9815). Not the agent benchmark (D37): no searches or agent code in the pipeline.
- "Publish" registers an Approved model version (SageMaker Model Registry, artifact in S3). No SageMaker endpoint;
  only the toy Lambda of D40 loads it, so the live search box never changes (Linus: say plainly that it is a toy).
- Code and runbook: `infra/aws/pipeline/` (steps, `pipeline.py`, own Pulumi project `earthgrep-pipeline/prod`).
  Tracking: W&B project `earthgrep-kmeans` (org of the stored key), one run per training job.

## D40. MS3 serverless deployment: a Lambda Function URL that serves the pipeline's approved k-means model [decision, 12 Nov 2026 (Linus)]

- The rubric asks for the model or API on Cloud Functions / Cloud Run (or an equivalent). The product runs on EC2
  (search box with the index on local NVMe, app VMs with Redis/Postgres), which does not fit a serverless runtime
  without a redesign. So the serverless part serves the D39 model, not the product: AWS Lambda (= Cloud Functions)
  with a public Function URL, `eg-kmeans-serve`.
- It loads the newest Approved version of `earthgrep-kmeans-nl-40m` on a cold start and answers the nearest clusters
  of an AEF vector. That closes the D39 loop (train -> gate -> register -> serve) without touching the product.
- Pure Python + boto3, no numpy layer: 4,096 x 64 is about 1 MB, about 10-40 ms per vector. Public (`AuthType NONE`) so
  staff can call it; no reserved concurrency (a new account's concurrency floor can reject it), cost is $0 at our
  traffic (rough).
- Rejected: App Runner / ECS Fargate for the API (needs VPC access to Redis and Postgres, costs per hour, changes
  the product on the deadline day); a SageMaker real-time endpoint (an instance per hour).
- Code: `infra/aws/pipeline/serve/handler.py`, tests `infra/aws/pipeline/test_serve.py`, resources in the
  `earthgrep-pipeline` Pulumi project; docs `docs/ms3/README.md` §2.

## D41. Change searches: the agent picks the way to ask (method, rank, was) [decision, 18 Nov 2026 (Linus)]

Amends D35. A change round set the earlier-year line only from examples that were the thing in both years, so a
thing that hardly existed in the earlier year ("lakes that got solar farms built on them", 2017 -> 2025) was
refused and the agent answered with a 2025 search. Linus: the agent must choose how to search a change question on
the fly, with nothing hardcoded per kind of thing.
- `search(method=...)` on a change scope says how "was not the thing in the other year" is tested
  (`agent_schemas.ChangeMethod`). `same_thing`: the examples of both years, each year's own line (D35, unchanged).
  `new_thing`: every example that was the thing in the year it must be in, and that year's line in both years.
  `a_then_b`: the thing is tested only in its own year (the other line is `NO_LINE` = 1.0, which no cosine reaches);
  `was` is required and alone describes the other year. No change to `POST /v1/change`.
- `auto` (the default) keeps `same_thing` whenever 3 examples stood in both years, so rounds that ran before run
  the same; otherwise it runs `new_thing` with a warning instead of refusing (some results over none). A method the
  agent names is never swapped.
- `search(rank=...)`: `thing` or `change`, the agent's choice per round; `auto` is `AGENT_CHANGE_RANK` (E5: the two
  orders shared no place, so the other rank is a real second try).
- find_examples counts a change search's examples by the year the thing must be in (`existed`), reports those of
  both years (`existed_both`) and the count per year, so `ready` no longer needs examples from both years.
- `check(top=N)` checks only a round's first N places: two ways are compared on 20 places each before one round is
  checked in full. A round's `method`, `rank` and example counts are in `SearchOut` and `Round.change`.
- Which way fits is described in the system prompt ("Years and change") and the search tool doc ("Change searches:
  which way to ask"), with examples as descriptions only. Not built: a line for `new_thing` calibrated on the
  examples that changed between the years, and showing the union of several rounds.
- Dev test of 5 change questions (18 Nov 2026): a bare `search(type="refine")` lost `was` ("forest turned into
  housing": the refine round had no forest condition, the answer still named it). So a refine call that names no
  `was`, `was_not`, `method` or `rank` keeps those of the latest change round (`ChangeInfo.was_year`,
  `method_asked`, `rank_asked`), the same rule in gate G4, and any round that drops a `was` / `was_not` the round
  before had warns that its places were not tested for it.

## D42. Open sign-up verifies the email before the app opens [decision, 26 Nov 2026 (Linus)]

- **What:** `POST /session/signup` still signs the person in, but mails a link (SES, `noreply@earthgrep.com`, one
  "Confirm my email" button). Until it is opened, `GET /session` says `user.email_verified: false` and every other
  endpoint answers 403 `email_unverified` (`session.require_session`: the API decides, not the frontend). The
  sign-in screen shows "Check your inbox" with "Send the link again" (3 mails per account per hour) and goes on by
  itself once the link was opened, also from another device.
- **Link:** `/verify/{token}`, an itsdangerous token `{uid, e}` signed with the session secret (own salt), 7 days, no
  database row. Opening it twice does no harm; it does not log in (it can sit in a shared inbox for days).
- **Who counts as verified:** every account that existed at migration `0014_email_verified.sql` (incl. the
  `*-probe@earthgrep.local` test accounts), the first admin, invited accounts, and anyone who used a reset link
  (the link reached the inbox). Admins can mark an account by hand on `/app/users`. The laptop stack turns it off
  (`EARTHGREP_EMAIL_VERIFICATION=false`, no SES there).
- **Rejected:** blocking sign-in itself (the person could not ask for a new link), a database row per link (nothing
  to revoke: verifying is idempotent).

## D43. API keys: one per account, a hard spend limit, the agent behind a Bearer key [decision, 26 Nov 2026 (Linus)]

Linus: a public API. Each account can make one API key (regenerate replaces it). The key has a hard $2 spend cap,
the settings show what it has spent, and a call returns the agent's final text plus the results as JSON. The request
names the agent (`agent`, required; only `default` now, `massachusetts` comes from the Massachusetts thread).
- The spend stays with the account across regenerations (Linus agreed 26 Nov): a reset per key would give unlimited
  free spend by regenerating. `api_keys.limit_usd` (default `EARTHGREP_API_KEY_LIMIT_USD` = 2) can be raised per
  account in the database; no admin screen.
- The cap is hard: spend comes from the ledger (`llm_calls` of the jobs in `api_key_jobs`), each message runs with
  `budget_usd` = what is left, and the meter caps every call of that message, checks included (app messages still
  let a running check finish). One message at a time per key. Below $0.05 left: 402.
- Async with a short wait: `POST /agent/messages` waits up to `wait_s` (≤ 60 s, under Cloudflare's 100 s cut) and
  answers 202 while the agent works; `GET /agent/messages/{id}` polls.
- API messages are ordinary jobs and chats of the account (same queue, limits and chat list), so the app can open
  them (`app_url`). Details: `docs/api-keys.md`.

## D44. Agents per chat: the search agent and a Massachusetts agent; MassGIS aerials archived on S3 [decision, 26 Nov 2026 (Linus)]

Linus: a second agent that knows Massachusetts in depth, picked "like a model picker" in the composer, and all
MassGIS aerial years kept in our own S3 (never deleted there).
- **One agent per chat.** `JobCreate.agent` / `AgentMessageCreate.agent` (`default`, `massachusetts`); the first
  message fixes it (`chats.agent`, migration `0015_chat_agent.sql`), another agent in that chat is 409
  `agent_mismatch`. Clients that leave it out get the chat's agent, so old clients keep working. Reason: one history
  per agent; a switch mid-chat would mix tools and prompts.
- **Massachusetts agent v1** (`earthgrep_agents.v2.agents`): the same loop and tools plus `massgis_look` (MassGIS
  aerial photos of up to 4 points, flights 1990–2025, 15–30 cm, from MassGIS's public tile caches) and `parcel_info`
  (the tax parcel under a point; owner fields are never read). Gate G8 keeps `set_scope` and `set_polygon` inside
  Massachusetts. Prompt addendum `prompts/massachusetts.md` (DRAFT). What it does with high-res imagery beyond
  looking is open (Linus decides later).
- **MassGIS raw archive:** all 10 aerial sets (~0.96 TB JP2/SID) copied server side to
  `s3://earthgrep-data-094028239533-usw2/massgis/raw/` (STANDARD_IA, `infra/aws/massgis/`). S3 is the durable copy;
  the search box NVMe gets a copy only after the recluster frees room (`to-nvme.sh`, not started). A `massgis`
  database on the data box (parcels, assessor, building outlines) is a later step.
- **Rejected:** a per-message agent switch; copying MassGIS onto the search box now (587 GB free, live index there).
- **27 Nov (Linus):** all JP2/SID sets go onto the search box NVMe now (`to-nvme.sh`, after the recluster switch).
  The search service reads the JP2 zips in place (`POST /v1/massgis/chip`, `earthgrep_search.massgis`) and
  `massgis_look` uses them first, MassGIS's web tiles as the fallback (MrSID years, not copied yet, box down).
  Rejected for now: unzipping or converting to COG (doubles the disk use; JP2 windows read in under 1 s).

## D45. CI: no runs on draft PRs, a local mirror of CI [decision, 27 Nov 2026 (Anthony, PR #337; adapted 28 Nov: no self-hosted runner)]

Amends D34. [fact] From the Actions history: the MS2 layout used ~9,200 billed minutes from 20 Oct to 4 Nov (4,260 on
30 Oct); 1–4 Nov used 2,097 of the 2,000 free minutes, so every job from 5 Nov on was refused. The D34 layout went
live on 4 Nov and has not run a month yet; [calc] at the 5–27 Nov push pace it costs ~1,100–1,500 minutes a month.
Agent sessions push often, and every push to a PR was a run.
- **Draft PRs run no workflow** (`ci.yml`, `docs.yml`, `frontend.yml`; `full.yml` and `monitoring.yml` already
  skipped drafts). Marking a PR ready for review runs everything once; later pushes run again.
- **`make ci-local`** runs what `ci.yml` runs (lock, ruff, ty, API contract, gitleaks over the branch's commits, tests
  with the coverage floor); `make ci-frontend` what `frontend.yml` runs. Without Docker, oasdiff and gitleaks are
  skipped with a printed warning. The pre-commit ruff format hook covers Markdown too, as `docs.yml` checks it.
- **Sessions** (CLAUDE.md): open the PR as a draft, push when a piece is done, run `make ci-local` (or `make check` +
  `make test`), then mark it ready and squash-merge. That is one CI run per PR.
- **Rejected:** a self-hosted runner switch (`vars.CI_RUNS_ON`) in the workflows. Linus, 28 Nov: no self-hosted
  runner; a runner runs every PR's code and would need its own machine. The workflows stay on `ubuntu-latest`.
- Trade-off: a draft can drift red without anyone seeing it until it is marked ready.

## D46. dev follows main; admin roles get a delete guard [decision, 28 Nov 2026 (Linus)]

Linus and Nic build the Massachusetts agent together by merging to `main` (Linus: "the easiest solution just may be
actually deploying on main"). Guide: [`agent/massachusetts-dev.md`](agent/massachusetts-dev.md).
- **Auto-dev:** the ops runner (`infra/aws/ops/ops-runner.sh`) deploys the newest `main` to dev.earthgrep.com when a
  merge changes a file dev is built from (`DEV_PATHS`). Pause/resume with go-steps `auto-dev off|on`. The runner
  updates itself from `main` (only if the new file passes `bash -n`), so later runner changes need no paste.
  `deploy.sh release` still releases exactly the commit dev runs, which is now `main`.
- **Guard:** every admin in `infra/aws/team.py` (now Nic) gets `eg-admin-<name>-guard`, an explicit Deny on S3
  object and bucket deletes in `earthgrep-*`, new lifecycle expiry rules on the data, ops and Pulumi buckets,
  terminating Pulumi-managed instances, and changing the guard. Pulumi lock files stay deletable. A seat belt
  against mistakes, not a wall against an admin.
- **Rejected:** a separate lab site for Nic like Luka's (Linus wants to work on the same dev with him); merging only
  through PR branches deployed by hand (every try needs a deploy, and threads' main deploys overwrite it).
- **Not done:** search box deploys stay manual (`infra/aws/search/deploy.sh`), because that box also serves app.


## D47. Assessor mode: a cheap first look, then a close-up check [decision, 29 Nov 2026 (overnight session)]

Assessor mode on dev finds property changes between MassGIS's spring 2023 and spring 2025 photos, for Cape Cod's 15 towns.
Contract: [`assessor/CONTRACT.md`](assessor/CONTRACT.md). Numbers and limits:
[`EVALUATION.md`](../experiments/ma-assessor/EVALUATION.md). The method was set on the DEV half. The TEST half (349 properties,
all in Barnstable) was scored once, after that.
- **Method:** Claude Haiku looks at the whole property and points at possible changes. A close-up check (Claude Opus agents
  on contact sheets, 6,992 so far) decides and traces the outline. MassGIS's building outlines drawn from the 2025 photo are extra
  pointers.
- **Why this one:** "likely" findings must be right, because an assessor acts on them. On TEST they have a precision of 0.99 (0.97-1.00)
  and a recall of 0.48 (0.37-0.59). On DEV, with a precision of at least 95 %, this method finds 53 % of the changes, every
  other method at most 9 %. **It is not the best at ranking:** its TEST average precision (0.61) is not clearly
  different from one Sonnet look (0.66), a Sonnet close-up check (0.60) or the best mix of classic and trained models (0.61). The
  two Sonnet methods find 71 % of the changes, but only 49 % and 63 % of what they flag is right.
- **Say only what was checked.** "No visible change" needs a first look at every view and a close-up check of every pointer at
  50+. It was right for 90 % on TEST (86-93 %), so about 1 in 10 of those properties has a change. A property where
  only building outlines were checked is "spot checked", never "checked", and lists say how much of a town was checked.
  Possible changes rank lower and are marked, never hidden. Findings under a probability of 0.2 are not listed.
- **One offset map for the two flights** instead of an offset per property (shadows fool it). Sizes come from the traced
  outlines (TEST: median error 10 %, 78 % within 30 %).
- **Results are made in advance** and served from a read-only, versioned release (SQLite and photo packs on S3, checked by
  SHA-256). All releases share one photo folder. Nothing is overwritten. Reviews live in Postgres, so they survive a new
  release. The record comparison uses totals and the fiscal year only, and never claims that an item is or is not on
  the record.
- **dev only:** `dev.env` sets the release, and `app.env` keeps the mode off on app.earthgrep.com until Linus decides.
- **Rejected:** differencing photos (shadows); the non-LLM methods as the first look (on DEV, the best mix missed two
  thirds of the changed views when 10 % were kept; TEST gave about the same, 32 % kept); asking the parcel service per
  request (30-60 s); MassGIS's `parcel_backup/` folder (internal database backups, not a published product; never
  opened).
- **Added later the same day (release `ma-20261129g`):** where no first look ran, the model mix points at places and the same close-up
  check decides. Only spot checks: never "checked", never "No visible change". The calibration and all 700 evaluated
  properties are unchanged. This puts a trained model (ImageNet-started weights) into the pipeline as a pointer, so legal should look
  at it before a paid launch.
- **Open:** a first look for two thirds of Barnstable and the other 14 towns (the Anthropic workspace is at its usage limit until
  1 Dec); more recall; a close-up check that can be priced and run unattended; and a check by people who know the
  properties. Using the
  model mix as extra pointers where a first look did run is untested. It needs new labels, because TEST has been used.
