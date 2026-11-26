# EARTHGREP — shared context for the team's AI agents

> **MS3 training pipeline (10 Nov 2026, D39):** a SageMaker Pipeline retrains k-means on the newest AEF year for the
> Netherlands only (40 m, k = 4,096; toy scale), tracks it in W&B and registers the model without deploying it.
> Code and runbook: `infra/aws/pipeline/README.md`.

> **Monitoring status (5 Nov 2026, live):** Grafana monitoring (Nic, D36) runs on the data box and is open to the
> team at https://ops.earthgrep.com behind Cloudflare Access (email allowlist; Viewer by default, listed emails
> Admin). Separate Pulumi project `earthgrep-monitoring/prod` (CloudTrail, GuardDuty, alarms, read role, SG rule
> data-3300-from-app); restricted views in dev only until the app database's first release. Setup and day-to-day:
> `infra/aws/monitoring/ops.md`. Memory/disk metrics (no CloudWatch agent) and alert emails remain off.

> **Superseded for MS2 (20 Oct 2026):** this file describes the MS1-era plan (probes, multi-tier ANN, DVC, Cloud Run).
> What was actually built and why is in [`ms2/ground-truth.md`](ms2/ground-truth.md) (section 14 lists what changed).
> The status line below starts with v6 (29 Oct, search agent v2); from v5 on it is the MS1-era record: v3.1 of 14 Oct plus the probe work (tests 9–13, PR #9).

Status: v11, 26 Nov 2026. Agents per chat ([`decisions.md`](decisions.md) D44): a chat talks to the search agent or the Massachusetts agent (MassGIS aerials 1990–2025 and tax parcels, Massachusetts only), picked in the composer; MassGIS raw aerials archived on S3. v10 (18 Nov): Change searches: the agent picks the way to ask ([`decisions.md`](decisions.md) D41): `search(method=same_thing|new_thing|a_then_b, rank=...)`, `auto` falls back to `new_thing` instead of refusing when a thing hardly existed in the earlier year, `check(top=N)` compares rounds cheaply. v9 (12 Nov): MS3: SageMaker pipeline for the yearly k-means retrain at toy scale (D39) and a Lambda Function URL that serves its approved model (D40); neither touches the product. v8 (10 Nov): Seed finding (D38): the checker treats a censored patch at a sensitive site as evidence for it and chips go up to 4 km (kept); picking OSM candidates by the card's typical size cost precision and was removed; three "All x in y" recall queries (500 results) join the benchmark; every run is in [`agent/experiment-log.md`](agent/experiment-log.md). v7 (8 Nov): The v2 agent gets a result-quality benchmark ([`decisions.md`](decisions.md) D37): precision of the shown places and recall against frozen OSM truth over 20 queries, 23 with the three `all_*` recall queries of D38 (`scripts/bench_queries.py`, truth in `scripts/truth/`), run from Luca's lab VM against luka.earthgrep.com and tracked in Weights & Biases; seed and checker changes are measured against it. v6 (29 Oct): Search agent v2 is being built ([`decisions.md`](decisions.md) D23–D33, [`agent/README.md`](agent/README.md)): one loop over seven tools (set_scope, set_polygon, find_examples, search, check, show, find_feedback), chats, searches and per-search labels in Postgres, refine by anchored logistic regression on the search box, polygon scopes, year 2025 only, $2 / 20 min per message; it runs only where `AGENT_HARNESS=v2` (dev first) with the new app at `/app2`. Post-MS2 note 27 Oct 2026: multiyear search and change queries (§5.7) start on New England, not Germany (D22, `docs/multiyear-new-england.md`); the v2 agent searches 2025 only until that work is wired in (D25). v5 (15 Oct): Test 13: restricting the ANN to a region recovers starved states at nprobe 2048, but an exact scan of a state (1–2 s) is faster, so the ANN tier fits national small-K queries. Test 12: a linear probe learned from OSM sites is a usable ANN query (4–6× the mean of seeds, below registry-trained probes); for million-cell category searches the ANN is barely faster than an exact scan, and a national top K needs a region filter. Probes are scored as logits and judged by their peak cell (D18). An MLP probe on `l80` reaches strict P@100 0.89 in NC, 0.28 in TX and 0.07 in CO; context and 40 m texture features (D17) did not help measurably, and results vary by up to ±0.1 between training seeds; an ensemble of 3 seeds reaches strict P@100 NC 0.90, TX 0.36, CO 0.08 (test 11). Test 9's numbers were inflated by region-sized objects. v3.1 (14 Oct, on main in parallel): UTM zones overlap at cell level (§5.2, D14). v4 (13 Oct): Solar evaluation against USPVDB (D11, test 8) and first concept probe (D16, test 9): held-out P@100 0.17–0.76 against 0.04–0.05 for the mean-of-seeds baseline. v3 (11 Oct): ANN tier l80, FAISS IVF-HNSW-PQ32 per UTM zone with exact re-rank (D3, test 7); layer format (D4) and cell grid (D6) decided; AEF tiles are stored south-up. MS1 submitted (`MS1/Earthgrep-MS1-Submitted.pdf`, the scope reference, `docs/decisions.md` D8). Repo structure in place (`src/` uv workspace, D1); component set (§5.1, D2), multi-tier search with an ANN tier (§5.4, D3) and `l{metres}` levels (D5) decided. v1 was 22 Sep 2026.
Purpose of this file: give every teammate's coding/LLM agent (Claude Code, Cursor, ChatGPT, etc.) the same picture of what Earthgrep is, what is fixed, what is open, and how we work. Paste it into the agent's context or keep it as `docs/CONTEXT.md` in the repo.

Legend used throughout: **[fact]** verified from a primary source · **[calc]** our own arithmetic from facts · **[decision]** something the team has chosen · **[open]** not yet decided · **[verify]** believed true but must be checked before relying on it.

---

## 1. One-paragraph summary

Earthgrep is a search and query engine over the physical world, built on Google's AlphaEarth Satellite Embedding dataset. Every 10 m × 10 m patch of land, for every year 2017–2025, is described by a 64-number vector in which physically similar places have similar vectors. We pre-index those vectors for the contiguous US (Europe later), train tiny classifiers ("concept probes") from OpenStreetMap-tagged examples, and expose: click-to-find-similar, named concepts (solar farm, greenhouse, quarry, container port, ...), counts and areas per region, year-over-year change queries, a natural-language planner with a vision-model verifier, a REST API, an MCP server for agents, and a map frontend. Google produced the representation; we build the instrument on top and publish the first systematic evaluation of the representation as a retrieval substrate. There is no GPU in the serving path; the trained model is small and the system around it is large, by design.

---

## 2. Course context

- Course: Harvard AC215 / APCOMP 215, Advanced Practical Data Science (MLOps & LLMOps), Prof. Pavlos Protopapas, Fall 2026. **[fact]**
- Team name: "Works on my Machine". Members: Linus Habetha (lHabetha) plus teammates — **[verify current roster in the repo README; GitHub handles seen so far: nicbohm, alvinekelund, asciola]**.
- Milestones, all due 21:00 ET **[fact]**:
  - MS1 Project Proposal (SOW, 1–2 pages PDF on Canvas) — **29 Sep 2026** — 8 %
  - MS2 MLOps Infrastructure — **20 Oct** — 14 % — branch `milestone2`
  - MS3 Integration & Deployment — **12 Nov** — 18 % — branch `milestone3`
  - MS4 Design & Development — **1 Dec** — 18 % — branch `milestone4`
  - MS5 Deployment & Final Delivery — **11 Dec** (showcase 10 Dec) — 24 % — `main`
- MS2–MS4 are graded as a 15-minute team presentation to the project TF plus Q&A on slides **and on the repo**; any member may be asked to navigate to specific files. "I didn't do that part" is not accepted. **[fact]** ⇒ every teammate must understand every component at least at the level of this document.
- Course guideline essentials the proposal must satisfy **[fact]**: a specific user and unmet need; a substantive gap versus the closest existing solutions (a new name or UI is not enough); a named central technical or conceptual challenge and how progress is tested; the simplest appropriate design with a baseline; clear statement of what we built vs. used; evidence from actual runs; evaluation with hard cases and stated limitations; societal/ethical implications. Pitfalls to avoid: generic LLM wrappers, trivial apps, vague problems, over-scope, skipping the MLOps stack (DVC, Docker, CI/CD, cloud, Vertex/K8s).
- MS1 SOW must contain: title & authors, background & motivation (2–4 paragraphs), problem statement (1–2 sentences), data sources with description/key attributes/relevance/quality concerns, scope & objectives, learning emphasis, application mock design (wireframes), references, limitations & risks, own milestone plan. Proposals without data or scope sections are rejected. **[fact]**

---

## 3. Problem, users, gap

**Problem statement (draft):** Anyone who needs to know where a type of site exists, how much of it there is, and where it appeared since a given year, must today either buy commercial imagery analytics or write custom Earth Engine scripts per region and per question; no open tool answers such questions across a country in seconds with measured precision.

**Users:** (a) analysts in energy, infrastructure, insurance, ESG and journalism who ask "how much X is where and what changed"; (b) developers and AI agents that need a geospatial "find all X" primitive via API/MCP; (c) researchers who want to know how well planetary embeddings work for retrieval before building on them.

**Closest existing things and the gap** **[fact unless marked]**:
- Google Earth Engine tutorials for the dataset: similarity search and few-shot classification on a region you script; recomputed per query, nothing persisted, no product.
- Google's BigQuery vector-search tutorial (Mar 2026): one US state, 1 km tiles, ~130k vectors, notebook.
- `yagays/alphaearth-embeddings` (GitHub): FAISS similarity search + FastAPI + React UI, Hokkaido default, claims an IVF+SQ8 path to 200M+ vectors under 64 GB RAM. ⇒ click-to-find-similar with a map is **table stakes, not our contribution**. Clone and run it early.
- Earth Genome "Earth Index": closed, partner NGOs, own embeddings.
- Google "Custom Satellite Embeddings" (Maps Platform, Jul 2026, private preview): Google runs the model on custom time windows/regions for enterprise customers; no weights, no pricing published.
- Our gap: country-scale pre-built index at 10–300 m; a versioned, evaluated **concept library** trained from OSM; **per-region evaluation** against OSM/EIA/official statistics (not published anywhere today); **change queries** defined and validated; **language layer with auditable seeds and a verifier whose contribution is measured**; **API + MCP**; adaptive resolution.

---

## 4. Data

### 4.1 AlphaEarth Satellite Embedding V1 (the core input)

- Producer: Google / Google DeepMind. Model: AlphaEarth Foundations (AEF), paper arXiv:2507.22291 (Jul 2025). Dataset: "Satellite Embedding V1", Earth Engine ID `GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL`. **[fact]**
- Content: per 10 m pixel, per calendar year, a 64-dimensional embedding (bands A00–A63). Years 2017–2025 (2025 layer released Mar 2026). Google has committed to ongoing annual production with advance notice of changes. **[fact]**
- Vectors are unit-length; inner product = cosine similarity. **[fact]**
- Inputs the model used: Sentinel-2 optical, Sentinel-1 radar, Landsat, elevation, climate, and the full-year time series; the embedding of a pixel reflects a spatial neighbourhood and the year's dynamics, not a single image. **[fact, paper]** ⇒ a corner pixel of a container yard "knows" it is in a container yard.
- **Model weights are not released.** We cannot embed new imagery; cadence is annual by construction. **[fact]**
- License: CC-BY 4.0. Required attribution string: "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." **[fact]**
- Access paths **[fact]**:
  1. Earth Engine (needs a registered Cloud project; free for non-commercial/academic use).
  2. Public GCS bucket `gs://alphaearth_foundations`: Cloud Optimized GeoTIFFs, 8192×8192 px, 64 channels, int8 (value −128 = masked), organised `<year>/<utm_zone>/...`, filenames encode zone/year/pixel offsets, with overview pyramids down to 1×1, plus a manifest and a spatial index (GeoParquet/GeoPackage/CSV) with tile geometry, CRS, UTM and WGS84 bounds. A de-quantisation formula to float in [−1, 1] is given in the README (`developers.google.com/earth-engine/guides/aef_on_gcs_readme`). Billing: README mentions "provider pays" as of Jul 2026 — **[verify]** exact meaning and whether reads from a GCE VM in a US region cost egress.
  3. Mirror: Source Cooperative `source.coop/tge-labs/aef` (Radiant Earth + Taylor Geospatial Engine), full ~465 TB global dataset as COGs. **[fact]**
- Size arithmetic for contiguous US (~8.0 M km², Alaska/Hawaii excluded) **[calc]**:
  - 10 m: 8e10 pixels/yr × 64 B = 5.1 TB raw per year; ~3 TB compressed (estimate from global 465 TB).
  - 100 m (mean-pooled 10×10): 8e8 cells × 64 B = 51 GB per year.
  - 300 m (mean-pooled 30×30): 8.9e7 cells × 64 B = 5.7 GB per year.
  - Superseded for planning by the per-level table in `docs/decisions.md` D3 (l10 … l320, counted from the test-6 tile set).
  - float32 versions are 4× these numbers (relevant for FAISS flat indexes).
- Known quality evidence **[fact]**: Google's paper: ~24 % lower error than alternative featurizations across 15 sparse-label mapping tasks. Element 84 (Dec 2025): logistic regression on a habitat class "remarkably good" with minimal labels; similarity search excellent for water, decent with false positives for vegetation; annual change detection found large construction (Starbase, dams) and fine urban change; short-lived events (floods, fires) are treated as noise. Remote Sensing 2026 (irrigated cropland): 95 % OA with AEF features vs 84 % with raw Sentinel features; cross-year transfer 87–88 % OA; **cross-region transfer ~30 % OA** — the key caveat for us.
- Physical limits **[fact/paper + reasoning]**: identifies land use/land cover at site scale (≈0.5 ha and up); can detect that something small perturbs a pixel but cannot classify sub-pixel objects; never counts individual objects; annual only.

### 4.2 OpenStreetMap (labels + evaluation ground truth)

- Source: Geofabrik extracts (`north-america/us-latest.osm.pbf`, ~10 GB **[verify size]**), ODbL license (attribution required; derived databases are share-alike — **[verify]** implications for publishing probe training sets; scores/classifications derived from embeddings are not OSM data).
- Processing **[decision]**: `osmium tags-filter` → GeoParquet → DuckDB spatial join to our cell grid. Never use Overpass for bulk; Overpass only for the planner's small seed queries.
- Concept → tag mapping (initial) **[decision, extendable]**:
  - solar farm: `power=plant` + `plant:source=solar` (also `generator:source=solar` polygons)
  - wind farm: `power=plant` + `plant:source=wind`; turbines `power=generator` + `generator:source=wind`
  - greenhouse: `landuse=greenhouse_horticulture`, `building=greenhouse`
  - quarry / open-pit mine: `landuse=quarry`
  - container port: `industrial=port`, `landuse=port`, `harbour=*` + large area
  - airfield: `aeroway=aerodrome` (+ `disused`/`abandoned` variants for the "abandoned airfield" demo)
  - logistics park / warehouse: `building=warehouse`, `landuse=industrial` + `industrial=logistics`
  - refinery: `industrial=refinery`, `man_made=works` + `product=oil`
  - golf course: `leisure=golf_course`
  - data centre: `telecom=data_center` / `building=data_center` — **[open]** likely not separable from warehouses; test first.
- Known issues: incomplete (unmapped true positives look like our false positives), polygon margins, inconsistent tagging, class imbalance. Mitigations: sample positives nationwide; buffer/erode polygons before sampling; hard-negative sampling; verifier or hand-checked sample to separate "our FP" from "OSM missing".

### 4.3 EIA-860 / 860M (change ground truth, US)

- Generator-level records with lat/lon, technology, nameplate capacity, operating year/month and planned dates; monthly 860M lists planned/new generators. Free. **[fact]**
- Use: exact ground truth for "became a solar/wind farm between year A and B"; also for area-vs-capacity sanity checks.

### 4.4 Sentinel-2 imagery (for chips only)

- Sentinel-2 L2A COGs on AWS Open Data (`sentinel-cogs`, free egress) or via Planetary Computer STAC / Earth Engine. Used to render ~640 m true-colour chips for the UI and the verifier. Not used for modelling. **[decision]**

### 4.5 Official statistics (area-total comparisons)

- US: EIA capacity by state; USDA NASS for greenhouse/protected-culture acreage — **[verify availability/units]**. Europe (if reached): Eurostat, national statistics offices. Used to compare our per-region area totals for a concept against independent numbers.

---

## 5. System architecture

### 5.1 Components (one container each unless noted) **[decision, D2]**

Code lives in `src/<component>/` (uv workspace, `docs/decisions.md` D1). Shared code (AEF access, levels, cell ids, object growing, run logging, config, API schemas) is the `earthgrep` package in `src/common/`.

| Component | Role | Runs on | Milestone |
|---|---|---|---|
| `common` | Library, no container: `earthgrep.aef`, `levels`, `grid`, `objects`, `runlog`, `config`, `schemas`, `links` | all | MS2 |
| `ingest` | Read source COG overviews, write per-level layers (`l320`, `l80`/`l40`, `l20`) per tile and year; DVC-tracked | Batch: VM or Cloud Run Jobs, multiple workers | MS2 |
| `labels` | OSM extract (osmium) → seed places per concept; registries (USPVDB, EIA-860, FAA, MSHA) → truth tables | Batch | MS2 |
| `index` | Build the ANN index over the ANN-tier layer (job); serve kNN from RAM, plus the optional exact coarse pass (service) | One VM (RAM sized by D3) | MS2 brute force / MS3 ANN |
| `search` | Run the search phases (§5.4): coarse → ANN candidates → fine re-score → objects | Service next to `index` | MS2 |
| `api` | FastAPI: search, concepts, query, change, objects, stats, export | Cloud Run (MS3) → GKE (MS5) | MS2 skeleton / MS3 |
| `agents` | LLM roles: planner, seed check, verifier (chips → keep/drop + reason, logged) | Cloud Run + LLM API | MS3 |
| `mcp` | MCP server exposing the API tools to agents | Cloud Run | MS3 |
| `probes` | Train/evaluate/version concept probes; score layers | Batch (+ Vertex pipeline, W&B) | MS3 |
| `eval` | Precision@k / recall / counts per concept and held-out state vs registries; ANN recall vs brute force; LLM ablations | Batch | MS3 |
| `frontend` | MS2: static MapLibre page served by nginx (D7); MS4: concept panel, query box, results, chips, export | Cloud Run static → GKE | MS2 / MS4 |

`tiles` (PMTiles) is dropped until needed.

Single-command bring-up (`docker compose up` / `make run`) with small sample data is required by MS2; local frontend at e.g. `http://localhost:3000`, API at `http://localhost:9000` by MS4. **[fact, course]**

### 5.2 Grid and cell identity **[decision, details open]**

- Levels are 10 m × 2^k (l10, l20, l40, l80, l160, l320), so every cell nests exactly in its parent one level up (D5). Cell id = `(zone, level, row, col)` packed into a 64-bit integer, grid anchored at easting 160 m (`earthgrep.grid`, D6); tile origins measured to align at every level up to l640 for CONUS.
- UTM zones overlap: the tile index footprints stay inside each zone's 6° band, but the tile rasters reach past it, and out-of-band cell centres sit up to 108 m (l40) / 247 m (l320) beyond the edge. So 0.036 % of CONUS l40 cells are duplicates of a cell in the neighbouring zone (measured, D14). Rule: a cell belongs to the zone whose band contains its centre; drop the other copy (`LayerView.locate` does this for points; for results **[open]**, D14).
- H3 (resolution 6–8) only for frontend aggregation and per-region statistics, never as the primary key.
- Adaptive resolution (quadtree by child-vector variance) is a **stretch**; v1 uses the fixed tiers of §5.4.

### 5.3 Pooling **[decision, D5]**

- No pooling code: the COG internal overviews are the mean of the child vectors re-normalised to unit length (dataset README), so level 10 × 2^k m is read from overview k (`earthgrep.aef.read_level`). Masked = −128 in all channels. Layers are stored int8 in the source quantisation.

### 5.4 Search tiers and index **[decision on shape, levels open, D3]**

- Coarse (optional, e.g. l320, 84 M cells, 5.4 GB int8 for CONUS): exact brute force in RAM, picks candidate regions.
- ANN (**l80**, D3): FAISS `IVF16384_HNSW32,PQ32` per UTM zone, 10× exact re-rank, memory-mapped; recall@100 0.99 over CONUS in ~26 ms (feasibility test 7). `eval ann` reports ANN recall@k against brute force.
- Fine (l20 stored, or l10 read on demand from the source COGs in per-tile batches): re-score the candidates' children, then grow objects (§5.6).
- Levels come from config (`EARTHGREP_{COARSE,ANN,FINE}_M`), never hard-coded. Size table in `docs/decisions.md` D3.

### 5.5 Concept probes **[decision]**

- Model: logistic regression on the 64-d vector (65 parameters) or a small MLP (D17; best so far, test 11), `class_weight="balanced"`; threshold chosen per concept on held-out data for a target precision. Stored as JSON: weights, bias, threshold, training-set manifest (DVC hash), per-state metrics, version, created_by.
- Training set: a few hundred OSM positives sampled **across all states**, a few thousand random negatives + hard negatives from confusable tags (e.g. warehouse vs data centre). Minimum ten positives / ten negatives for click-trained concepts.
- Scoring: matrix-vector product over a layer; scores stored as int8 (0–255 → probability) per concept per year.
- Baseline for evaluation: k-NN on Sentinel-2 annual band statistics (mean/std per band) for the same cells. **[decision]**

### 5.6 Objects **[decision]**

- Threshold scores → 8-connected components at the fine tier (§5.4) → polygon (rasterio.features.shapes), area, centroid, mean and max score, bounding cells. Minimum object size configurable (default 0.5 ha).

### 5.7 Change **[decision, v1]**

- First implementation (27 Oct 2026, D22): signal 1 with the agent's seed vector instead of a probe, on New England, evaluated against USPVDB operating years; plan in `docs/multiyear-new-england.md`.
- Two signals: (1) concept-score delta between years A and B; (2) cosine distance between the cell's year-A and year-B vectors. "Became X" = score_B ≥ t and score_A ≤ t_low and delta above a margin. Validated against EIA commissioning dates (US solar/wind) and against stable control cells and drought-year cells to quantify weather-induced false changes.

### 5.8 Planner (LLM) **[decision]**

- Input: user text. Output (strict JSON): `{concept_name, osm_tags[], region (admin name or bbox), years {from, to} | null, filters[] (e.g. near=substation, min_area_ha), seeds[] (lat, lon, source)}`. If a concept exists in the library, use it; else derive seeds from OSM tags (Overpass, ≤ 300 features) or from LLM-named known instances; **always show seeds to the user**. The planner never touches the vector layers.

### 5.9 Verifier (vision LLM) **[decision]**

- For the top k (default 200) hits: render a Sentinel-2 true-colour chip (~640 m), ask "Is this a <concept>? Answer yes/no and one reason." Drop "no" with reason logged. Measured as an ablation: precision@k with vs without verifier, per concept. Cost target < $0.50 per query.

### 5.10 API (FastAPI) **[decision, draft contract]**

- `POST /search/similar` {lat, lon, year, k, region?} → ranked cells/objects
- `GET /concepts`, `POST /concepts` (train from tags or clicks), `GET /concepts/{id}/metrics`
- `POST /query` {text} → planner JSON → results (objects, count per region, verifier log)
- `POST /change` {concept_id, year_from, year_to, region} → objects that appeared/disappeared
- `GET /stats` {concept_id, region_level} → count and area per region
- `GET /objects/{id}` → polygon, chips, scores, explanation
- `GET /export` → GeoJSON/CSV
- OpenAPI spec is the contract of record; tests must cover every endpoint (≥ 50 % coverage at MS4, ≥ 70 % at MS5 on API/backend code). **[fact, course]**

### 5.11 MCP server **[decision]**

- Tools mirroring the API: `find_similar`, `list_concepts`, `train_concept`, `query`, `change`, `stats`, `export`. Returns compact GeoJSON and counts.

### 5.12 Frontend **[decision]**

- MapLibre GL, PMTiles for score/object layers, H3 hex heatmap at low zoom, cells/polygons at high zoom; left panel: concept library + train-by-click; top: query box with planner output (seeds shown); right: result list with chips and verifier reasons; export button. Desktop browser required, loading indicators, visible error/empty states. **[fact, course usability basics]**

### 5.13 Storage layout (GCS bucket `earthgrep-<env>`) **[decision]**

```
layers/{year}/l{level}/...               # int8 vectors per level (l320, l80/l40, l20); file format [open], D4
index/{year}/l{level}/...                # ANN index artifacts (D3)
labels/osm/{tag_set}/{version}.parquet
labels/eia/{version}.parquet
concepts/{concept_id}/{version}/probe.json
scores/{concept_id}/{year}/l{level}/*.int8
objects/{concept_id}/{year}/objects.parquet
tiles/{concept_id}/{year}.pmtiles
runs/{run_id}/log.jsonl                  # every query end to end
```
All of `layers/`, `index/`, `labels/`, `concepts/` are DVC-tracked with the bucket as remote. Locally the same layout sits under `data/` (`EARTHGREP_DATA_DIR`), and `data/sample/` is a small copy for `docker compose up`.

---

## 6. One query end to end (what a logged run contains)

User: "solar farms in Texas built since 2020".
1. planner → `{concept: solar_farm, tags: [power=plant, plant:source=solar], region: "Texas", years: {from: 2020, to: 2025}}`; concept exists → skip seeding.
2. probes → load `solar_farm@v3`; score 2025 coarse tier for Texas (≈ 0.2 s); ANN / threshold at the mid tier; refine at the fine tier for those cells; subtract 2019 scores.
3. objects → components ≥ 0.5 ha → 1,140 candidate objects **[illustrative number]**.
4. verifier → chips for top 200 by score; drops 9 (reservoirs, a feedlot) with reasons.
5. api → GeoJSON + count per county + verifier log + timing; comparison line: EIA lists N solar generators in Texas with operating year ≥ 2020; overlap M.
6. Everything above is written to `runs/{run_id}/log.jsonl` and is what we show in milestone presentations as "record of an actual run".

---

## 7. Evaluation protocol **[decision]**

- Retrieval: precision@k (k = 50, 100, 500) per concept **per state**, against OSM polygons (buffered); recall estimated on OSM-complete regions only.
- Baseline: k-NN / logistic regression on Sentinel-2 annual band statistics for the same cells.
- Area totals: our summed object area per state vs official statistics (EIA capacity as proxy for solar; USDA for greenhouses **[verify]**).
- Change: precision/recall of "became solar/wind between 2019 and 2025" against EIA commissioning dates; false-change rate on stable control cells and drought-year cells.
- Cross-region transfer: train on state set A, test on B; report the drop.
- Verifier ablation: precision@200 with vs without.
- Hard cases, reported explicitly: greenhouse vs parking lot, quarry vs construction site, solar vs reservoir/feedlot, snow-covered winter cells, data centre vs warehouse.
- MS5 validation gate (auto-deploy only if): per-concept precision@100 ≥ 0.8 on held-out states for the shipped concept set; API integration tests green. **[decision, thresholds may move]**

---

## 8. Scope

**In (core, in order):** ingest + pooled layers; OSM/EIA labels; concept training/scoring/versioning; similarity search; objects; change queries; API; map frontend; per-state evaluation with baseline.
**Then:** planner; verifier; MCP server; stats vs official numbers; PMTiles.
**Stretch:** saved concepts that rescore automatically when a new annual layer is released (fits MS5 "retraining triggered by new data"); unsupervised clustering of 2017–2025 trajectories into change types; adaptive quadtree resolution; Europe (DE, FR, NL, ES first).
**Out:** anything requiring fresh imagery or sub-annual cadence; sub-pixel objects (cars, individual panels, single houses); counting objects; running any foundation model ourselves; commercial imagery.
**Region:** contiguous US first. Europe only if US is serving by early November.

---

## 9. Engineering conventions **[decision]**

- Monorepo: one uv workspace (root `pyproject.toml`, one `uv.lock`); `src/<component>/` each with `Dockerfile`, `pyproject.toml`, `README.md`, `earthgrep_<component>/`, `tests/`; shared code only in `src/common/` (`earthgrep`). Python 3.14 (D9; frozen experiments stay on 3.12). `docker-compose.yml` at root brings the services up on `data/sample/`. `make sync | lint | test | up`.
- Data: DVC with GCS remote; every container documents which data version it uses (course requirement).
- Experiments: Weights & Biases for probe training runs (MS3 requires ≥ 1 logged, reproducible run on Vertex AI); Vertex AI Pipelines for preprocess → train → evaluate.
- CI: GitHub Actions on every push/PR (`.github/workflows/ci.yml`): `uv lock --check`, ruff, ty, pytest with a coverage floor (70 %), gitleaks over the full history, cached docker build per container, compose smoke test (`scripts/smoke.sh`); deploy on merge to `main` (MS5). Local pre-commit hooks mirror the fast checks (D10).
- Branches: `main` protected; `milestoneN` branches tagged at each submission; feature branches via PR.
- GCP: one shared project for the team **[open: which account/project; course credits are tied to g.harvard.edu accounts]**; region `us-central1` **[open]**; Cloud Logging for all services (MS3 monitoring requirement).
- Secrets via GCP Secret Manager / GitHub secrets; never in the repo.
- Every service logs a `run_id`; every query is reproducible from its log.

---

## 10. Cost and compute (contiguous US, two years indexed) **[calc, estimates]**

- Reading source data from Google's bucket: $0–30 (same-cloud reads; verify billing mode).
- GCS storage (two 100 m layers, labels, scores, tiles, DVC): 300–500 GB → $6–12/month.
- One-off batch (pooling pass, OSM processing, index build): $30–60 of VM time. Pooling is I/O-bound: a dozen small workers finish a year in hours.
- Index VM (16–32 GB RAM): $150–200/month on, $50–100 spot/partial.
- Cloud Run (api, planner, verifier, frontend): $0–20/month at demo traffic.
- Vertex AI Gemini (planner + verifier incl. evaluation + pseudo-labelling): $50–200 total.
- GKE final month: $50–150 (one zonal cluster's management fee waived per account **[verify]**).
- Optional GPU (text-alignment stretch): $20–50.
- Total ≈ $300–700 for the semester. No AWS needed (Sentinel-2 COGs on AWS Open Data have free egress). No GPU in the serving path.

---

## 11. Risks and the feasibility tests (run before MS1)

Failure modes, ranked: (1) a promised concept is not linearly separable in 64-d at usable precision (data centres likely); (2) cross-region collapse of probes (literature: 95 % in-region → ~30 % transferred for cropland); (3) annual change reflects weather, not construction; (4) OSM incompleteness deflates measured precision; (5) time: the first pass and index must exist by MS2.

Tests (each < 1 h; record results in `docs/feasibility.md`):
1. Earth Engine Code Editor: load 2024 layer, take the vector at Topaz Solar Farm (≈ 35.38, −120.06), dot product over a 200 km box, threshold 0.9. Pass: other Central Valley solar farms light up; note the false-positive classes.
2. Python: Overpass → 50 OSM solar polygons in CA and 50 in TX; sample embeddings at centroids via EE Python API; 500 random negatives; train LR on CA, test on TX. Pass: precision@100 ≥ 0.8 on TX. Fail → per-region probes become the design.
3. Sample embeddings for 20 data centres, 20 logistics warehouses, 20 container terminals; pairwise cosine matrix. Whatever separates goes on the concept list.
4. `rasterio` range-read of one COG from `gs://alphaearth_foundations`: confirm access/billing mode, overview levels and resampling, time a window read.
5. Change: a solar farm commissioned 2022 (EIA) — 2019 vs 2025 vector shift vs a stable field vs a drought-affected field. Pass: built site shifts far more than the drought field.
6. Clone and run `yagays/alphaearth-embeddings` on a small region; write the gap statement from what it cannot do.

---

## 12. Milestone plan (draft) **[decision, adjust after tests]**

- **MS1 (29 Sep):** SOW with sections per §2; wireframes of map + concept panel + query box; data section built from §4; risks from §11; this document's architecture as preliminary design.
- **MS2 (20 Oct):** (submitted plan: US embeddings stored at 320 m and 80 m on our first servers; a first search from OSM seed places runs end to end with one command and shows results on a simple map) `ingest` at the D3 tiers; `labels` for solar/greenhouse/quarry; `probes` baseline trained and evaluated (this is our "baseline model"); DVC; compose bring-up with sample data; app skeleton (map showing a scored layer).
- **MS3 (12 Nov):** full contiguous US layers; index service on a VM; API on Cloud Run with tests; probe training as a Vertex AI pipeline with W&B run; Cloud Logging; objects and change endpoints.
- **MS4 (1 Dec):** frontend end-to-end locally; planner + verifier; MCP server; CI with ≥ 50 % coverage; design document with diagrams; per-state evaluation tables.
- **MS5 (11 Dec):** GKE deployment with scaling demo; CI/CD deploy-on-merge, ≥ 70 % coverage; validation gate; retrain-on-new-layer job; 6-minute video; Medium blog post; showcase demo (§6 query live, then the same via Claude over MCP).

---

## 13. Open decisions (resolve early, record here)

- Fine tier (l20 stored vs l10 on demand); whether l40 ever replaces l80 as ANN tier (§5.4, D3).
- Layer storage format (D4).
- Which states first for MS2 (suggest CA, TX, AZ: sunny, lots of EIA solar, varied terrain).
- LLM provider for planner/verifier: Gemini on Vertex (bills to GCP credits) vs Claude/OpenAI (needs separate credits).
- GCP project ownership and credit routing.
- Concept list after test 3.
- Whether to publish probes and evaluation tables openly (license check vs OSM ODbL).

---

## 14. Glossary

- **Embedding / vector:** the 64 numbers describing a pixel-year. **Cosine similarity / dot product:** similarity score in [−1, 1] between two vectors.
- **Layer:** all vectors for one year at one resolution (l10, l20, l40, l80, l320; D5).
- **Cell:** one grid element at a given level; **object:** a connected group of high-scoring cells with a polygon.
- **Concept / probe:** a named logistic-regression classifier on the vectors, with threshold and metrics.
- **Seeds:** example locations used to train a concept.
- **Planner / verifier:** the two LLM roles (text → structured query; chip → keep/drop).
- **COG:** Cloud Optimized GeoTIFF, supports HTTP range reads. **PMTiles:** single-file vector tile archive served statically. **H3:** hexagonal hierarchical grid used only for aggregation.
- **OSM:** OpenStreetMap; **EIA-860:** US generator inventory; **DVC:** data version control.

---

## 15. References

- AlphaEarth Foundations paper: https://arxiv.org/abs/2507.22291
- Earth Engine catalog entry: https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_SATELLITE_EMBEDDING_V1_ANNUAL
- GCS README (bucket layout, quantisation): https://developers.google.com/earth-engine/guides/aef_on_gcs_readme
- Source Cooperative mirror: https://source.coop/tge-labs/aef
- 2025 layer announcement: https://medium.com/google-earth/alphaearth-foundations-satellite-embeddings-a-look-at-our-planet-in-2025-f23349370399
- BigQuery vector-search tutorial: https://medium.com/google-earth/embedding-vector-search-and-beyond-with-big-query-earth-engine-and-alphaearth-foundations-147135d1eeab
- Custom Satellite Embeddings (Maps Platform): https://mapsplatform.google.com/resources/blog/introducing-custom-satellite-embeddings-powered-by-alphaearth-foundations/
- Element 84 evaluation: https://element84.com/machine-learning/exploring-alphaearth-embeddings/
- Irrigated cropland evaluation (Remote Sensing 2026): https://www.mdpi.com/2072-4292/18/7/1065
- yagays/alphaearth-embeddings: https://github.com/yagays/alphaearth-embeddings
- freecodecamp similarity-search tutorial: https://www.freecodecamp.org/news/how-to-use-alphaearth-for-similarity-search-in-google-earth-engine/
- geoai / leafmap AlphaEarth examples: https://opengeoai.org/examples/AlphaEarth/
- Course milestone pages: https://harvard-iacs.github.io/2026-AC215/ (milestone1 … milestone5)

---

## 16. Instructions for AI agents working on Earthgrep

1. Treat everything marked **[verify]** or **[open]** as unsettled; do not write code that silently assumes one option — make the assumption explicit in a comment and in `docs/decisions.md`.
2. Never invent data specs (band order, quantisation formula, file naming): read the GCS README or the catalog page and cite it in the code comment.
3. Keep the cell-id convention (§5.2) and storage layout (§5.13) unless a recorded decision changes them.
4. The LLM components are planner and verifier only. Do not propose an LLM in the scoring path over the layers.
5. Every feature must come with (a) a test, (b) a way to run it on the `data/sample/` subset offline, and (c) a log line with `run_id`.
6. Prefer the simplest thing that works (course guideline): brute-force before approximate indexes, logistic regression before anything deeper, and justify any addition by the problem it solves.
7. When writing for the proposal or milestone docs, distinguish clearly "what we built" from "what we used" (Google embeddings, OSM, EIA, Sentinel-2, FAISS, MapLibre).
8. Attribute the dataset with the required CC-BY string anywhere the data or derived layers are shown.
9. Cadence is annual and objects are ≥ ~0.5 ha; do not promise real-time or object counting anywhere.
10. Update this file when a decision is made; bump the status line at the top.
