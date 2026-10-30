# Earthgrep agent MVP: shared contracts (binding for all build sessions)

Written 20 Oct 2026, ~00:45 ET, for the prototype built tonight. The public API contract is `earthgrep-frontend-contract.md` (section 4, `/api/v1`, jobs + events). This file adds the internal contracts. Copy both into the repo as `docs/ms2/frontend-contract.md` and `docs/ms2/agent-contracts.md`.

## The pipeline (one job = one user query)
1. The API receives `POST /api/v1/jobs {text}` and queues the job (Redis, arq) → returns `job_id`.
2. An agent worker (App VM) runs the harness:
   1. **Plan** briefly: what is the user looking for, which region (default: all of CONUS), how to find examples.
   2. **Find 10–20 seed places**, usually OSM (Overpass), otherwise Wikidata, geocoding, web search.
   3. **Look at the seeds** (aerial imagery, vision check) and keep the good ones.
   4. **Seed vectors:** search service `/v1/vectors` → average of the kept seeds, normalised = the query vector.
   5. **Similarity search** over the clustered index: search service `/v1/search`, regions, top sites (k ≤ 100).
   6. **Inspect the results** with imagery (vision check, at most 100 sites), judge each against the query.
   7. **Return** the ranked sites with verdicts.
3. Every step writes **events** (see below), which the frontend polls.

No precomputed concept vectors, no probes, no click-to-search in the MVP.

## Vector space (search and vectors must agree)
- Source: AlphaEarth Satellite Embedding V1, annual 2024, **40 m overview level**, int8.
- Decode: `((v/127.5)**2)*sign(v)`; `-128` = masked/invalid.
- Every vector is L2-normalised after decoding; similarity = dot product (cosine), range −1..1.
- One shared `decode()` in `src/common`. Tiles are stored **south-up** (reuse the existing orientation fix).
- Layer id: `l40-2024`. Index build: `gs://earthgrep-dev-layers/index/l40-2024/aef-v1-2024-l40-k65536-20261019T2342Z/`, copied to `/mnt/index` on `eg-core`.

## Search service (Core VM `eg-core`, port 9200, header `X-Internal-Token: $SEARCH_INTERNAL_TOKEN`)
- `GET /health` → `{status, layer, build_id, loaded: bool}`
- `POST /v1/search`
  - request: `{vector: [64 floats], regions: ["US-MA", …] | ["US"], layer: "l40-2024", k_sites: int ≤ 100 (default 100), scan_fraction: 0.004, min_cells: 655360, exclude: [[lon, lat], …] (optional, seed locations to drop), merge_m: 120}`
  - `"US"` = every state shard, excluding `US-NONE`.
  - Planner: scan clusters nearest to the vector inside the chosen state shards until max(scan_fraction × cells in those shards, min_cells) cells are scanned; exact int8/decoded scoring; take the top cells; merge neighbouring cells (within `merge_m`) into sites; drop sites within ~200 m of `exclude` points.
  - response: `{sites: [{site_id, lon, lat, similarity, cell_count, area_m2, region, bbox: [minLon, minLat, maxLon, maxLat]}], stats: {mode, regions, clusters_probed, cells_scanned, bytes_read, ms}}`
- `POST /v1/change` (added 29 Oct 2026 for multiyear change queries; design and measurements in `docs/ms2/search.md`). Off unless the search box sets `EARTHGREP_CHANGE=1` (501 otherwise); no agent calls it yet.
  - request: `{vector: [64 floats], layer_from: "l40-2018", layer_to: "l40-2023", direction: "gained" | "lost" (default gained), line_from: float, line_to: float, regions, k_sites ≤ 100, scan_fraction: 0.1, min_cells: 655360, exclude, merge_m: 120}`
  - `line_*` = the "is X" score threshold in each year; calibrate on the seeds' scores in that layer (the evaluation used their 10th percentile). gained = X in `layer_to` (score ≥ line_to) and not X in `layer_from` (< line_from); lost = the reverse.
  - `conditions` (optional, ≤ 4): `[{vector: [64 floats], layer: "from" | "to", min?: float, max?: float}]`, another concept that must hold in one of the two years (e.g. "was farmland" in `layer_from` for "farmland converted to solar"); each site then reports `conditions: [score, …]` at its best cell, and `stats.below_line` counts the cells before the conditions.
  - Both layers must be on the search box's local disk and have the same resolution (422 otherwise).
  - response: `{sites: [{site_id, lon, lat, change, score_from, score_to, cell_count, area_m2, region, bbox}], stats: {layer_from, layer_to, direction, mode, regions, clusters_probed, cells_scanned, candidates, capped, joined, kept, scan_ms, join_ms, ms, build_ids, processes}}`; sites ranked by `change` (score_to − score_from for gained, score_from − score_to for lost) at their best cell.
