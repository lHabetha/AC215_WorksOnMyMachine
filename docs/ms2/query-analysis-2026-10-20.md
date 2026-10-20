# Why "solar farms in texas" and "airports in Texas (seeds outside Texas)" disappointed

Two live queries on app.earthgrep.com, 20 Oct 2026 (code `800cc77`, build `aef-v1-2024-l40-k65536-20261019T2342Z`):

| Job | Query | Result |
|---|---|---|
| `1b7d750d…` (query_runs id 35) | solar farms in texas | 50 sites, top 25 checked, **7 confirmed** (looked like ~3 places) |
| `c4b0b8e2…` (id 36) | find airports in texas by using seeds only outside of texas | 50 sites, all in the Panhandle, **0 of 25 confirmed**, 0 returned |

Everything below is read-only: query_runs rows, the GCS traces, OSM ground truth from PostGIS on eg-geo, and
~250 re-run searches through `/v1/vectors` and `/v1/search` inside the search container on eg-core. No Anthropic
calls were made. Raw numbers: [`logs/query-analysis-20261020.txt`](logs/query-analysis-20261020.txt); scripts:
`experiments/query-analysis-20261020/`.

**Metric.** precision@N = share of the top N sites within 300 m of an OSM object of the kind in Texas (solar:
281 `power=plant` + `plant:source=solar` polygons and 29 large `generator:source=solar` polygons; airports: 534
`aeroway=aerodrome` polygons and 1,624 runways). It is a lower bound: in the live solar run the image check confirmed
7/25, OSM matches 4/25 (one confirmed farm at 32.11, −102.55 is not in OSM). "Distinct" counts different OSM objects
among the top 100.

## Findings, ranked

### 1. The averaged query vector is mostly "average Texas", not the object

`seed_vector` averages 25 random cells inside each seed polygon, then averages the seeds. Averaging many different
unit vectors pulls the result towards the dominant direction of the landscape. Measured:

| Query | cos(query, TX mean vector) | cells of 30 other real TX solar farms: median / max cos to query | similarity of results 1–50 |
|---|---|---|---|
| live solar (8 seeds) | **0.87** | **0.68 / 0.86** | 0.92 → 0.90 |
| live airports (7 seeds) | 0.82 | runway cells of 25 TX airports: 0.59 / 0.78 | 0.94 → 0.93 |

Real solar-panel cells score lower than the West Texas rangeland that filled the results. The results are a flat
band (0.919 → 0.902 over 50 sites), so the order inside it is mostly noise. In OSM terms, live solar reached
precision@50 = 0.06. For airports, **0 of 50** results are within 300 m of any of the 2,158 TX aerodromes/runways.

The same 8 solar seeds, used differently (round 2, same seed cells):

| Query built from the 8 live seeds | p@25 | p@50 | p@100 | distinct farms |
|---|---|---|---|---|
| mean (live method) | 0.08 | 0.06 | 0.06 | 5 |
| mean minus 0.5 × TX background | 0.36 | 0.30 | 0.26 | 13 |
| multi-query: one search per seed, interleaved | 0.28 | 0.30 | 0.23 | 19 |
| probe (logistic regression: the seed cells most typical across seeds vs TX background) | 0.40 | **0.42** | **0.41** | **25** |

With 20 large TX solar plants as seeds: mean 0.14 → multi-query **0.50** p@50 (25 distinct), background removal 0.32,
probe 0.12. So multi-query is the most consistent gain; the probe is the best on one seed set and poor on another.

### 2. Airport seeds were the wrong kind of example

Seeds were 7 `aeroway=aerodrome` polygons taken from a random 5–6 per state (Raton, Sundance Airpark, Fort Sumner…:
mostly small GA fields). An aerodrome polygon is mostly grass; at 40 m a runway (~30 m wide) is less than one cell,
and 25 random cells inside the fence are grass and desert. Same evaluation, varying only the seeds:

| Seeds (all outside Texas unless noted) | mean query p@50 | best method p@50 | distinct airports @100 (best) |
|---|---|---|---|
| live: 7 aerodrome polygons (small fields) | **0.00** | 0.12 (probe, consensus cells) | 8 |
| same 7 airports, cells along their runways | 0.12 | 0.28 (multi-query, background removal) | 17 |
| 12 big paved airports (OK/NM/LA/AR/KS), polygons | 0.22 | — | 15 |
| the same 12, cells along runways | 0.24 | 0.38 (multi-query, background removal) | 24 |
| 24 paved runways ≥ 1,500 m, **one centre point each** | 0.26 | 0.40 (multi-query) | 21 |
| 12 random runways of any surface, centre point | 0.04 | 0.08 | 5 |
| reference: 12 big TX airports, runway cells | 0.34 | 0.46 (multi-query) | 35 |

So seeds from outside Texas work (0.26–0.40) once they are paved runways rather than aerodrome outlines. The
Panhandle rangeland match came from grass seeds, not from the out-of-state constraint as such.

### 3. The agent stopped instead of iterating

Both runs used 6–7 of 30 steps and $0.07–0.08 of $0.75. The airport agent saw mean pairwise seed similarity 0.54
and 0/25 confirmed, said why, and finished with nothing. The prompt has no "re-seed and search again" step.
Seed candidates came from `limit: 5` random samples per state, with no size or surface preference.

### 4. Fragments: 7 confirmed = 4 farms

`typical_size_m` was 800 (prompt example: "solar farm ~500"), so `merge_m` = 267 m. TX solar plants in OSM have
median area 1.4 km² (153 of 281 are over 1 km²). The 7 confirmed sites are 4 farms: an unmapped farm near
32.11, −102.55 (3 sites), ANSON Solar Center (2), Rambler Solar, and `R15822650`. `merge_m` 800 instead of 267: p@50
0.06 → 0.08, distinct 5 → 7 (small gain, but it frees result slots and removes the "clumps").

### 5. Image-check date lag rejects new farms (smaller, inferred)

5 of 13 solar seed candidates were rejected as "no panels": Shakes (built 2022-06), IP Radian (2023), Orion I
(2024-08), True North (2024-12), Millers Branch (2026-02, correctly). NAIP imagery predates the 2024 embeddings, so
farms built 2023–24 look like fields in the chip but like solar in the vector. The same must happen to some results.
Not measured on results.

### Not the cause

| Hypothesis | Evidence |
|---|---|
| It re-found the seeds (exclusion is only 200 m) | Live solar: 1 of 50 results on a seed farm (rank 50, ENGIE Long Draw); 0 of 7 confirmed are seeds. Becomes real once queries improve: per-seed searches hit seed farms 15×/100 with 20 seeds, because the 200 m circle around one point does not cover a 5 km² farm. |
| Clustered (IVF) search misses things | Scanning 5 % instead of 0.4 % of Texas: same top results (solar p@50 0.06 → 0.10 noise, airports identical); 1.4–1.6 s instead of 0.25 s. |
| Too few checks (25) or k = 50 | At 6 % precision, checking 50 adds ~1–2 farms. The query is the bottleneck. |
| Search too slow / costs | Search 0.25–0.37 s; jobs 41–53 s, first results 23–34 s, $0.072–0.077. |

This matches Experiments 2 and 5 (`docs/experiments.md`): "the bottleneck is the query, not the search engine";
probes 0.163 vs averages 0.145; airports and solar have low precision at 40 m.

## What to change

### Quick and safe today (prompt only, one App VM redeploy)

| Change | Where | Expected effect (measured above) |
|---|---|---|
| Airports: seed with **paved runways as points** (`aeroway=runway`, ask the check "Is there a paved runway at the centre?"), 15–25 of them, prefer larger public airports; not aerodrome outlines | `prompts.py` step 2 + typical sizes | airports p@50 0.00 → ~0.20–0.26 with the current mean |
| Solar: `typical_size_m` ~1,500 for utility-scale farms (prompt example says 500) | `prompts.py` | fewer fragments, distinct farms 5 → 7 |
| Ask for 12–20 seeds and, if fewer than ~1 in 5 checks confirm, re-seed once (bigger, clearer, more similar examples) and search again; budget allows it | `prompts.py` steps 4–6 | turns a 0-result run into a second attempt instead of a stop |

`find_osm_places` treats several tags as OR, so it cannot filter `surface=asphalt` itself; the image check does that.
Runway lines already come back as points at their bbox centre (on the pavement for straight runways), so no code is
needed.

### After MS2 (code)

| Change | Expected effect |
|---|---|
| **Multi-query search**: one `/v1/search` per seed (k 50), interleave round-robin, dedupe within ~400 m | most consistent gain: solar 0.06 → 0.30 and 0.14 → 0.50; airports 0.24 → 0.34, TX 0.34 → 0.46; +2–5 s for 8–20 seeds |
| Exclude seeds by **polygon** (plus a margin), not a 200 m circle around one point | needed once multi-query works (15 seed-farm hits per 100) |
| **Probe** from seed cells vs background (centroids weighted by state counts), then retrain on check verdicts (roadmap item 2) | solar 0.06 → 0.42 on the live seeds; unstable alone (0.12 on another set), so pair with feedback |
| Background removal (subtract 0.5 × the region's mean vector) as an option | solar 0.06 → 0.30, but TX runways 0.34 → 0.20, so not a default |
| `/v1/vectors` accepts lines (sample cells along runways) | runway-cell seeds 0.12–0.24 vs polygons 0.00–0.22 |
| Image check knows the NAIP year; "no" on an OSM seed with a later `start_date` = unsure | keeps 2023–24 farms as seeds |
| Multi-scale index (160 m) for airports | untested here |

## How this was measured

- `infra/gcp/query-run.sh --last 12` for both rows; traces from `gs://earthgrep-dev-layers/traces/2026/10/20/`.
- Ground truth: `experiments/query-analysis-20261020/gt.sql` on eg-geo (osm_admin, SELECT only).
- Experiments: `exp_body.py` / `exp2_body.py` (inputs prepended as `INPUT = …`) piped into `docker compose exec -T
  search python -` on eg-core over IAP. They call `/v1/vectors` and `/v1/search` on 127.0.0.1:9200 and read
  `centroids.f32` + `US-TX.offsets` for the Texas background mean. Seed cells are 25 random points inside each polygon
  (seeded), so the replay of the live solar query is close but not byte-identical (top similarity 0.9192 vs 0.9186).
- Evaluation: `evalexp.py`, `evalexp2.py` (shapely, EPSG:5070, 300 m tolerance).