- `POST /v1/vectors`
  - request: `{points: [{id, lon, lat}] (≤ 500), polygons: [{id, geometry: GeoJSON Polygon/MultiPolygon}] (≤ 50), max_cells_per_polygon: 25, layer: "l40-2024"}`
  - reads the 40 m cells directly from Google's public AlphaEarth 2024 files (the tile containing each location; cache tiles), never from the index.
  - response: `{items: [{id, lon, lat, n_cells, vector: [64 floats] | null, valid: bool}], layer}`; a polygon's vector = normalised mean of up to `max_cells_per_polygon` cells sampled inside it.
- Errors: 401 without token, 422 bad input, 503 while the index is loading.

## Tools library (`src/tools`, package `earthgrep_tools`, used by the agent workers)
Async Python functions with typed (pydantic) results, each with timeouts, retries, polite rate limits and a Redis cache (24 h). A `User-Agent: earthgrep/0.1 (linus@earthgrep.com)` on every outside request.
- `osm_find(tags: list[str], region: str | None, bbox: list[float] | None, limit: int = 50)` → places `{osm_id, name, tags, lon, lat, geometry (simplified polygon or None), area_m2}`. Overpass API (configurable endpoint, fallback mirror); polygons preferred, points flagged.
- `geocode(text)` → `{name, lon, lat, bbox, region_id}` (Nominatim, ≤ 1 request/s).
- `wikidata_search(text, limit)` and `wikidata_sparql(query)` → rows with coordinates where available.
- `imagery_chip(lon, lat, size_m: 200–2000, px: 512)` → `{chip_id, png_bytes, source, captured, attribution, gsd_m}`. US aerial imagery (NAIP, public domain) via Microsoft Planetary Computer; avoid per-chip STAC searches (they were throttled earlier), cache chips in Redis by `chip_id`.
- `regions()` → state ids, names, bboxes (Census 2024).
- Web search/fetch is not in this library: the harness uses Anthropic's server-side web search/fetch tools.

## Agent worker (App VMs, arq worker in the `agents` component)
- Orchestrator model `AGENT_MODEL` (default Claude Sonnet 5.5), vision checker `VISION_MODEL` (default Claude Haiku 5.5). Own harness on the Anthropic Messages API with tool use (no Claude Code CLI on servers).
- Tools the orchestrator sees: `find_osm_places`, `geocode`, `wikidata`, `web_search`/`web_fetch` (server tools), `inspect_places` (vision sub-call: chips for a list of places + a question → per place `{verdict: yes|no|unsure, confidence, reason}`; runs the vision model in parallel batches, the orchestrator does not receive the images), `view_place` (one chip shown to the orchestrator itself, rarely), `seed_vector` (→ `/v1/vectors`, returns stats, not raw numbers), `similarity_search` (→ `/v1/search`), `finish(sites, summary)`.
- **Budgets per job** (settings): `AGENT_MAX_STEPS=30`, `AGENT_MAX_IMAGES=150`, `AGENT_MAX_USD=0.75`, `AGENT_TIMEOUT_S=300`, `RESULT_CAP=100`. On a budget hit: finish with what it has and say so.
- All workers share the Redis counter `claude:inflight` (limit 20) before every Anthropic call.

## Queue and job store (Redis on `eg-core`)
- arq queue name `earthgrep:jobs`; the API enqueues `run_job(job_id)`.
- `job:{id}` hash: `status`, `session_id`, `conversation_id`, `client_msg_id`, `text`, `created_at`, `updated_at`, `last_seq`; TTL 24 h.
- `job:{id}:events` list of JSON events (`seq` from 1, append-only); TTL 24 h. The helper `append_event(job_id, type, data)` lives in `src/common/earthgrep/jobs.py` (owned by the API/agent session).
- `idem:{session_id}:{client_msg_id}` → `job_id` (idempotent create).
- At the end the worker writes one `query_runs` row in Postgres: text, plan, seeds (kept/rejected), query-vector stats, search stats, sites, verdicts, models, tokens, cost, timings, layer, build id, code version.

## Events (additions to the frontend contract; the frontend ignores types it doesn't know)
Existing: `status`, `plan`, `message`, `results`, `error`.
New:
- `tool`: `{name, summary, ms}`, one line per tool call ("Found 37 golf courses in OSM in Massachusetts").
- `seeds`: `{seeds: [{id, name, lon, lat, source, kept: bool, reason, chip_id}]}`.
- `check`: `{site_id, status: confirmed|rejected|uncertain, confidence, reason, chip_id}`.

`results` sites carry `verification` from the checks and `details.chip_id`.
**New endpoint (additive):** `GET /api/v1/chips/{chip_id}` → the PNG (session required), so the UI can show what the agent looked at.

## Secrets and money
- `ANTHROPIC_API_KEY` is set on the App VMs only **after** the password gate (`/api/v1/session`) works, because the API is public (then `dev.earthgrep.com`; since 20 Oct `app.earthgrep.com`, without Cloudflare Access).
- Anthropic workspace `earthgrep` has a monthly spend cap. Expect roughly $0.1–0.5 per job.
