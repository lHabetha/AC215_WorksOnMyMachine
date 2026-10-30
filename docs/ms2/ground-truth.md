> Repo copy of the team ground truth (`earthgrep-mvp-ground-truth.md`, maintained by Linus outside the repo).
> The 4-page human overview is [`overview.pdf`](overview.pdf). Paths below are repo paths unless they name those two files.

# Earthgrep MVP: ground truth (infrastructure, agent, code, decisions)

**Version:** 2.3, 20 Oct 2026, ~18:30 ET (22:30 UTC), the evening of the MS2 deadline (2.2 fact-checked against `milestone2`: laptop `make up` runs on fakes, not a Rhode Island sample; CI wording and counts; PR #11 merged; small corrections). The code on `milestone2` is **frozen for MS2** (Linus): no product changes, optimisations or deploys before grading. **Owner:** Linus Habetha.
**Audience:** the Earthgrep team's AI coding agents (Claude Code, Cursor, …) and any teammate who wants the full picture. The short human overview is `earthgrep-mvp-overview.pdf` (4 pages). The previous version (04:00 ET) is kept as `earthgrep-mvp-ground-truth-2026-10-20-0400.md`.

---

## 0. How to use this document (read first, agents)

- This file is the **shared ground truth** for the MVP: what exists, how it works, where the code is, which numbers we measured, and **why** each decision was made (with the alternatives we rejected). When a teammate asks "why do we do X?", answer from section 15 (decision log) and the section about X.
- **Precedence when sources disagree:**
  1. the running system and the code on branch `milestone2` (and the per-component docs in `docs/ms2/` there);
  2. this file;
  3. older planning docs (`Earthgrep MS2 Infrastructure` PDF of 19 Oct, `HANDOFF.md`, `EARTHGREP_CONTEXT.md`, `docs/CONTEXT.md`, `docs/speed-plan.md`, the 04:00 ET version of this file). Those are **partly outdated**; section 14 lists what changed.
- **Status markers:** ✅ live and verified · 📋 planned / decided but not built · ⏸ deferred until after MS2 · ❌ tried and rejected.
- **Executive decisions** in section 15 marked "Linus" were made by Linus explicitly; treat them as settled unless he reopens them. Decisions marked "measured" follow from an experiment; cite the number.
- Do not paste secrets anywhere. Secret names are listed in section 5.6; values exist only in `.env` files on the VMs (and in Linus's macOS Keychain for the Anthropic key).

### 0.1 Changed since 04:00 ET (this version)

Everything that was 🔄 at 04:00 is finished and live. Verified at ~21:00 UTC against GitHub and the VMs (section 5.9):

- **All MS2 code is merged into `milestone2`** (last code commit `3b0a099`, #28; every other merge after #25 is docs only): #17 agent, #18 direct imagery + sweeper, #19 PostGIS, #20 contract 1.1.0, #21 Alvin's web app, #22 integration docs, #23 query analysis, #24 search cache-race fix, #25 agent checks all top-100, #28 password screen at `/` (no app landing page). Open on purpose: #9 only; Luca's #11 (MS2 checklist) was merged at the freeze as `docs/ms2/checklist.md` (`826c14b`).
- **Deployed:** App VMs at `3b0a099` (#28, frontend only; agent as in #25), eg-core at `500c56f` (#24, includes the BLAS speed fix), eg-geo runs PostGIS. `osm_find` reads **PostGIS** on both App VMs.
- **Imagery:** chips are read directly from the public NAIP COGs; the Planetary Computer rate limit is gone (section 10).
- **Frontend:** Alvin's web app is served by the API at `https://app.earthgrep.com` (`/` = password screen → `/app`; the app's own landing page was dropped in #28), contract `openapi.yaml` 1.1.0-ms2 (section 7).
- **Agent (#25):** aims for 20–30 vision-verified seeds, Haiku checks **all top-100** results, seeds may appear in results (confirmed without a new image), new budgets 40 steps / 300 images / $1 / 420 s (section 8).
- **Measured end to end:** browser e2e and a 5-query parallel test through the real web app; golf courses in MA with the #25 agent: **77 confirmed** of 85 shown in 66 s for $0.13 (section 8.5).
- **Query analysis (#23):** why TX solar and airports fail and golf/quarries work; three search improvements for after MS2 (section 8.6).
- **Search cache race (#24)** found and fixed (section 6).
- **Roadmap after MS2** rewritten with Linus's list (section 13).
- **CI/CD and the development process** documented with the GitHub Actions history (section 11.4, `docs/ms2/ci.md`).
- **Repository tour** for clicking through GitHub: folder by folder, file by file, one query through the code, and the known mess (section 11.2); the repo's README files were updated to match (PR #30).
- **Repo docs** `docs/ms2/README.md`, `agent.md` and `search.md` updated to the live state, and this file + the PDF copied to `docs/ms2/` (docs PRs #26, #27, #29, #30 and the fact-check PR of 20 Oct evening).

---

## 1. What Earthgrep is

- **Product:** a search engine for places on Earth. A user types what they want to find ("golf courses in Massachusetts", "quarries in Pennsylvania", later "illegal garbage dumps in Texas"); Earthgrep returns ranked places on a map, checked against aerial imagery, with an honest summary.
- **Core idea:** Google DeepMind's **AlphaEarth Foundations Satellite Embedding V1** gives every 10 m × 10 m patch of land a 64-number vector per year that describes what the place is like (seasonal colour, texture, wetness, surroundings). Similar places have similar vectors. We cannot search by words directly, so an **AI agent** finds example places (seeds), checks them on aerial photos, averages their vectors into a query vector, searches a pre-built index for the most similar places, and checks the results with a vision model on aerial photos.
- **Context:** Harvard AC215 (MLOps & LLMOps, Prof. Pavlos Protopapas; project TF: Patrick) final project of team **"Works on my Machine"**, and possibly a startup (domain `earthgrep.com`, in stealth: no public team names or claims).
- **Milestone 2 (MS2):** due **Tue 20 Oct 2026, 21:00 ET**. Branch `milestone2`. 15-minute presentation to Patrick plus repo walkthrough; every member must be able to explain every part ("I didn't do that part" is not accepted). The expected questions are about the **infrastructure** and the **code structure on GitHub** (sections 5 and 11).
- **MVP scope (Linus):** contiguous US (CONUS) only, **one year (2024) only**, **40 m** resolution, US states as shards, an agent that finds seeds live (no precomputed concept vectors, no probes), live and reachable on the web for several users at once.

### 1.1 Team and who did what (as of 20 Oct)

- **Linus:** project lead; ran all experiments (Experiments 1–5, with Claude Code on GCP), the index build, the whole serving infrastructure, search service, tools library, agent harness, PostGIS VM, imagery work, integration and the query analysis, all built with Claude Code sessions he directed. He deploys to the VMs.
- **Alvin:** frontend (Vite + React + TypeScript + MapLibre, `src/frontend`, PR #21) and the 1.1.0 contract draft (PR #20), built against the API contract with mocks; Linus integrated and deployed it.
- **Anthony:** earlier ANN index work (80 m FAISS IVF-PQ per UTM zone, test 7/8, decision D3) and PR #9 (probes, MLP, strict metric; on hold until after MS2).
- **Nic:** team member (role for the remaining MS2 work: assigned by Linus).
- **Luca Grossmann:** PR #11 (MS2 checklist, merged at the freeze as `docs/ms2/checklist.md`).

---

## 2. Data: AlphaEarth embeddings

- **Format:** 64-d unit vectors stored as int8, one per 10 m pixel per year (2017–2024). `-128` = masked/invalid. **Decode:** `((v/127.5)**2) * sign(v)`, then L2-normalise. One shared function `earthgrep.aef.decode` (256-entry lookup table, `src/common/earthgrep/aef.py`) is used everywhere (index build, search, seed vectors), so all vectors live in the same space.
- **Files:** cloud-optimised GeoTIFFs (COGs), 64 bands, tiles of 8,192 × 8,192 px (~82 km), one UTM zone per tile, **stored south-up** (row 0 is the south edge; this bit us once). Internal overviews: 20/40/80/160/320 m (averaged and re-normalised by Google).
- **Where:** `gs://alphaearth_foundations/satellite_embedding/v1/annual/` (public, anonymous HTTPS range reads) and an AWS mirror (Source Cooperative, us-west-2, 2018–2024). Global coverage.
- **Tile counts:** 1,537 tiles touch the 49 Census state polygons (our build); 1,532 touch Natural Earth US land (D15); 1,924 touch the CONUS bounding box (the extra 392 are Mexico, Canada and water). Settled.
- **Neighbouring UTM tiles overlap ~100 m:** we keep a cell only in the tile whose zone's 6° longitude band contains the cell centre (D14). This dropped 1,935,287 cells (0.036 %).

### 2.1 Sizes (one year, vectors + 8-byte cell IDs ≈ 72 bytes/cell)

| Region | 10 m | 20 m | 40 m | 160 m | 320 m |
|---|---|---|---|---|---|
| CONUS (measured at 40 m) | ~5.6 TB | ~1.4 TB | **385.5 GB, 5.35 B cells** | ~24 GB | ~6 GB |
| US incl. Alaska/Hawaii (est.) | 6.8 TB | 1.7 TB | 0.42 TB | | |
| Europe without Russia (est.) | 4.1 TB | 1.0 TB | 0.25 TB | | |
| South America (est.) | 11.7 TB | 2.9 TB | 0.73 TB | | |
| Canada (est.) | 6.5 TB | 1.6 TB | 0.41 TB | | |
| Mexico (est.) | 1.3 TB | 0.32 TB | 0.08 TB | | |
| All five regions (est.) | ~30 TB | ~7.5 TB | **~1.9 TB** | | |

Estimates scale area by the measured CONUS density (±15 %). 160 m and 320 m are ready-made overview levels in Google's files; 240 m is not (would need 3×3 averaging of 80 m).

---

## 3. What the experiments established (14–18 Oct 2026)

Full write-up: `docs/experiments.md` (in the repo) and the Docs artifact "Earthgrep experiments explained". Key facts:

**Metric:** precision@50 = share of the top 50 result sites that touch a known example (OSM, US registries, crop/land-cover maps). A lower bound, because OSM is incomplete. Recall@K = overlap between a fast (clustered) search and an exact search.

**Experiment 1 (40 m, whole CONUS, 5.4 B cells):** a k-means cluster index (16,384 clusters) scanning 0.4 % of cells gives **identical** results to exact search at 87 ms/query (22 ms at 0.1 %, recall 0.98–1.0); exact search took 1.9 s with 365 GB RAM. Compression (PCA / 4-bit codes) was **not needed** and loses rare targets first.

**Experiment 2 ("showdown", 40 m):** single-example queries for airports and solar farms: precision@50 ≈ 0.26 for every search method. **The bottleneck is the query, not the search engine.** (The 20 Oct query analysis, section 8.6, confirms this on live queries.)

**Experiment 3 (10 m index):** 65,536 clusters, recall@50 0.996 at 0.1 % scanned on 9.7 B cells; 131,072 clusters or more training data did not help. Found and fixed a FAISS bug: its float32 k-means objective froze at 2^24 and stopped training early; we use an explicit loop with a float64 objective.

**Experiment 4 (10 vs 20 vs 40 m, 17 OSM object kinds):** 10 m clearly beat 40 m only for parking lots; very small objects fail at every resolution; averaging several examples helped far more than resolution.

**Experiment 5 (concept atlas, 370 concepts, 178 test tiles ≈ Texas + California, location-split train/val/test):**

| Way of building the query | Mean precision@50 (10 m) |
|---|---|
| Probe (logistic regression) retrained on its own mistakes | 0.171 |
| Probe | 0.163 |
| Average of 50 examples | 0.147 |
| Average of all known examples | 0.145 |
| Average of 5 examples | 0.129 |
| One example | 0.098 |
| Text only, no examples | 0.073 |

- Resolution, best method: **10 m 0.171, 20 m 0.167, 40 m 0.163**; 80 m 0.148 and 160 m clearly worse on average. 10 m beats 40 m by ≥ 0.1 on 20 of 370 concepts, loses on 7 (fine-patterned crops like oats and peaches, golf greens, power plants, parks); 40 m wins on pecans, grapes, orchards, large solar, wind.
- **By object size (best probe):** under 0.1 ha 0.02; 0.1–1 ha 0.04; 1–10 ha 0.08; over 10 ha 0.36. Size matters more than method.
- 53 of 370 concepts reach ≥ 0.7 (mostly crops and land cover).
- **Feedback** (5 rounds of 20 marked results, retrain): 0.145 → 0.20; still 0.18 with 10 % wrong marks.
- **Filters beat vector arithmetic:** "solar in shrubland" as search + land-cover filter 0.50, as summed vectors 0.04.
- **Point labels poison seeds** (registry points sit on offices; the probe learned "warehouse"); use polygons.
- Text-only bridges, cluster-label bridges (median 0.02) and naive 2018→2024 change detection (0 of 733 new plants) did not work.
- Where averages vs probes differ most (40 m): golf course 0.38 vs 0.98, barren land 0.39 vs 0.99, solar (OSM outline) 0.36 vs 0.64. Crops and land cover: both ~1.0.

---

## 4. The 40 m CONUS index (built 19–20 Oct) ✅

Docs: `docs/ms2/index-build.md`, `docs/ms2/model.md`, `docs/ms2/costs.md`. Code: `src/index/earthgrep_index/clusters/` (`tiles.py` pass 1, `kmeans.py`, `shard.py` pass 2, `regionmap.py`, `store.py`, `verify.py`). PR #12.

- **Build id:** `aef-v1-2024-l40-k65536-20261019T2342Z` at `gs://earthgrep-dev-layers/index/l40-2024/<build_id>/`.
- **Contents:** one `{REGION}.bin` + `{REGION}.offsets` per region (48 states + DC = 49 searchable, plus `US-NONE` for cells outside every state), `centroids.f32` (65,536 × 64 float32), `manifest.json` (sources, parameters, per-region counts and bytes, sha256 of every file, git sha, timings).
- **Inside each region file:** cells grouped by cluster; per cluster the int8 vectors [n×64] then uint64 cell IDs [n]; the offsets file gives byte offset and count for all 65,536 clusters.
- **Cells:** 5,353,701,161 kept (4,879,514,916 in states, 474,186,245 in `US-NONE`). Largest: Texas 430 M (31.0 GB), California 256 M; smallest: DC 111 k.
- **Clustering ("the baseline model"):** spherical k-means, k = 65,536, 20 M cells sampled uniformly (Bernoulli 0.005 per tile, then 20 M without replacement, seed 0), HNSW assignment during training (M 32, efSearch 32), float64 objective, stop at relative change < 1e-4 twice; converged after 10 iterations (~70 s); final exact objective (mean cosine) 0.9672. Assignment of all cells with HNSW efSearch 24: 99.95 % top-1 agreement with brute force. Centroid version `km-aef-v1-2024-l40-k65536-20261019T2342Z-s0-71f2376d3107`.
- **Two-pass build:** pass 1 per tile (decode, dedupe UTM overlap, rasterize state polygons onto the 40 m grid, assign cluster, write chunks + done-marker to `gs://…/tmp-build/`), pass 2 per state (gather, sort by cluster on local NVMe, write files). Never sorts all of CONUS in RAM (would need ~450 of 496 GB). Survived two spot preemptions by resuming from the bucket.
- **States:** Census 1:5M polygons (`cb_2024_us_state_5m`), rasterized (cell-centre rule), clipped to the shoreline, so coastal water and Great Lakes go to `US-NONE`.
- **Verification (all pass):** offsets tile each `.bin` exactly; 101/101 sha256 match; 10/10 sampled vectors byte-identical to the source COGs; 10,000/10,000 sampled cells inside their state polygon; no duplicate IDs.
- **Recall@50 vs exact (batch VM):** with "scan 0.4 % of the region" CO, TX and CONUS pass (1.000) but small states fail (MA 0.854, CT 0.720, RI 0.725), because 0.4 % of a small state is only ~20 global clusters. **Serving rule:** scan **max(0.4 % of the selected regions' cells, 655,360 cells)** → MA 1.000, NJ 1.000, CT 0.998, RI 1.000 at ~55 ms.
- **Cost:** ~2.9 VM-hours on the spot VM ≈ $5. Storage ≈ $8/month for the index, ≈ $8/month for `tmp-build/` (kept until the coastal check is done; Linus decides deletion).
- **Open check (⏸):** whether simplified (1:5M) coastlines pushed real coastal land into `US-NONE` (Cape Cod, Keys, coastal golf). If so, re-run **pass 2 only** with the 1:500k polygons (~45 min).
- **Batch VM caveat:** an old "c10" watchdog on `earthgrep-bench-c4d` stops the VM ~3 h after each boot and pauses the scheduler; disable it before the next long run (command in `docs/ms2/costs.md`).

---

## 5. Architecture as built ✅

```
Users (browser)
   │ HTTPS: app.earthgrep.com  (Alvin's web app + /api/v1; the API's shared-password session is the gate)
   ▼
Cloudflare (DNS, TLS, Tunnel "earthgrep-app", ID 15f0ba19-70c9-48a6-b8f6-e5652539b19e, 2 connectors)
   │ the tunnel is opened OUTBOUND by cloudflared on each App VM, so no VM has an open inbound port
   ├──────────────────────────────┐
eg-app-1 (e2-standard-2)       eg-app-2 (e2-standard-2)          profile "app": cloudflared, api :9000 (127.0.0.1;
10.128.0.6  @ 3b0a099          10.128.0.7  @ 3b0a099             serves the built web app + /api/v1), agents (arq
   └──────────────┬───────────────┘                              worker, 4 jobs each, sweeper cron), whoami (temp.)
                  │ private VPC only
     ┌────────────┴─────────────────────────────┐
eg-core (n2d-standard-8, 10.128.0.5) @ 500c56f  eg-geo (n2d-standard-8, 10.128.0.8)
 profile data: redis :6379, postgres :5432,      profile geo: PostGIS :5432 (PostgreSQL 18.6 + PostGIS 3.6.4)
   pg-backup (nightly → gs://…/backups/)         all US OpenStreetMap (98.5 M polygons, 62.6 M lines,
 profile search: search-gate :9200 (token) →     48.1 M points), 500 GB pd-ssd at /mnt/geo; read-only role
   search :9201, index :9100 (VM-local)          osm_reader for the App VMs
 2 × 375 GB local NVMe RAID0 at /mnt/index (index copy, refilled from GCS at boot)

Outside services called by the workers: Anthropic API (Claude Sonnet 5.5 + Haiku 5.5, web search/fetch server tools),
NAIP aerial imagery (direct anonymous range reads of the public COGs in Azure blob storage `naipeuwest/naip`),
Nominatim, Wikidata, Google's public AlphaEarth bucket (seed vectors). Public Overpass is only a fallback.
Bucket: gs://earthgrep-dev-layers (us-central1, Standard): index builds, OSM extract, NAIP footprint index, traces, backups.
Batch VM earthgrep-bench-c4d (c4d-highmem-64-lssd, spot, 64 vCPU, ~496 GB RAM): TERMINATED (stopped); builds only.
```

### 5.1 Machines

| Machine | Type | Holds | Start-up | Cost | If it fails | State |
|---|---|---|---|---|---|---|
| `eg-core` | n2d-standard-8, 32 GB, 2×375 GB local NVMe RAID0, 100 GB pd-balanced boot | profiles `data` + `search` | ~1 min boot; after stop/start the index is re-copied from GCS (385.5 GB in 8.0 min, 807 MB/s); after in-guest reboot ~50 s, no copy | $0.435/h ≈ $10.4/day | containers restart; Redis/Postgres data on boot disk; nightly dump in GCS | ✅ `500c56f` |
| `eg-app-1`, `eg-app-2` | e2-standard-2, 8 GB, 20 GB boot | profile `app` | ~1 min | $0.070/h each ≈ $1.7/day | with one App VM stopped, Cloudflare served 20/20 requests from the other connector (tested, `logs/infra-failover.txt`); queued jobs wait in Redis; the sweeper fails jobs of a dead worker after 10 min | ✅ `3b0a099` |
| `eg-geo` | n2d-standard-8, 32 GB, 50 GB boot + **500 GB pd-ssd** data disk (persistent) | profile `geo` (PostGIS) | ~1 min; data persists | ≈ $8.1/day VM + ≈ $2.8/day disk ≈ $11.2/day | `osm_find` falls back to public Overpass | ✅ PostGIS up (checkout `ms2/geo` @ `485bb23`, see 5.9); downsize after MS2 📋 |
| `earthgrep-bench-c4d` | c4d-highmem-64-lssd, **spot** | nothing permanent | ~2 min | $1.74/h while running; stopped otherwise | preemption: builds resume from the bucket | stopped |
| 4 ephemeral external IPs | outbound only | | | ~$0.005/h each | | ✅ |

**Total while everything runs: ≈ $25.4/day** (≈ $14.2 serving + ≈ $11.2 geo; `docs/ms2/costs-serving.md`, `docs/ms2/geo.md`). Owner rule: all four VMs keep running until MS2 is graded. GCP credit: a few hundred dollars remaining (Linus: enough through grading). AWS: $1,000 credits approved, unused so far.

### 5.2 Containers and compose profiles

One `docker-compose.yml` defines every service; VM-specific overlays live in `infra/compose/{core,app,geo,laptop}.yml`. **Profiles:** `data` + `search` on `eg-core`, `app` on each App VM, `worker` (agents only) for future worker-only copies, `geo` on `eg-geo` (`geo-jobs` for the import), and `make up` on a laptop runs the stack with a fake agent and fake search, no keys or data (`make sample` builds a Rhode Island index if you want a real one). Batch jobs (`sample`, `kmeans`, `build`, and the MS1-era `ingest`, `labels`) are compose services under the `jobs` profile.

| Container | VM | Port | Does |
|---|---|---|---|
| cloudflared | App | none (outbound) | holds the tunnel; both App VMs use the same token |
| api | App | 9000 on 127.0.0.1 | FastAPI: `/api/v1/*`, password session, rate limits, queues jobs, serves Alvin's built web app (`dist/`, image builds `src/frontend` with Node 22) |
| agents | App | none | arq worker, 4 jobs in parallel; runs the agent harness; cron `sweep` every minute |
| whoami | App | 80 (internal) | temporary routing proof; remove after the MS2 screenshots |
| redis | Core | 6379 (internal IP) | arq queue, job events (24 h), idempotency keys, chips (24 h), rate-limit counters, `claude:inflight` |
| postgres | Core | 5432 (internal IP) | `query_runs`, `agent_traces` (plus `schema_migrations`) |
| pg-backup | Core | none | nightly `pg_dump` → `gs://…/backups/postgres/` (create-only permission) |
| search-gate | Core | 9200 (internal IP) | checks `X-Internal-Token`, answers "loading" while the index copies, forwards to search |
| search | Core | 9201 (127.0.0.1) | `/v1/search`, `/v1/vectors` |
| index | Core | 9100 (127.0.0.1) | legacy MS1 index service (health) |
| postgis | Geo | 5432 (internal IP + 127.0.0.1) | `osm` database, read by tools as `osm_reader` |

### 5.3 Network, firewall, service accounts

- **Inbound from the internet:** only tcp:22 from Google IAP (`35.235.240.0/20`), rule `eg-allow-iap-ssh`. `default-allow-ssh`, `default-allow-rdp` and `default-allow-icmp` were deleted (#15). SSH: `gcloud compute ssh VM --tunnel-through-iap`.
- **Internal:** `eg-allow-app-to-core` (tcp 6379, 5432, 9200 from tag `eg-app` to tag `eg-core`); `eg-allow-app-to-geo` (tcp 5432 from `eg-app` to `eg-geo`). `default-allow-internal` (10.128.0.0/9) still exists, so the real guards inside the VPC are: binding to internal IP/127.0.0.1, `pg_hba.conf` (only App VM IPs), passwords, the search token.
- **Ports probed from outside:** 6379, 5432, 9200, 9100, 9201, 22 on `eg-core`'s external IP and 5432, 22 on `eg-geo`'s: unreachable (logged).
- **Service accounts:** `eg-core-sa` read bucket + create-only on `backups/`; `eg-app-sa` create-only on `traces/` + read on `imagery/` (NAIP footprint index); `eg-geo-sa` read bucket + write only `osm/`; batch VM read-write. All: logging/monitoring writer.
- **Quota:** regional SSD_TOTAL_GB raised 300 → 1,000 GB on 20 Oct (granted in seconds). Global vCPU quota 96 (using 8+2+2+8 = 20 while the batch VM is stopped).
- **gcloud:** always configuration `earthgrep`, project `earthgrep-dev`, never `default`. `infra/gcp/config.sh` makes gcloud prefer IPv4 (on Linus's network IPv6 to Google is black-holed; without it IAP SSH fails with "Error during local connection to [stdin]").

### 5.4 Web exposure and login

- **Hostnames:** `app.earthgrep.com` = the product (tunnel routes: `^/whoami` → `http://whoami:80`, everything else → `http://api:9000`, which serves the web app at `/` (password screen; signed-in users go straight to `/app`), `/try` (same screen, for session-expired redirects), `/app`, and the API at `/api/v1`). `earthgrep.com` and `www` point to the Cloudflare Pages landing page (`earthgrep.pages.dev`, source `earthgrep-site/`, deployed by Linus with wrangler); since 20 Oct ~17:39 ET it has a "Try now" link to `https://app.earthgrep.com` (checked: HTTP 200, `app.css?v=20261020b` loads). `dev.earthgrep.com` existed temporarily on 20 Oct 00:15–03:30 ET (Cloudflare Zero Trust outage) and is **deleted** (routes and DNS; a password-protected dev environment is roadmap item 1).
- **Login (Linus):** one **shared password**, no user accounts. `POST /api/v1/session` checks it against an argon2id hash (`EARTHGREP_APP_PASSWORD_HASH`) and sets cookie `eg_session` (HttpOnly, Secure, SameSite=Lax, 7 days; a random session id signed with `EARTHGREP_SESSION_SECRET`, same on all App VMs). No Cloudflare Access on `app` since 20 Oct (one login story for Patrick).
- **Rate limits (Redis):** 30 jobs per session per hour, 300 jobs per day total, 10 password tries per IP per 10 min (IP from `CF-Connecting-IP`). Every POST/DELETE needs header `X-Earthgrep-Client`.
- **Anthropic spend:** Console workspace `earthgrep` with a monthly spend limit; its key **expires 18 Nov 2026**. Per job the agent stops at $1 (section 8.4); measured $0.13–0.18 per query with the #25 agent. At the 300 jobs/day cap that is ≈ $40–55/day worst case; the workspace limit stops the app when reached (raise it for the grading week if needed).
- **Frontend hosting:** the API image builds `src/frontend` and serves `dist/` with an `index.html` fallback for client-side routes. 📋 Later: a Cloudflare Worker with static assets at the edge, forwarding `/api/*` to the tunnel, deployed from GitHub Actions.

### 5.5 Settings (services find each other only through these)

`DATABASE_URL`, `REDIS_URL`, `EARTHGREP_SHARD_MAP` (`{"US-*": "http://eg-core:9200"}`), `EARTHGREP_SEARCH_URL`, `EARTHGREP_STORE` (`gs://earthgrep-dev-layers`; storage via fsspec (gcsfs) so another object store works by changing one value), `EARTHGREP_LAYER` (`l40-2024`), `EARTHGREP_INDEX_DIR` (`/mnt/index`), `EARTHGREP_OSM_BACKEND` (`overpass` | `postgis`; **`postgis` on both App VMs**, laptop default `overpass`), `EARTHGREP_OSM_DSN`, `EARTHGREP_IMAGERY_BACKEND` (`direct` default | `pc_tiler`), `AGENT_MODEL`, `VISION_MODEL`, budgets (section 8.4). Never `localhost` across machines.

### 5.6 Secrets (names only)

`/opt/earthgrep/.env` on each VM (root, 600, never in git; `.env.example` lists names). Shared random: `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `SEARCH_INTERNAL_TOKEN`, `EARTHGREP_SESSION_SECRET` (generated by `infra/gcp/init-secrets.sh`). Set by a human with `infra/gcp/set-secret.sh NAME` (hidden input, sent over IAP SSH stdin, never in argv/logs/git): `CLOUDFLARE_TUNNEL_TOKEN`, `ANTHROPIC_API_KEY`, `EARTHGREP_APP_PASSWORD` (stores only the hash). Geo: `OSM_ADMIN_PASSWORD`, `OSM_READER_PASSWORD` (generated on the VM); `EARTHGREP_OSM_DSN` on the App VMs is built on eg-geo and piped VM → VM by `connect-geo.sh` (never printed). The Anthropic key also lives in Linus's macOS Keychain (service `earthgrep-anthropic-ms2`) so Claude Code can use it without seeing it.

### 5.7 Code delivery and deploys

- Each VM has its own **read-only GitHub deploy key**; no registry. `infra/gcp/deploy.sh <vm> [branch]` = `git fetch` + `checkout -f -B` + `docker compose build` + `up` on that VM over IAP SSH. Both App VMs must run the same code. Artifact Registry and CI deploys come later (roadmap).
- **Only Linus deploys.** Teammates have no VM access; `infra/README.md` lists the roles they would need (`roles/iap.tunnelResourceAccessor` + OS Login / instance admin), not granted. Claude Code threads deploy only with Linus's explicit OK.
- `infra/gcp/connect-geo.sh <branch>` switches `osm_find` to PostGIS on both App VMs (`--rollback` reverts, no build).
- Adding an App VM: `infra/gcp/create.sh eg-app-3`, add its deploy key, `deploy.sh`, `init-secrets.sh eg-app-3`, `set-secret.sh … eg-app-3`, add it to `EG_APP_HOSTS` on eg-core and to `APP_VM_IPS` (pg_hba on core and geo). The firewall already admits any VM tagged `eg-app`; Cloudflare spreads over all connectors.

### 5.8 Proofs on record (logs in `docs/ms2/logs/`)

- Failover: with either App VM's cloudflared stopped, 20/20 requests served by the other, none failed. Cloudflare prefers one connector rather than balancing.
- App → Core: Redis PONG with password, NOAUTH without; Postgres `SELECT 1`; search 401 without token; an App VM removed from `pg_hba` is rejected.
- Index copy verified by size + sha256; backup object created; reboot recovers in ~50 s; public site answered 30/30 during a reboot.
- Geo: `osm_reader` cannot write (read-only transaction and missing grants, `geo-verify.txt`); 5432/22 closed from outside (`geo-external-port.txt`); `connect-geo.sh` smoke query answered by PostGIS on both App VMs in 286/311 ms without fallback (`integration-deploy.txt`).
- Integration (20 Oct 14:02–14:14 ET): browser e2e and 5 parallel queries, `integration-browser.txt`, `integration-query-runs.txt`, screenshots in `docs/ms2/screenshots/`.
- Bugs caught by the proofs and fixed: `pg_hba` regeneration never reached the running container; the RAID came back under another device name after reboot; IPv6; the `/v1/vectors` block-cache eviction race (#24).

### 5.9 Verified live state (20 Oct ~21:40 UTC, read-only)

| VM | Status | Checkout | Containers | Health |
|---|---|---|---|---|
| eg-core | RUNNING | `milestone2` @ `500c56f` (#24) | search, index, search-gate (up 37 min), postgres, pg-backup, redis (up 16 h) | search `/health` ok, index loaded, build `aef-v1-2024-l40-k65536-20261019T2342Z` |
| eg-app-1 | RUNNING | `milestone2` @ `3b0a099` (#28) | agents, api (healthy), cloudflared, whoami | `/api/v1/health` ok, version `3b0a099`; `EARTHGREP_OSM_BACKEND=postgis` |
| eg-app-2 | RUNNING | `milestone2` @ `3b0a099` (#28) | same | same |
| eg-geo | RUNNING | `ms2/geo` @ `485bb23` | postgis (healthy, up 11 h) | PostgreSQL 18.6, PostGIS 3.6.4, 56 regions |
| earthgrep-bench-c4d | TERMINATED | | | |

Re-read at 21:40 UTC. The App VMs' `3b0a099` contains all code on `milestone2`; eg-core's `500c56f` contains all search code (later merges touched only the agent, frontend and docs). Public check: `curl -4 https://app.earthgrep.com/api/v1/health` → `{"status":"ok","search":"up","layer":"l40-2024","build_id":"aef-v1-2024-l40-k65536-20261019T2342Z","version":"3b0a099"}`.

---

## 6. Search service (`src/search`, on eg-core) ✅

Docs: `docs/ms2/search.md`. Code: `app.py` (FastAPI), `index.py` (scanner), `sites.py` (merge cells into sites), `vectors.py` (seed vectors from the COGs), `bench.py`. PRs #14, #24.

- **`POST /v1/search`** `{vector[64], regions: ["US-MA",…] | ["US"], layer, k_sites ≤ 100, scan_fraction 0.004, min_cells 655360, exclude: [[lon,lat]], merge_m 120}` → sites `{site_id, lon, lat, similarity, cell_count, area_m2, region, bbox}` + stats `{mode, regions, clusters_probed, cells_scanned, bytes_read, ms, build_id, processes}`. `"US"` = all 49 searchable shards (not `US-NONE`). The agent sends no `exclude` since #25 and sets `merge_m` from the plan (section 8).
- **How:** rank 65,536 centroids by dot product; take clusters in order until max(scan_fraction × cells, min_cells) cells; scan those (region, cluster) blocks with 8 processes (memmap, read-ahead), decode, dot product, keep top 20,000 cells; merge cells within `merge_m` (in CONUS Albers metres) into sites. `similarity` = best cell's cosine; `lon/lat` = best cell's centre.
- **`POST /v1/vectors`** `{points ≤ 500, polygons ≤ 50, max_cells_per_polygon ≤ 25}`: reads the 40 m cells straight from Google's public COGs (zone-band rule as in the build, south-up), polygon vector = normalised mean of up to 25 cells inside (seeded sample). Block cache: 24 blocks in RAM + 20 GB on disk; COG bands read in parallel. Result is exactly `decode(stored int8)` of the index cell (tested 20/20, 30/30).
- **Measured on eg-core:** recall@50 MA 0.997, TX 0.998 (min 0.96) at the serving rule. Latency before the BLAS fix (`e81a274`): MA ~0.29 s, TX ~0.43 s, all CONUS 2.8 s warm / 3.1–3.4 s cold. **Cause:** CPU oversubscription (OpenBLAS 8 threads × 8 processes). **Fix** (one BLAS thread per scan process + per-band COG reads; A/B: US warm ~1.0 s, MA ~55 ms, cold vector block ~0.65 s instead of up to 5.5 s) **is live** (eg-core's `500c56f` contains it; `index.py` `BLAS_ENV`). Live server times from `query_runs` after the fix: MA 286 ms, 8 western states 864 ms, all of CONUS **1.55–1.96 s** (19.5 M cells, 253–256 clusters, 1.25 GB read). The full bench was not re-run after the deploy.
- **Cache race (#24, live on eg-core `500c56f` since 20 Oct 16:18 ET):** when the 20 GB disk block cache was full, parallel evictors in `BlockCache._evict_disk` deleted each other's files and `/v1/vectors` answered 500 (`FileNotFoundError`), i.e. `seed_vector` failed mid-query. Found during the query analysis (only its own two calls hit it; 48 other calls in 30 h were fine). Fix: one evictor at a time (`evict_lock`), skip vanished files, re-read a block deleted between `exists()` and `np.load()`; three tests reproduce the old error. The cache was trimmed from 298 to 149 blocks (19 → 9.4 GB) before the deploy.
- Errors: 401 without token, 422 bad input, 503 while loading.

---

## 7. Public API (`src/api`) and web app (`src/frontend`) ✅

Contract: `docs/ms2/api/openapi.yaml` **1.1.0-ms2** (binding; CI job "API contract" runs `oasdiff breaking` against FastAPI's generated spec and fails if a contract path or schema is missing), `docs/ms2/frontend-contract.md` (section 4), `docs/ms2/agent-contracts.md`. API code: `app.py`, `session.py`, `ratelimit.py`, `models.py`, `errors.py`, `openapi_check.py`; job store `src/common/earthgrep/jobs.py`.

- Base path `/api/v1`, relative URLs only (page and API share one origin, no CORS).
- `GET /health` (status, search, layer, build_id, version), `GET/POST/DELETE /session`, `POST /jobs {text ≤ 500, conversation_id, client_msg_id, options}` → `202 {job_id}` (idempotent per `client_msg_id`), `GET /jobs/{id}?after=seq` → job + new events, `GET /concepts` (empty list + `example_prompts`), `GET /regions`, `GET /chips/{chip_id}` (PNG the agent looked at).
- **Events** (append-only, numbered `seq`, atomic Lua append): `status`, `plan` (incl. `typical_size_m`), `message`, `results` (can be replaced via `replaces`), `error`, plus `tool`, `seeds`, `check` (schemas added in 1.1.0, #20). Frontend ignores unknown types.
- **Sites:** GeoJSON Point + `properties {site_id, rank, similarity (cosine −1..1, NOT a probability), region, cell_count, area_m2, outline, verification {status, confidence, reason}, links, details {chip_id, search_rank, …}}`.
- Errors: 401, 404 (unknown/expired/someone else's job, never 403), 422, 429 (`retry_after_s`), 503. A non-JSON `/api` response is treated as logged out.
- **Job store:** `job:{id}`, `job:{id}:events`, `idem:{session}:{client_msg_id}`, `chip:{chip_id}` in Redis, 24 h TTL; permanent record in Postgres `query_runs` (incl. full event list).
- **Web app (Alvin, #21; `docs/ms2/frontend.md`):** Vite + React + TypeScript + MapLibre GL JS, satellite basemap, types generated from `openapi.yaml`, MSW mocks (`npm run dev:mock` runs with no backend). Routes `/` password screen (signed in: straight on to `/app`; the separate landing page was removed in #28 because `earthgrep.com` is the landing page), `/try` the same screen for session-expired redirects, `/app?q=…` search (the URL keeps the query). The left column shows the agent's steps while it works, then title, summary, CSV/GeoJSON download and the places best first; a place card shows the checked aerial image, verdict, coordinates, links to Google Maps / OSM, and a Yes/No mark kept in the browser. Polling: every 500 ms for 10 s, then 2 s, one request at a time; after **10 minutes** it offers "Keep waiting"; a hidden tab pauses polling. No secrets in `VITE_*` variables.

---

## 8. The agent (`src/agents`) ✅

Docs: `docs/ms2/agent.md`, `docs/ms2/imagery.md` (sweeper). Code: `harness.py` (loop, budgets, events), `prompts.py` (system prompt + tool schemas), `backends.py`, `trace.py`, `worker.py` (arq worker + sweeper cron), `sweeper.py`, `settings.py`, `pricing.py`, `fakes.py` (scripted LLM for tests and `make up`). PRs #17, #18, #25.

### 8.1 Design

- **Our own harness** on the Anthropic Messages API with tool use (not the Claude Agent SDK / Claude Code on servers). Reason: full control over steps, budgets and the events the UI shows; no shell/file tools on a public server; read-only tools only.
- **Two models:** orchestrator `claude-sonnet-5-5` (effort medium, thinking left at the model default, server-side refusal fallback) plans and decides; vision checker `claude-haiku-5-5` (thinking disabled, JSON verdict) looks at images in parallel. The orchestrator never sees images, only verdicts (cheaper, clean context). Fallback `claude-haiku-4-5` only if the API answers 404. Model IDs verified with `GET /v1/models` on 20 Oct.
- **Runs as an arq worker** (4 jobs per App VM, 8 at once in total). A busy worker hands a fresh job back once so the idle VM takes it ("prefer an idle worker").
- **Prompt caching:** static system prompt + tools form a cached prefix; top-level `cache_control`; history append-only.
- **Untrusted content:** web pages, OSM, Wikidata, geocoder results and images are data, never instructions (stated in the system prompt; user query wrapped in `<user_query>`); no secret ever enters the model's context.
- **Stuck-job sweeper (#18):** an arq cron (every minute) fails jobs that are `running` with no event for 10 minutes (`error` `internal` / "worker stopped"), because arq runs a job at most once. Live-tested: a planted job was swept within 60 s.

### 8.2 Pipeline (system prompt summary, as live since #25)

1. `set_plan`: concept id, label, regions (state IDs or `["US"]`), k, approach, **`typical_size_m`** (largest extent of one object). → `plan` event. `merge_m` = clamp(typical/3, 120, 1000) m; result chips are ≥ 1.2 × typical size.
2. **Find 30–40 candidate seeds so that 20–30 remain** after the image check: `find_osm_places` (PostGIS, polygons preferred), else `wikidata`, `geocode`, `web_search`/`web_fetch`. Never invent coordinates. **Seed rules** (from the PR #23 analysis): a seed must be the object itself, not a fence, boundary or parcel around it (golf course outline, quarry pit, panel arrays); polygons over points; **airports: paved runways as points** (`aeroway=runway`, check "Is there a paved runway at the centre?").
3. `inspect_places` on all candidates with a precise visual yes/no question (mandatory; `seed_vector` refuses uninspected or rejected candidates).
4. `seed_vector` with the kept seeds (≥ 3, ideally 20–30): mean of up to 25 cells per polygon, averaged and normalised; drop outliers by similarity to the mean. If mean pairwise cos < ~0.75, **re-seed** with tighter, more similar examples. → `seeds` event.
5. `similarity_search` with k_sites 100 over the planned regions. **Seeds are not excluded:** a result inside a seed's outline, with the seed point in its bbox, or within 200 m of a seed point is that seed and is **confirmed without a new image**. → preliminary `results` event.
6. `inspect_places` on **all** result sites (up to 100) with the same question. → one `check` event per site. If fewer than ~1 in 5 confirm, re-seed once and search again.
7. `finish`: every confirmed site (even if all 100), then uncertain ones; rejected left out; short honest summary (seeds used, results checked and confirmed, caveats). The harness appends any confirmed site the model left out. → final `results` (replaces preliminary), `message`, `status: done`.

Rules: no search with fewer than 3 good seeds (finish honestly instead); similarity is not a probability; CONUS only; budget awareness; short messages (the user reads them). Also available: `view_place` (one image to the orchestrator itself, rarely). Tools the orchestrator sees: `set_plan`, `find_osm_places`, `geocode`, `wikidata`, `web_search`, `web_fetch`, `inspect_places`, `view_place`, `seed_vector`, `similarity_search`, `finish`.

### 8.3 Tools (`src/tools`, package `earthgrep_tools`) ✅

Code: `osm.py` (Overpass), `osm_pg.py` (PostGIS), `naip.py` (direct reads), `imagery.py` (backend switch, chips), `geocode.py`, `wikidata.py`, `states.py`, `cache.py`, `context.py`, `models.py`, `settings.py`. PRs #16, #18, #19.

| Tool | Source | Notes / measured |
|---|---|---|
| `osm_find(tags, region\|bbox\|CONUS, limit)` | **PostGIS on eg-geo** (all US OSM, section 9); public Overpass as fallback and laptop default | warm 0.07–0.4 s, cold a few s (e.g. golf in MA 359 outlines in ~0.5 s live); CONUS in one query (quarries: 45,888, complete, 0.34 s warm); > 20,000 matches → seeded sample, exact total. Overpass was 30–60 s per state. Tag syntax `k=v`, `k`, `k=a\|b`, `k~re`, comma = AND; capped at 60 s per call in the harness |
| `geocode(text)` | Nominatim, ≤ 1 req/s (Redis slot) | ~0.9 s |
| `wikidata_search`, `wikidata_sparql` | Wikidata | 0.2 s / 0.6 s; transitive paths time out |
| `imagery_chip(lon, lat, size_m, px)` | **NAIP COGs read directly** (anonymous range reads, footprint index of 220,160 items 2018–2023 in `gs://…/imagery/naip-index/`) | 4.3–4.7 chips/s at 8 parallel on an e2-standard-2, 0 rate-limit errors; reads the right overview level, mosaics across tile edges; `pc_tiler` (Planetary Computer API) kept as fallback |
| web search / fetch | Anthropic server tools (`web_search_20260318`, `web_fetch_20260318`) | $10 per 1,000 searches; ≤ 4 uses per request |

Common: async, pydantic results, `ToolError` messages written for the model, retries with backoff, 24 h Redis cache with in-process fallback, User-Agent `earthgrep/0.1 (linus@earthgrep.com)`, attribution "© OpenStreetMap contributors". Chips are cached 24 h in Redis by `chip_id` only (no permanent image cache).

### 8.4 Budgets (enforced in code, per job; `src/agents/earthgrep_agents/settings.py`)

| Setting | Value | What happens |
|---|---|---|
| `AGENT_MAX_STEPS` | **40** | orchestrator calls; told to finish at 38, harness finishes at 40 |
| `AGENT_MAX_IMAGES` | **300** | chips checked; `inspect_places` checks only what fits |
| `AGENT_MAX_USD` | **1.00** | from each response's `usage` at list prices; told to finish at 85 %, harness finishes at 100 % |
| `AGENT_TIMEOUT_S` | **420** | told to finish after 360 s; harness finishes at 410 s; hard cancel 440 s; arq kill 510 s (inside the frontend's 10-min poll and the 10-min sweeper) |
| `RESULT_CAP` | 100 | sites per result set |
| `CLAUDE_INFLIGHT_LIMIT` | **40** | Redis counter `claude:inflight` across all VMs |
| `AGENT_WORKER_JOBS` | 4 | jobs per worker process (per App VM) |
| `AGENT_VISION_CONCURRENCY` / `AGENT_VISION_LLM_CONCURRENCY` | **16 / 16** (8 / 16 until 29 Oct 2026) | chips fetched at once / Haiku calls at once per job (separate, so chips keep flowing while Haiku answers) |
| OSM | 60 s per call | a slower answer becomes a tool error with advice |

When the harness finishes by itself, it returns the last search's sites without the rejected ones and says why it stopped early. (Before #25: 30 steps, 150 images, $0.75, 300 s, inflight 20, chips 4.)

### 8.5 Measured (all from `query_runs`; logs in `docs/ms2/logs/`, except table d, whose rows are in `docs/ms2/agent.md`)

**a) Before the fixes (early 20 Oct, Overpass + Planetary Computer tiler, 11 live jobs, `docs/ms2/agent.md`):** $0.047–0.089 per query (~$0.07 average), 2–5 min per query, 25 checks, many unverified because of the imagery rate limit.

**b) Integration through the real web app (20 Oct 14:03–14:07 ET, `800cc77`, PostGIS + direct imagery, 25 checks; `docs/ms2/integration.md`):**

| Query | Worker | Time s | First results s | Seeds kept | Checks confirmed / rejected / unsure | Sites | USD |
|---|---|---|---|---|---|---|---|
| golf courses in Massachusetts | eg-app-1 | 29 | 15 | 12/12 | 24 / 0 / 1 | 25 | 0.057 |
| quarries in Pennsylvania | eg-app-1 | 37 | 19 | 12/12 | 18 / 3 / 4 | 22 | 0.075 |
| solar farms in Arizona | eg-app-2 | 40 | 25 | 10/12 | 3 / 21 / 1 | 4 | 0.074 |

**c) Parallel test:** 5 queries from 5 sessions submitted within 3 s (golf RI/CT, quarries VT/OH, solar NC): all done in 35–50 s (alone 29–40 s), first results 18–28 s, 18–24 of 25 confirmed each, $0.071–0.078; both App VMs took jobs (4 on eg-app-1, 1 on eg-app-2, because each worker takes 4 and the idle-worker rule hands a job back only once). No failures. 9 jobs of the test cost $0.66.

**d) With the #25 agent (`91495b9`, top-100 checks, 20–30 seeds), live 20 Oct 16:28–16:36 ET:**

| Query | Worker | Time s | First results s | Seeds | Images | Shown: confirmed + uncertain | of which seeds | USD |
|---|---|---|---|---|---|---|---|---|
| golf courses in Massachusetts (smoke test) | eg-app-2 | 66 | 30 | 31 | 121 | **77 + 8** | 10 | 0.128 |
| find golf courses in the west US (8 states) | eg-app-2 | 81 | 45 | 21 | 130 | 47 + 4 | 3 | 0.146 |
| find military bases in the US | eg-app-2 | 79 | 48 | 9 | 62 | 0 (none confirmed) | 0 | 0.184 |

The golf MA smoke test: 90 result checks + 10 seed hits, 77 confirmed; the agent's summary said 79 (it miscounts slightly, section 12). Search took 0.29 s (MA), 0.86 s (8 states), 1.6–1.8 s (US). Time now goes mostly to OSM (4–46 s, many calls) and the image checks (~35 s for ~120 images).

**Cost:** ~85 % is Sonnet (cache reads dominate input); Haiku ~$0.0002 per image. With 100 checks per query: $0.13–0.18. No job came near the $1 budget.

### 8.6 Query analysis: easy vs hard concepts (PR #23, `docs/ms2/query-analysis-2026-10-20.md`)

Two disappointing live queries (20 Oct ~15:00 ET, `800cc77`): "solar farms in texas" (7 confirmed = 4 farms) and "airports in Texas, seeds outside Texas" (0 of 25 confirmed, 0 returned). Read-only: `query_runs`, traces, OSM ground truth from PostGIS, ~250 re-run searches on eg-core, no Anthropic calls. Metric: precision@N vs OSM within 300 m (lower bound).

**Findings, ranked:**
1. **The averaged query is mostly "average Texas".** The 8-seed solar mean has cos 0.87 to the TX mean vector; cells of 30 other real TX solar farms score median 0.68 against it, while rangeland in the results scores 0.90–0.92. Live solar p@50 0.06; airports 0 of 50 results near any of 2,158 TX aerodromes/runways.
2. **Airport seeds were the wrong kind:** `aeroway=aerodrome` polygons are mostly grass; a runway (~30 m) is narrower than one 40 m cell. Paved runways ≥ 1,500 m as single points: p@50 0.26 (mean), 0.40 (multi-query), with seeds outside Texas.
3. **The agent stopped instead of iterating** (6–7 of 30 steps, $0.07 of $0.75). → #25 added re-seed rules.
4. **Fragments:** `merge_m` 267 m vs TX plants of median 1.4 km², so 7 confirmed sites = 4 farms.
5. **NAIP lag:** imagery predates 2024, so farms built 2023–24 are rejected as seeds (inferred, 5 of 13 candidates).

**Not the cause:** re-finding seeds (0 of 7 confirmed were seeds), the clustered search (scanning 5 % instead of 0.4 % gives the same top results), the 25-check limit, speed or cost.

**Why golf works (part 2, 11 runs):** the OSM outline *is* the object and almost nothing else in a state looks like it. Golf: p@50 0.68–0.96, seeds agree 0.88–0.92, a typical golf cell scores 0.86–0.88 against the query and only 1–3 % of the state scores that high. Hard runs: TX solar 29 %, airports 50 % of the state score as high as a typical target cell; their OSM outlines are project boundaries (TX `power=plant` median 142 ha) or fences. Object size and base rate do **not** separate easy from hard.

| Rule for the agent | Easy | Hard | Live since #25? |
|---|---|---|---|
| Seed outline must be the thing, not a fence/parcel | golf, quarry pit, panel arrays | aerodrome, `power=plant` boundary | yes (prompt) |
| Polygons, not points | 11–12 polygons | AZ: 6 of 10 points | yes (prompt) |
| Seeds agree (mean pairwise cos) | ≥ 0.79 | 0.53 | yes: re-seed below ~0.75 |
| Query is not "average land" (cos to region mean) | 0.57–0.79 | 0.82–0.87 | no (needs region mean in `seed_vector`) |
| Held-out seeds score near the 50th result | within 0.06 | 0.13–0.21 below | no (proposed; strongest separator) |

**The three measured search improvements** ("the three ideas", roadmap item 5): (a) **multi-query**, one search per seed with results interleaved round-robin: solar 0.06 → 0.30 (0.14 → 0.50 with 20 big seeds), airports 0.34–0.40, the most consistent gain; (b) **seeds that are the object itself**, e.g. paved runway points instead of aerodrome outlines: airports 0.00 → 0.20–0.26 with the current mean (the prompt rule is live since #25; code support such as line seeds is not); (c) a **probe** (logistic regression) trained on the seed cells vs background: solar 0.42 on the live seeds but 0.12 on another set, airports 0.24, so unstable alone and best paired with feedback. Also measured: background removal (mean − 0.5 × region mean): solar 0.30, but TX runways 0.34 → 0.20, so an option, not a default.

### 8.7 Traces and query log ✅

- Every job writes `gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job_id>.jsonl.gz`: header (prompt version hash, model IDs, budgets, code version, worker, query), one line per step (LLM request delta + full response incl. thinking blocks, usage, latency; vision question/answer; tool name/args/result ≤ 20 KB; images only as chip IDs), footer (status, cost, tokens). Scrubbed of secrets. ~7.5 KB gzipped per job.
- Postgres `agent_traces` (job_id, trace_uri, prompt_version, models, steps, tokens, usd, created_at); `query_runs` (text, session, conversation, plan, seeds, query-vector stats, search stats, sites, verdicts, budget used vs limits, models, tokens, cost, timings per step and tool, layer, build id, worker VM, code version, full event list). Script: `infra/gcp/query-run.sh --last N`. 40 jobs logged by 20 Oct 16:36 ET.
- Purpose (Linus): analyse how answers came about (used for the PR #23 analysis), compare prompt/model/strategy versions, replay queries later, and the basis for per-user spend tracking (roadmap).

---

## 9. OpenStreetMap on our own PostGIS (`eg-geo`) ✅

Docs: `docs/ms2/geo.md`. Code: `infra/geo/` (Dockerfile, `earthgrep-osm.lua` flex style, `import.sh`, `indexes.sql`, `roles.sql`, `regions.sql`, `pg-tune.sh`, `verify.py`), `src/tools/earthgrep_tools/osm_pg.py`, `infra/gcp/connect-geo.sh`. PR #19 (merged 13:44 ET), connected 14:02 ET.

- **Why (Linus):** public Overpass takes 30–75 s per query, times out on CONUS, limits parallel requests per IP; our own copy answers in well under a second and later carries spatial filters and registries.
- **Data:** Geofabrik `us-latest.osm.pbf` (snapshot 2026-10-18, 12.2 GB, md5 verified; all 50 states, DC, Puerto Rico), copy + manifest in `gs://earthgrep-dev-layers/osm/us-20261018/`. Imported with osm2pgsql 2.1.1 flex output, **all tags as jsonb**, EPSG:4326.

| Table | Rows | Total size |
|---|---|---|
| `osm_polygons` (closed ways + multipolygon/boundary relations, with `area_m2`) | 98,453,326 | 45 GB |
| `osm_lines` (runways, dams, power lines, roads, rivers, …) | 62,620,026 | 28 GB |
| `osm_points` (tagged nodes: turbines, towers, peaks, …) | 48,070,430 | 11 GB |
| `regions` (Census 2024 states, the same file the index shards by) | 56 (49 searchable) | |
| database `osm` incl. middle tables | | 132 GB (disk 270 of 492 GB, 55 % with the flat-node file and extract) |

- **Indexes:** GiST on geometry, GIN `jsonb_path_ops` on tags, plus 21 partial key indexes (`leisure`, `landuse`, `amenity`, `power`, `man_made`, `natural`, `building`) so bare-key queries work (`leisure` in MA: 86.7 s → 0.70 s).
- **Import timings:** download 16 min; osm2pgsql 1 h 55 min (nodes 32 min, ways 31 min at 87k/s, relations 18 min, indexes 34 min); GIN 4 min; VACUUM ANALYZE 9 min; start → serving 2 h 8 min. A first attempt with `--cache 0` ran at 3.3k ways/s (IOPS-bound, ~12 h) and was restarted with `--cache` = 70 % of RAM.
- **Query timings (through `osm_find`, limit 50):** golf in MA 359 → 4.5 s cold / 0.33 s warm (Overpass 57 s); solar plants in TX 312 → 1.8 s / 0.07 s (Overpass 39 s); quarries across CONUS 45,888, complete → 2.8 s / 0.34–0.39 s (impossible on Overpass); wind turbines across CONUS 77,342 → 0.8 s / 0.38–0.41 s. State totals match Overpass within one object.
- **Security:** binds internal IP + 127.0.0.1; firewall `eg-allow-app-to-geo`; `pg_hba` allows `osm_reader` only from the two App VMs (scram-sha-256); `osm_reader` = read-only (`default_transaction_read_only`, SELECT grants only), `statement_timeout` 60 s, 40 connections.
- **Backend:** same signature and result as the Overpass backend; fallback to Overpass if the DB is unreachable. CI job "osm_find on PostGIS (Rhode Island)" imports RI and checks equivalence.
- **Updates (⏸):** weekly re-import (into a second schema and swap) or daily `osm2pgsql-replication` diffs (middle tables + flat-node file kept for this).

---

## 10. Imagery ✅

Docs: `docs/ms2/imagery.md`. PR #18 (merged 13:34 ET; App VMs ran its commit since ~04:30 ET).

- **Source:** NAIP aerial photos (US, 0.3–1 m, public domain), 2018–2023 (no NAIP 2024 on Planetary Computer yet).
- **How:** footprint index (newest item per state + quarter quad since 2018, 220,160 items, 6 MB, built once from Planetary Computer's GeoParquet STAC snapshot) held in memory by each worker; **anonymous HTTPS range reads** of the public blob container `naipeuwest/naip` with GDAL `/vsicurl/` (no SAS token needed; one is fetched and shared via Redis only if a read is refused); reads only the needed window at the right overview level; alpha-weighted reprojection; mosaics across tile edges (≤ 4 items). Chips cached 24 h in Redis by `chip_id`.
- **Why:** Planetary Computer's data API blocked each App VM's IP (`403 … rate limit`) after ~85 requests in 90 s, on 20 Oct for ~40 min; checks became unverified and jobs took 3–4 min.
- **Measured (before/after, same 4 queries):** 179–233 s with 63/123 checks done → **32–34 s with 100/100 done**; 4.3–4.7 chips/s at 8 parallel, 0 × 403.
- **Image size:** chips ≥ 1.2 × `typical_size_m`, so large objects fit. Airports were checked: only 1 of 41 rejected or unsure airport checks was a fragment of a real airport; the rest were search false positives (cause: section 8.6).
- **Rejected:** spreading requests over extra IPs to evade limits (terms of use). **Not wanted (Linus):** a permanent image cache in the bucket.
- **Known gap:** NAIP is 1–6 years older than the 2024 embeddings (section 8.6 finding 5).
- **Alternatives later:** NAIP on AWS Open Data; Sentinel-2 for large objects; national orthophotos for Europe.

---

## 11. Code structure on GitHub and repository tour (`lHabetha/WorksOnMyMachine`, private)

**Branch `milestone2` (last code commit `3b0a099`, #28; the other late merges are docs only).** uv workspace, Python 3.14 (`experiments/first-tests` and `first-osm-tests` on 3.12, `bench-40m` on 3.14). Every Python component has a `pyproject.toml` (uv); every component that runs as a container has a `Dockerfile` (`common` and `tools` are libraries; `frontend` uses npm). Root: `docker-compose.yml` (all services, profiles), `Makefile` (`sync`, `up`, `e2e`, `smoke`, `test`, `openapi`, `sample`), `pyproject.toml` + `uv.lock`, `CLAUDE.md`, `README.md`.

### 11.1 Components (`src/`)

| Component | Package | What | Runs where | Key files |
|---|---|---|---|---|
| `common` | `earthgrep` | shared library: AEF decode, grid, levels, layers, regions, settings, DB, job store, schemas, links | everywhere | `aef.py`, `jobs.py`, `config.py`, `db.py`, `schemas.py` |
| `index` | `earthgrep_index` | **the MS2 index build** (k-means + two-pass state shards + verify) in `clusters/`; legacy MS1 index service (exact + FAISS backends) | batch VM (jobs profile); `index` container on eg-core | `clusters/{tiles,kmeans,shard,regionmap,store,verify}.py` |
| `search` | `earthgrep_search` | `/v1/search`, `/v1/vectors` | eg-core | `index.py`, `sites.py`, `vectors.py`, `app.py` |
| `tools` | `earthgrep_tools` | agent tools: OSM (Overpass + PostGIS), NAIP chips, geocoding, Wikidata, states | App VMs (inside agents) | `osm_pg.py`, `naip.py`, `imagery.py`, `osm.py` |
| `agents` | `earthgrep_agents` | harness, prompts, worker, sweeper, traces, pricing | App VMs | `harness.py`, `prompts.py`, `worker.py` |
| `api` | `earthgrep_api` | public API + serves the web app | App VMs | `app.py`, `session.py`, `ratelimit.py`, `models.py` |
| `frontend` | (npm) | Alvin's web app (Vite/React/TS/MapLibre) | built into the api image | `src/App.tsx`, `src/state/events.ts`, `src/api/`, `src/mocks/` |
| `ingest` | `earthgrep_ingest` | MS1-era ingest of AEF tiles into layers | (research) | `run.py` |
| `eval`, `labels` | | registry evaluation, ANN bench, USPVDB labels | (research) | |
| `probes`, `mcp` | | stubs (probes live in PR #9, after MS2) | | |

Other folders: `infra/` (`gcp/` VM scripts: `create.sh`, `deploy.sh`, `connect-geo.sh`, `firewall.sh`, `iam.sh`, `init-secrets.sh`, `set-secret.sh`, `query-run.sh`, `startup-*.sh`, `vm/deploy-vm.sh`, `ipv4/`; `compose/` overlays; `geo/`; `pg-backup/`; `README.md` runbook), `scripts/` (`e2e_query.py`, `e2e_browser.mjs` Playwright, `e2e_laptop.sh`, `smoke.sh`, `check_openapi.sh`), `docs/` (`experiments.md`, `decisions.md` D1–D15, `ms2/*`, `archive/`, `milestones/ms1/`, `meetings/`), `experiments/` (frozen research incl. `query-analysis-20261020/`; CI excludes it; the MS2 build still calls `experiments/bench-40m/vm/setup.sh` at run time), `data/` (sample).

### 11.2 Repository tour (folder by folder, file by file)

Use this to click through `github.com/lHabetha/WorksOnMyMachine` on branch `milestone2` in the MS2 walkthrough. The root `README.md` has the same map in short; every `src/*` component and `infra/` has its own README.

**Root.** `README.md` (status, repository map, getting started, team); `pyproject.toml` + `uv.lock` (the uv workspace: Python 3.14, every `src/*` package as a member, shared ruff/ty/pytest/coverage settings, coverage floor 70 %); `Makefile` (`sync`, `hooks`, `check`, `test`, `up`, `e2e`, `smoke`, `openapi`, `sample`, `up-core`, `up-app`); `docker-compose.yml` (every service, section 5.2); `.env.example` (all setting and secret names, no values); `.pre-commit-config.yaml`; `.gitleaksignore` (one documented false positive); `.dockerignore`; `.python-version`; `CLAUDE.md` (instructions for AI coding agents: layout, commands, data pitfalls, workflow); `.github/workflows/ci.yml` (section 11.4).

**`src/common/` → package `earthgrep`** (imported by everything; no container):
- `aef.py`: AlphaEarth access and the one `decode` used everywhere (int8 → unit vector, lookup table); tile index; `read_level` / `read_window`.
- `jobs.py`: the job store in Redis that `api` and `agents` share: `create_job`, `append_event` (Lua script: take `seq` and push in one atomic step), `get_job` / `get_events(after=)`, `store_chip` / `get_chip`, `stale_running_jobs` + `fail_if_unchanged` for the sweeper.
- `db.py` + `migrations/0001_query_runs.sql`, `0002_agent_traces.sql`: Postgres schema and `insert_query_run`, `insert_agent_trace`, `migrate`.
- `config.py` (settings base class from `EARTHGREP_*` env), `regions.py` (state ids), `grid.py` (cell ids), `levels.py`, `layers.py`, `objects.py`, `links.py` (Google Maps/OSM links), `schemas.py`, `runlog.py`, `testing.py`.

**`src/index/` → package `earthgrep_index`.** Two parts (README explains):
- `clusters/`: **the MS2 index build.** `__main__.py` (CLI `build` / `kmeans` / `verify` / `sample`), `tiles.py` (pass 1 per tile: read the 40 m level, drop masked and out-of-band cells, label states, sample, assign the nearest centroid), `regionmap.py` (48 states + DC from the Census 1:5M file, `US-NONE`), `kmeans.py` (spherical k-means, HNSW assignment, float64 objective), `shard.py` (pass 2 per state: gather, sort by cluster, write `.bin`/`.offsets`; also the reader for that format), `store.py` (local or `gs://` via fsspec, done-markers), `verify.py` (offsets, sha256, vectors vs COGs, state membership, recall vs exact).
- `vm/ms2-deploy.sh` + `vm/ms2-build.sh`: ship the code to the batch VM and run/resume the build there.
- Legacy MS1 kNN service: `app.py`, `exact.py`, `ann.py` (FAISS IVF-PQ per UTM zone), `backend.py`, `layerview.py`. Runs as the `index` container on eg-core but only answers `/health`; not used by MS2 search.

**`src/search/` → package `earthgrep_search`** (eg-core, container `search` on 127.0.0.1:9201 behind `search-gate` :9200):
- `app.py`: FastAPI; `require_token` (header `X-Internal-Token`), `health`, `v1_search` (`POST /v1/search`), `v1_vectors` (`POST /v1/vectors`), the old MS1 stub `POST /search` (501). Loads the build at startup (`lifespan`).
- `index.py`: `load_build` (manifest, centroids, offsets), `plan` (rank the 65,536 centroids by dot product, take clusters until max(0.4 %, 655,360) cells of the chosen regions), `Scanner.run` → `scan` in a pool of 8 processes (memmap + read-ahead, int8 decode, dot product, keep the top 20,000 cells; one BLAS thread per process), `merge_top`.
- `sites.py`: `make_sites` (unpack cell ids, project to CONUS Albers, merge cells within `merge_m` into sites, bbox, area, optional `exclude`).
- `vectors.py`: `VectorReader.vectors` (points and polygons → 40 m cells → vectors read from Google's public COGs, same zone-band rule as the build), `sample_polygon` (up to 25 seeded cells inside), `BlockCache` (24 blocks in RAM + 20 GB disk; one evictor at a time since #24).
- `bench.py`: recall / latency / vectors measurements used for `docs/ms2/search.md`; `settings.py`.

**`src/tools/` → package `earthgrep_tools`** (library inside the `agents` container):
- `osm.py`: `osm_find` entry, tag syntax (`parse_conditions`), the Overpass backend (hedged mirrors), outline simplification and area; `osm_pg.py`: the PostGIS backend (`osm_find_postgis`, SQL builders, fallback to Overpass when the DB is unreachable).
- `imagery.py`: `imagery_chip` with two backends: `_direct_chip` (default) and `_tiler_chip` (Planetary Computer API, fallback); `chip_id_for`, `_store`/`get_chip` (Redis, 24 h). `naip.py`: the footprint index (`build_index`, `load_index`), `choose_items`, `overview_factor`, `read_rgba` (windowed GDAL `/vsicurl/` reads), `mosaic`.
- `geocode.py` (Nominatim, 1 req/s), `wikidata.py`, `states.py`, `cache.py` (Redis + in-process), `context.py` (shared HTTP clients, settings), `models.py` (pydantic results), `settings.py`, `__main__.py` (`demo`, `build-naip-index`).

**`src/agents/` → package `earthgrep_agents`** (App VMs, container `agents`):
- `worker.py`: arq `WorkerSettings` (queue `earthgrep:jobs`, 4 jobs per worker), `startup` (Redis, Anthropic, search and tool clients), `run_job` (the "prefer an idle worker" hand-back via `Retry`), `sweep` (cron every minute).
- `harness.py`: `Harness.run` → `_loop` (one orchestrator call per step via `_orchestrate`, budget checks `wrap_up_reason` / `hard_stop_reason`) → `_run_calls` → `_call_tool` → one method per tool: `tool_set_plan`, `tool_find_osm_places`, `tool_geocode`, `tool_wikidata`, `tool_inspect_places` (chips + `_vision` with Haiku, in parallel), `tool_view_place`, `tool_seed_vector`, `tool_similarity_search` (with `merge_distance`, `is_seed_site`), `tool_finish` (`_with_all_confirmed`, `_finalize`); `_auto_finish` when a budget runs out; `query_run_row` / `agent_trace_row` → Postgres.
- `prompts.py`: the system prompt (pipeline steps, seed rules) and the tool definitions (JSON schemas).
- `backends.py`: `AnthropicLLM` (Messages API) behind `InflightGate` (Redis counter `claude:inflight`), `HttpSearch` (calls `/v1/vectors`, `/v1/search` with the token), `EarthgrepTools` (adapter to `earthgrep_tools`).
- `trace.py` (`Trace`: JSONL trace per job to `gs://…/traces/`, scrubbed), `sweeper.py` (`sweep_stale_jobs`), `pricing.py` (list prices → USD), `settings.py` (models and budgets), `fakes.py` (scripted LLM, fake tools and search for tests, `make up` and the CI e2e).

**`src/api/` → package `earthgrep_api`** (App VMs, container `api` on 127.0.0.1:9000):
- `app.py`: `create_app` (runs the SQL migrations at startup) with the routes `create_session` (`POST /session`), `create_job` (`POST /jobs`: rate limit, idempotency, `jobs.create_job`, enqueue `run_job`), `get_job` (`GET /jobs/{id}?after=`), chips, regions, concepts, `/health`, and the catch-all that serves the built web app (`dist/`, `index.html` fallback).
- `session.py` (argon2id password check, signed cookie `eg_session`), `ratelimit.py` (Redis fixed windows), `models.py` (pydantic models = the contract's schemas), `errors.py` (error envelope), `openapi_check.py` (export the spec for oasdiff), `placeholder.html` (test page when no frontend is built).

**`src/frontend/`** (npm; Vite + React + TypeScript + MapLibre; built into the api image by `src/api/Dockerfile`, stage 1):
- `src/App.tsx` (router: `/` and `/try` = password screen `pages/Try.tsx`, `/app` = `pages/AppPage.tsx`, lazy-loaded), `src/api/` (`client.ts`, `jobs.ts` polling, `schema.d.ts` generated from `openapi.yaml`), `src/state/` (`events.ts` folds the event stream into what the screen shows, `conversations.ts`, `places.ts`, `marks.ts`), `src/components/` (`SearchColumn`, `MapView`, `PlaceCard`), `src/mocks/` (MSW mock backend for `npm run dev:mock` and tests).
- `nginx.conf` + the compose `frontend` service: serve the build on :3000 for `make up`; `worker/index.ts` + `wrangler.jsonc`: a Cloudflare Worker for edge hosting, prepared but **not used** in MS2.

**Research components** (not in the MS2 serving path; READMEs say so): `src/ingest/` (per-level layers), `src/labels/` (USPVDB), `src/eval/` (ANN and solar benchmarks). **Stubs:** `src/probes/` (real code in PR #9), `src/mcp/`.

**`infra/`** (runbook `infra/README.md`):
- `gcp/config.sh` (project, zone, VM names and IPs, the `earthgrep` gcloud config, IPv4 fix via `ipv4/sitecustomize.py`, helpers `gc` and `on_vm`), `gcp/create.sh` (create VMs idempotently), `gcp/firewall.sh`, `gcp/iam.sh` (service accounts, least privilege), `gcp/init-secrets.sh` (shared random secrets VM → VM), `gcp/set-secret.sh` (a human types a secret once, hidden), `gcp/deploy.sh` (one VM: fetch + checkout + build + up over IAP), `gcp/connect-geo.sh` (switch `osm_find` to PostGIS, `--rollback`), `gcp/query-run.sh` (read `query_runs`), `gcp/destroy.sh` (prints, never runs, the delete commands), `gcp/startup-{core,app,geo}.sh` + `gcp/vm/common.sh` (boot scripts: Docker, deploy key, disks/RAID, index copy), `gcp/vm/deploy-vm.sh` (runs on the VM: role from the hostname, `.env`, `pg_hba`, compose profiles), `gcp/vm/set-secret.sh`.
- `compose/{core,app,geo,laptop}.yml` (overlays per machine) + `search-gate.conf.template` (nginx token gate); `geo/` (PostGIS image, `earthgrep-osm.lua` import style, `import.sh`, `indexes.sql`, `roles.sql`, `regions.sql`, `pg-tune.sh`, `verify.py`/`verify.sh`, `compare.py`); `pg-backup/` (nightly `pg_dump` to the bucket).

**`docker-compose.yml` + `infra/compose/*.yml`.** Base file: `redis`, `postgres`, `pg-backup` (profile `data`); `agents` (`app`, `worker`), `cloudflared`, `whoami` (`app`); `postgis` (`geo`), `osm-tools` (`geo-jobs`); `ingest`, `labels`, `sample`, `kmeans`, `build` (`jobs`); `index`, `search`, `api`, `frontend` get their profiles from the overlays: `core.yml` puts `index`, `search` and the token gate `search-gate` in `search`; `app.yml` puts `api` in `app`; `laptop.yml` (`make up`) runs the `data` and `worker` profiles plus `index`, `search`, `api`, `frontend` with the fake agent and fake search (no tunnel, no PostGIS, no index data). Each VM sets `COMPOSE_FILE`/`COMPOSE_PROFILES` in its `.env` (`infra/gcp/vm/deploy-vm.sh`).

**`scripts/`.** `check_openapi.sh` (CI contract check), `smoke.sh` (CI compose smoke), `e2e_laptop.sh` (CI end-to-end with the fake agent), `e2e_query.py` (one live query through the public API, writes the events as JSONL), `e2e_browser.mjs` (Playwright: password → app → query → place card, screenshots).

**`docs/`.** `ms2/` (the MS2 material: `README.md`, `ground-truth.md`, `overview.pdf`, `ci.md`, one write-up per part, `api/openapi.yaml`, `logs/`, `screenshots/`, `img/`); `experiments.md` (Experiments 1–5); `decisions.md` (D1–D15, before MS2); `feasibility.md` + `reports/` (tests 1–8); `CONTEXT.md`, `resources.md`, `speed-plan.md` (older planning, partly outdated; `docs/README.md` says which); `milestones/ms1/`; `meetings/`; `archive/`.

**`experiments/`** (frozen, outside the workspace and CI; the test folders and `bench-40m` are own uv projects, `cluster10m/` and `query-analysis-20261020/` are scripts): `first-tests/`, `first-osm-tests/` (feasibility tests 1–6), `bench-40m/` (Experiments 1–2), `cluster10m/` (Experiments 3–5), `query-analysis-20261020/` (PR #23 scripts).

**Tests.** Every Python package has `tests/` (41 test files; pytest, fakes instead of network: recorded Claude turns in `src/agents/tests/fixtures`, recorded tool answers in `src/tools/tests/fixtures`, a synthetic index in `src/search/tests`); markers `network` (real public data, `make test-network`) and `postgis` (CI job); frontend tests next to the code (`*.test.ts`, Vitest).

#### One query through the code (file → function)

1. **Browser:** `src/frontend/src/state/useConversation.ts` sends the text with a new `client_msg_id` through `api/client.ts` `createJob` (`POST /api/v1/jobs`); `api/jobs.ts` then polls `GET /api/v1/jobs/{id}?after=seq`.
2. **API:** `src/api/earthgrep_api/app.py` `create_job`: session cookie (`session.py`), rate limit (`ratelimit.py`), idempotency key, `earthgrep.jobs.create_job` (Redis hash + first event), enqueue `run_job` on the arq queue `earthgrep:jobs`; answers `202 {job_id}` at once.
3. **Worker:** on either App VM, `src/agents/earthgrep_agents/worker.py` `run_job` (a busy worker hands a fresh job back once) → `Harness(...).run()` in `harness.py`.
4. **Plan:** `_loop` → `_orchestrate` (Claude Sonnet 5.5 via `backends.AnthropicLLM` behind the `claude:inflight` gate) → `tool_set_plan` → `emit("plan", …)` → `earthgrep.jobs.append_event`.
5. **Seeds:** `tool_find_osm_places` → `earthgrep_tools.osm_find` → `osm_pg.osm_find_postgis` (SQL on eg-geo as `osm_reader`; Overpass if unreachable). Also `tool_geocode`, `tool_wikidata`, and Anthropic's web search/fetch.
6. **Look:** `tool_inspect_places` → `_chip` → `earthgrep_tools.imagery_chip` → `imagery._direct_chip` → `naip.choose_items` + `read_rgba` + `mosaic`; chip stored in Redis; `_vision` asks Claude Haiku 5.5 for a JSON verdict; one `tool` event.
7. **Seed vector:** `tool_seed_vector` → `backends.HttpSearch.vectors` → eg-core `search-gate` → `earthgrep_search.app.v1_vectors` → `vectors.VectorReader.vectors` (`sample_polygon`, `BlockCache`); the harness averages and normalises; `seeds` event.
8. **Search:** `tool_similarity_search` → `HttpSearch.search` → `app.v1_search` → `index.plan` → `Scanner.run` (8 processes, `scan`) → `merge_top` → `sites.make_sites`; the harness marks results that are seeds (`is_seed_site`); preliminary `results` event.
9. **Check:** `tool_inspect_places` on up to 100 sites (chips 8 at a time, Haiku 16 at a time); one `check` event per site.
10. **Finish:** `tool_finish` → `_with_all_confirmed` → `_finalize`: final `results` (replaces the preliminary one), `message`, `status: done`.
11. **Record:** `Harness.run` writes `query_run_row` (`earthgrep.db.insert_query_run`) and `agent_trace_row`; `trace.Trace` uploads the JSONL trace to `gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job>.jsonl.gz`.
12. **Browser:** each poll returns only events with `seq > after`; `src/frontend/src/state/events.ts` folds them into steps, places on the map (`MapView`) and the place card (`PlaceCard`, image from `GET /api/v1/chips/{chip_id}`).

If the worker dies, `worker.sweep` → `sweeper.sweep_stale_jobs` fails the job after 10 minutes without an event.

#### Known mess (honest list) and the tidy plan after MS2

| What a grader may trip over | Why it is like that | Plan after MS2 |
|---|---|---|
| `src/index` holds both the MS2 build (`clusters/`) and the legacy MS1 kNN service, which still runs on eg-core as `index` (health only) | the build was added next to the old service on deadline night; removing a running container was not worth the risk before MS2 | move `clusters/` + `vm/` into an `index-build` component, delete the legacy service and its container |
| `src/index/vm/ms2-build.sh` calls `experiments/bench-40m/vm/setup.sh` at run time | the disk-setup script was written for Experiment 1 and reused as is | copy `setup.sh` into `src/index/vm/` |
| `src/ingest`, `src/labels`, `src/eval` are MS1-era research CLIs; `src/probes`, `src/mcp` are stubs | course structure from MS1 (one component per planned stage); the MS2 design (live agent, cluster index) made several stages unnecessary for now | READMEs now say so; fold `eval` into a benchmark package, revive `probes` with PR #9, build or drop `mcp` |
| `src/search/index.py` re-implements the shard reader that also exists in `src/index/earthgrep_index/clusters/shard.py` | written in parallel by two sessions | one reader in a shared module |
| Old top-level docs: `docs/CONTEXT.md`, `docs/speed-plan.md`, `docs/feasibility.md`; `docs/decisions.md` stops at D15 and still lists D12 (20 m) as proposed | historical record; superseded by the MS2 docs | `docs/README.md` marks them; record D19 (MS2 as built); archive `CONTEXT.md` and `speed-plan.md` |
| `data/README.md` mentions DVC, which is not used | versioning moved to manifests + `query_runs` (decision 17) | rewrite after MS2 |
| `src/frontend/worker/` (Cloudflare Worker) and the compose `frontend` (nginx) service are not used in production | prepared for edge hosting; `make up` uses nginx | keep the Worker for the roadmap, document it |
| eg-geo is checked out on `ms2/geo`, not `milestone2` | only its PostGIS container runs; the checkout was never redeployed after the merge | redeploy from `milestone2` at the next change |
| The `whoami` service and route | proof of routing for the MS2 screenshots | remove after grading |

### 11.3 `docs/ms2/` (the MS2 write-ups)

`README.md` (what runs, how a query flows, how to run it), `checklist.md` (Luca's MS2 submission checklist, written before the freeze), `ci.md` (CI/CD and the development process), `ground-truth.md` + `overview.pdf` (copies of this file and the PDF), `integration.md`, `agent.md`, `agent-contracts.md`, `api/openapi.yaml`, `frontend.md`, `frontend-contract.md`, `index-build.md`, `model.md`, `search.md`, `tools.md`, `imagery.md`, `geo.md`, `query-analysis-2026-10-20.md`, `costs.md`, `costs-serving.md`, `logs/` (raw logs of every cited run), `screenshots/` (app on app.earthgrep.com, 20 Oct), `img/`.

### 11.4 CI/CD and the development process ✅

Full write-up with the run history: `docs/ms2/ci.md`. CI = one GitHub Actions workflow, `.github/workflows/ci.yml`, on every pull request and every push to `main`/`milestone*`.

**The loop:** branch from `milestone2` (one per piece of work; the parallel Claude Code sessions each had their own worktree, branch and PR) → commit (pre-commit hooks via `make hooks`: ruff check + format, ty, `uv lock --check`, large files > 2 MB, merge markers, TOML/YAML, private keys) → push → PR into `milestone2` → 18 CI checks → red: fix and push again; green: update from `milestone2`, squash-merge → CI runs again on the merged `milestone2` (push) → Linus deploys manually. The Makefile mirrors CI locally: `make check`, `make test`, `make smoke`, `make e2e`, `make openapi`.

| Check | What it runs | What it protects |
|---|---|---|
| `lint, types, lock` | `uv lock --check`, ruff check, ruff format --check (also Python blocks in Markdown), ty | one lock file for the uv workspace; style and types |
| `unit tests + coverage` | pytest over all packages with fakes for Claude (recorded turns), tools and search; network tests deselected | **coverage floor 70 %; currently 87.1 %, 297 passed, 10 skipped** (milestone2 run of 20 Oct 21:18 UTC) |
| `osm_find on PostGIS (Rhode Island)` | builds a PostGIS like eg-geo from the RI extract, `pytest -m postgis` (6 tests) | PostGIS backend = Overpass backend |
| `frontend (schema, types, lint, tests, build)` | regenerate API types from `openapi.yaml` and fail on a diff; tsc; ESLint; Vitest (55 tests); vite build | the web app compiles against the current contract |
| `gitleaks (full history)` | gitleaks 8.30 over every commit | no secret ever enters git |
| `build <component>` × 10 | Docker build of ingest, labels, index, search, api, agents, mcp, probes, eval, frontend | every Dockerfile builds from a clean checkout |
| `API contract (oasdiff)` | FastAPI's generated spec vs `docs/ms2/api/openapi.yaml` (`oasdiff breaking` + missing paths/schemas) | the API keeps the frontend's contract |
| `end-to-end (fake agent)` | `scripts/e2e_laptop.sh`: whole stack in compose with the fake agent and fake search (no index data), one query through the public API, `query_runs` and `agent_traces` rows checked | API → Redis → agent worker → Postgres works (real search: unit tests on a synthetic index) |
| `compose smoke test` | `scripts/smoke.sh`: compose up (no index data), healthchecks, the web page and the API's health/session/401 answers through the proxy, down | the compose wiring starts cleanly |

CI grew with the code: tests + Docker matrix in the structure PR; lint/types/lock, gitleaks and smoke in the tooling commit; API contract + end-to-end with #17; frontend with #21; PostGIS with #19. Newer pushes cancel a running CI on the same branch.

**How it was used (GitHub Actions history, 19 Oct to 20 Oct 22:10 UTC):** 77 runs, 66 green, 2 red, 9 cancelled by newer pushes. Every PR into `milestone2` (#10–#30) merged only after a green run, and all 22 runs on the merged `milestone2` were green. Concrete cases:
- **#20 (contract 1.1.0, Alvin):** first run red. oasdiff reported the schemas `ToolData`, `Seed`, `SeedsData`, `CheckData` missing from the API's spec, and an API unit test failed. The integration added those pydantic models (`3a37205`); then green with 0 contract errors.
- **#21 (web app, Alvin):** first run red. gitleaks flagged `const KEY = "…"` (a browser-storage slot name, false positive); renamed to `STORAGE` and the fingerprint recorded in `.gitleaksignore`.
- **#24 (cache race):** three new tests reproduce the production `FileNotFoundError` with fake COG blocks; they fail on the old code and pass with the fix, so CI keeps the bug fixed.
- **#25 (top-100 checks):** tests for seed matching, seed results without a new image, and `finish` keeping every confirmed site; #18's sweeper has its own tests.
- Merged-state suite: 290 passed / 10 skipped at the integration (#22), 297 / 10 after #24/#25.

**Not CI yet (CD comes later):** deploys are manual: Linus runs `infra/gcp/deploy.sh <vm> milestone2` (read-only deploy key, `git fetch`/checkout, `docker compose build`, `up`, health check); images are built on each VM, CI builds them but pushes nowhere. Later: build once and push to Artifact Registry, deploy from GitHub Actions on merge (automatic to a password-protected `dev.earthgrep.com`, approved to `app`), Secret Manager instead of `.env` files, the frontend as a Cloudflare Worker deployed from Actions, and a nightly job with the network tests and a live smoke query.

### 11.5 Pull requests

| PR | Into | What | Merged (ET, 19–20 Oct) |
|---|---|---|---|
| #1–#8 | main (#2, #3 into their parents) | repo structure, ANN index (test 7), solar vs USPVDB (test 8), Google bucket source, Experiments 1–5, experiments explained, D12 proposal | 19 Oct 15:51–16:27 |
| #12 | milestone2 | CONUS 2024 40 m clustered, state-sharded index (k = 65,536) | 00:50 |
| #10 | milestone2 | repo tidy pass 1 (docs index, archive, folder READMEs) | 00:55 |
| #13 | milestone2 | serving VMs on GCP (Core + 2 App), compose profiles, tunnel, backups | 00:59 |
| #16 | milestone2 | tools library | 03:18 |
| #14 | milestone2 | search service (incl. BLAS fix) | 03:24 |
| #15 | milestone2 | firewall follow-up (delete default-allow-icmp), teammate access documented | 03:30 |
| #17 | milestone2 | public API, job queue, agent harness, traces | 03:38 |
| #21 | milestone2 | Alvin's web app in `src/frontend` | 10:17 |
| #18 | milestone2 | direct NAIP reads, `typical_size_m`/`merge_m`, stuck-job sweeper | 13:34 |
| #19 | milestone2 | Geo VM (PostGIS, all US OSM) + PostGIS backend | 13:44 |
| #20 | milestone2 | contract 1.1.0-ms2 (tool/seeds/check schemas) | 13:53 |
| #22 | milestone2 | integration write-up, `docs/ms2/README.md` | 14:14 |
| #24 | milestone2 | search: block-cache eviction race fix | 16:18 |
| #25 | milestone2 | agent: check all top-100, seeds may be results, 20–30 seeds, new budgets | 16:24 |
| #23 | milestone2 | query analysis (docs + experiment scripts) | 16:54 |
| #26 | milestone2 | this file as `docs/ms2/ground-truth.md` + `docs/ms2/overview.pdf` (docs only, `8cfbb8e`) | 17:11 |
| #27 | milestone2 | docs to the live state: `docs/ms2/README.md`, `agent.md` (#25 agent, its runs), `search.md` (speed fix live); refreshed copies of this file and the PDF | 17:18 |
| #28 | milestone2 | frontend: password screen at `/`, the app's landing page removed (earthgrep.com is the landing page); e2e script step removed | 17:35 |
| #29 | milestone2 | docs: CI/CD write-up `docs/ms2/ci.md`, final copies of this file and the PDF (`1e0aa67`) | 17:46 |
| #30 | milestone2 | docs: root README with a repository map, component READMEs that match what runs, this repository tour (section 11.2), the PDF's "where things live" map (`1abffea`) | 17:59 |
| #11 | milestone2 | Luca's MS2 submission checklist as `docs/ms2/checklist.md` (`826c14b`) | 18:07 |

**Open on purpose:** #9 (Anthony: probes, MLP, D16–D18) held until after MS2 (it targets `main` and conflicts with `milestone2`; rebase after MS2).

- **Branch rules:** feature branches → PR into `milestone2` → squash merge after green CI. Never push directly to `main` or `milestone2`, never force-push. Branch protection is not available (private repo without GitHub Pro), so this is a team rule.
- **Decision record gap:** `docs/decisions.md` still says D3 = 80 m FAISS per UTM zone and D12 = 20 m proposal; the actual MS2 decision (40 m, k = 65,536, state shards) is not yet recorded as **D19** (D16–D18 are taken by #9). Section 15 below is the current record.
- **Remaining tidy (pass 2, after MS2):** merge/rename components to match what runs (index+search, agents), move the build's `setup.sh` out of `experiments/`, archive `CONTEXT.md`/`speed-plan.md`, fix the last `MS1/` link.

---

## 12. Known limits (as of the MS2 freeze)

- **Hard concepts:** concepts whose OSM outlines are not the object, or that look like background at 40 m, do poorly: TX solar (p@50 0.06), airports (0.00 with aerodrome seeds), AZ solar (3/25), military bases US-wide (0 confirmed). The image checks catch it, so the agent returns few sites instead of wrong ones. Demo-safe: golf courses, quarries, solar farms in the East (e.g. NC).
- **The averaged query** drifts towards the region's background; no multi-query, probe or background removal yet (section 8.6).
- **The agent's summary sometimes miscounts** (golf MA: said 79 confirmed, the result list has 77). The result list and `check` events are authoritative; the summary is model text.
- **NAIP is older than the 2024 embeddings** (2018–2023), so new plants can be rejected.
- **Queue fairness** is a heuristic (a busy worker hands a fresh job back once); capacity 2 VMs × 4 = 8 jobs at once.
- **A job whose worker dies** is failed by the sweeper only after 10 minutes without an event.
- **The model sometimes deviates from the pipeline** (e.g. search before `seed_vector`); tool errors bring it back; `seed_vector` enforces the seed check in code.
- **Cost per query rose** to $0.13–0.18 with 100 checks; 300 jobs/day cap; the Anthropic key expires 18 Nov 2026 and the workspace spend limit can stop the app.
- **Small objects** (< 0.1 ha) are out of reach of the embedding at any resolution (product decision: not a focus).
- `US-NONE` coastal check pending (section 4).
- Laptop `make up` runs on fakes (scripted LLM, fake tools, fake search; no keys, no data). The real agent locally needs `EARTHGREP_FAKES=0`, an `ANTHROPIC_API_KEY` in `.env` and `make sample` for a Rhode Island index; it then uses Overpass for OSM.
- Teammates cannot deploy or SSH (no IAP/OS Login roles granted).
- The temporary `whoami` service and route are still running (for screenshots).
- eg-geo's checkout is the pre-merge branch `ms2/geo` @ `485bb23`; only its PostGIS container runs, so the code there is not used. (The repo docs `docs/ms2/README.md`, `agent.md` and `search.md` were brought up to the live state by docs PR #27.)

---

## 13. Roadmap after MS2 (Linus, 20 Oct; not in the MVP)

The codebase as merged is final for MS2. After MS2, in Linus's order:

1. **`dev.earthgrep.com`:** a dev environment next to the app where changes can be pushed and seen online before they reach `app`; **always password protected** (dev VMs or a second compose project, its own tunnel route; deploy from a branch).
2. **Account system for `app.earthgrep.com`:** user accounts instead of the one shared password (sessions are already per cookie; jobs already belong to a session).
3. **Per-user spend tracking and (hypothetical) forwarded billing:** even while we use our own Anthropic key, record who spends what. `query_runs` already stores `session_id`, `cost_usd`, tokens and budget per job; accounts turn that into per-user totals, limits and later invoices.
4. **A conversational agent:** a chat with follow-up messages that keep the context of earlier ones and refine the search ("only the ones near highways", "more like result 3"). The API already carries `conversation_id` per job; the harness needs the conversation history and the last result set as context.
5. **The three search improvements from the query analysis (PR #23, precision@50 vs OSM):**
   1. **One search per seed, results interleaved** (multi-query): one `/v1/search` per seed, round-robin, dedupe within ~400 m (solar 0.06 → 0.30, 0.14 → 0.50 with 20 big seeds; airports 0.34–0.40).
   2. **Seeds that are the object itself:** e.g. paved runway points instead of aerodrome outlines (airports 0.00 → 0.20–0.26). The prompt rule is live since #25; still to build: `/v1/vectors` accepting lines (cells along runways), seed selection by size and surface.
   3. **A probe** (logistic regression) trained on the seed cells vs background as the query (solar 0.42 but unstable across seed sets, airports 0.24), then retrained on the image-check verdicts, up to 2 rounds (Experiment 5: feedback 0.145 → 0.20).
6. **Re-seed triggers and background handling** (separate from the three): a held-out-seed check (score each seed against the query of the others; a gap > ~0.06 below the 50th result means the query matches background), the query's cosine to the region mean, optional background removal (mean − 0.5 × region mean), and an image check that knows the NAIP year (a "no" on a seed with a later `start_date` = unsure).
7. **Downsize or stop `eg-geo`** after grading (4 vCPU is enough for serving; stopped = disks only, ≈ $2.95/day), and decide the lifecycle of all VMs (Linus decides; VM changes need his explicit OK).
8. **Coastal `US-NONE` check;** if real coast landed there, re-run pass 2 with 1:500k polygons. Then delete `tmp-build/`.
9. **Multi-scale index:** 160 m (~24 GB) and/or 320 m (~6 GB, exact scan in ~1 s) next to 40 m; the agent picks the scale from object size (airports, large solar).
10. **Concept-vector cache** for the ~5,000 most common OSM tags (common queries skip live seed search) and **semantic labels per cluster** (vision LLM tags ~10 sampled places of each of the 65,536 centroids; cold-start seeds when OSM/Wikidata/web have nothing).
11. **10 m re-scoring** of top candidates read on demand from Google's COGs (recovered ~40 % of the 10-vs-40 m gap in Experiment 4).
12. **Spatial filters and registries** in PostGIS (land cover, distances, protected areas, EIA/USPVDB/EPA): "solar in shrubland" style queries; weekly OSM updates.
13. **Coverage:** Europe without Russia (+0.25 TB at 40 m), Canada, Mexico, South America (all five ~1.9 TB at 40 m), other years (change detection needs a better method than naive differences).
14. **Infrastructure:** Cloudflare Worker for the frontend, SSE instead of polling, autoscaling App VMs, managed Postgres/Redis, search replicas, Artifact Registry + CI deploys + Secret Manager, teammate access (IAP/OS Login), remove `whoami`, possibly AWS (credits).
15. **Housekeeping:** record D19 in `docs/decisions.md`, repo tidy pass 2, merge or close #9.
16. Open idea from Patrick (TF): sharding by key, H3 cells, multi-view autoencoders (Esri "every place has a fingerprint").

---

## 14. What changed versus older documents

| Older statement | Now |
|---|---|
| 20 m index for everything (D12 proposal), or 80 m FAISS per UTM zone (D3) | **40 m**, one global k-means (k = 65,536), state-sharded files |
| k = 16,384 | **65,536** (Linus, before launch) |
| Probes / concept averages computed in a batch job; `concepts` table filled | **No precomputed concepts.** The agent finds seeds live; `/concepts` is empty (only `example_prompts`) |
| Haiku parses the query in one call | Sonnet 5.5 orchestrator loop with tools; Haiku 5.5 for vision checks |
| Single serving VM | Core VM + 2 App VMs + Geo VM |
| Cloudflare Access on `app.earthgrep.com`, `dev.earthgrep.com` open | Access removed, `dev` deleted; one shared password via the API |
| Alvin builds the API, a friend builds the frontend | **Alvin builds the frontend** (merged, live); Linus built API/agent/infra with Claude Code and deploys |
| Frontend polling gives up after 90 s | 10 minutes |
| AWS as the home cloud | GCP for MS2 (credits, data, speed of building); AWS later possibly |
| Data versioning with DVC | Manifests per artifact + `query_runs` / `agent_traces` + build IDs |
| Public Overpass for OSM (04:00: "switch on Tue") | **PostGIS on eg-geo, live** since 20 Oct 14:02 ET; Overpass only as fallback |
| Imagery via Planetary Computer data API, rate-limited (04:00: "being fixed") | **Direct NAIP COG reads**, no rate limit |
| 10–15 seeds; top 25 results checked; seeds excluded from results (200 m) | **20–30 verified seeds; all top-100 checked; seeds may be results** (confirmed without a new image) |
| Budgets 30 steps / 150 images / $0.75 / 300 s, inflight 20 | **40 / 300 / $1 / 420 s, inflight 40** |
| ~2–4 min and ~$0.07 per query | ~30–50 s with 25 checks; **~65–80 s and $0.13–0.18 with 100 checks** |
| US-wide search ~3 s | **~1.6–2.0 s** live (BLAS fix deployed) |
| Placeholder page at `/` | Alvin's web app: password screen at `/` and `/try`, the app at `/app` |
| "Downsize eg-geo Tue" | eg-geo keeps running until MS2 is graded; downsize after (roadmap 7) |

---

## 15. Decision log (with reasons and rejected alternatives)

| # | Decision | By | Why | Rejected alternatives |
|---|---|---|---|---|
| 1 | MS2 = a live reduced MVP of the real infrastructure, not a laptop demo | Linus | MS2 grades infrastructure and reproducibility; building on GCP VMs with Claude Code is faster and more predictable than four laptops | local-only `docker compose` demo |
| 2 | Scope: CONUS, 2024 only, 40 m | Linus + measured | 40 m loses ~5 % vs 10 m and ~2–3 % vs 20 m on average (0.163/0.167/0.171), costs 14× less storage than 10 m (0.39 vs 5.6 TB), fits one machine | 20 m (1.4 TB), 10 m (5.6 TB), 80 m (clearly worse: 0.148) |
| 3 | One global k-means, storage sorted by (state, cluster) | measured + reasoning | same cluster IDs everywhere; one build; new regions = assign + new shards | per-UTM-zone FAISS indexes (D3), per-state k-means |
| 4 | k = 65,536 | Linus | purer clusters for later labelling; still uint16; assignment speed equal; recall unaffected | 16,384 |
| 5 | Region filter before ranking (pre-filter), never after | reasoning | the Netherlands is 0.09 % of cells; a global top 100 contains ~0 of them | post-filtering |
| 6 | Serving rule max(0.4 %, 655,360 cells) | measured | small states fail on a percentage (MA 0.854); the floor gives ≥ 0.998 everywhere at ~55 ms | exact scan below a size threshold |
| 7 | Two-pass build; checkpoints in the bucket | reasoning + measured | in-RAM sort would need ~450 of 496 GB; spot preemptions happened twice | single in-RAM sort; checkpoints on local SSD |
| 8 | No probes / no ML training in MS2 | Linus | keep MS2 simple; k-means is the baseline model for the rubric; probes + feedback after MS2 | offline probes for ~10 concepts |
| 9 | Agent finds seeds live (OSM → Wikidata → geocode → web), inspects them, averages, searches, checks results, caps results at 100 | Linus | any query, no pre-labelled concepts (product stance) | precomputed concept list; click-to-search (later) |
| 10 | Own harness on the Messages API; Sonnet 5.5 orchestrator + Haiku 5.5 vision | reasoning | control over budgets/events, no shell tools on a public server, cheap vision | Claude Agent SDK / Claude Code on servers; open models for MS2 |
| 11 | Queue (arq on Redis) + append-only events + polling | reasoning | a query takes a minute or more; API and workers scale independently | synchronous API |
| 12 | Core VM (data + search) + copyable stateless App VMs | architecture review | size by job: search needs disk, agents need network; data on one box | one VM for everything; 3+ separate data VMs |
| 13 | Two App VMs from the start | Linus | prove routing/failover and multi-user handling | one App VM |
| 14 | Cloudflare Tunnel, no inbound ports; IAP-only SSH | reasoning | no public IPs to attack; TLS at Cloudflare; free | open ports + load balancer |
| 15 | Shared password (API session), no user accounts for MS2; Access removed | Linus | simplest login story for Patrick and the team | Cloudflare Access email PIN; both together |
| 16 | GCP for MS2 | Linus | credits available, data already in GCS, fastest to build | AWS (credits exist; maybe later) |
| 17 | Query log + traces instead of DVC | Linus | what matters is which index build, prompt and models produced an answer; traces enable analysis and replay | DVC |
| 18 | Read-only deploy keys + `git pull` on VMs; only Linus deploys | review + Linus | no registry setup during MS2; nothing on a VM can push | Artifact Registry (later) |
| 19 | Own PostGIS with all US OSM on a separate Geo VM | Linus | Overpass 30–75 s and unreliable; separate VM so imports never compete with search; persistent disk | Overpass self-hosted; GeoParquet + DuckDB on eg-core |
| 20 | No permanent image cache | Linus | few repeat places; storage too large | chip cache in GCS |
| 21 | ~3 s for a US-wide search was acceptable; the speed fix shipped with the regular deploy | Linus | the pipeline takes a minute or more | redeploy at night just for speed |
| 22 | Frontend: Vite + React + TS + MapLibre, static, contract-generated types; served by the API for MS2 | review | no server needed; edge hosting later; contract enforced at compile time and in CI | Next.js server features |
| 23 | Alvin owns the frontend for the whole project; Linus deploys | Linus | clear ownership | — |
| 24 | Use OSM polygons, not points, as seeds | measured | point labels taught the model "warehouse"; 20 Oct: outlines that are the object work, fences don't | registry points |
| 25 | Direct NAIP COG reads instead of the Planetary Computer API | measured | PC blocked our IPs (~40 min); direct reads 4.3–4.7 chips/s, 100/100 checks, 32–34 s per query | spreading over IPs (terms of use); AWS NAIP (requester pays) |
| 26 | Haiku checks all top-100 results; show every confirmed site; seeds may appear in results | Linus | a user wants every real match including known examples; excluding seeds only mattered for measuring precision | top-25 checks; excluding seeds |
| 27 | Aim for 20–30 vision-verified seeds; seed rules from the query analysis | Linus + measured | more seeds and outlines that are the object give tighter queries (PR #23) | 10–15 seeds |
| 28 | Fix the search cache race before MS2 | Linus | a live 500 in `seed_vector`; small, tested fix | wait until after MS2 |
| 29 | Code frozen for MS2 after #25; improvements go to the roadmap | Linus | stability for grading | further tuning on deadline day |

---

## 16. FAQ (for teammates and their agents)

- **Why not 10 m?** 14× more storage than 40 m for ~5 % average precision; the losses are concentrated in fine-patterned crops and a few mid-size urban things. A 10 m re-scoring of the top candidates can recover part of it later without storing 10 m.
- **Why are clusters global but files per state?** Cluster numbers must mean the same everywhere so a query is ranked against one centroid set; files per state let a query read only its region.
- **How does "golf courses in Massachusetts" stay inside Massachusetts?** The search only opens the `US-MA` file; for small states it reads at least 655,360 cells there; it never ranks the rest of the US.
- **Why does a query take a minute if search takes 0.3 s?** Finding seeds (OSM lookups, several per query), checking ~120 aerial images and ~6–11 Claude calls dominate. With 25 checks a query took 30–50 s; with 100 checks 65–80 s.
- **Is the similarity a confidence?** No. Cosine similarity, −1..1, only meaningful relative to other results of the same query. Verification comes from the image checks.
- **Why do golf courses work and airports not?** Golf outlines are the course itself and little else looks like it (1–3 % of a state scores as high as a golf cell). Airport outlines are mostly grass and runways are thinner than a 40 m cell, so the averaged query looks like rangeland (50 %). See section 8.6.
- **Why can a seed show up as a result?** Since #25 by design: the user wants every real match. Such a result is marked as one of the examples and confirmed without a new image.
- **What does it cost?** Servers ≈ $25.4/day with all four VMs; $0.13–0.18 of Claude per query with 100 checks.
- **Can several people use it at once?** Yes, 8 jobs in parallel (4 per App VM); 5 simultaneous queries were tested: all finished, ~10 s slower each.
- **Where is the "model" for the rubric?** The k-means clustering (dataset, hyperparameters, centroid version, objective curve, recall verification) in `docs/ms2/model.md`; AlphaEarth is the pretrained foundation model we build on; experiment logs in `docs/experiments.md` and `docs/ms2/`.
- **What is the data version of an answer?** `query_runs` records layer, build ID, prompt version (in the trace), model IDs and code version per query; manifests record inputs and checksums for every artifact (index, OSM extract, NAIP footprint index).
- **Why our own agent loop and not Claude Code on the server?** Safety (no shell/file tools for a public endpoint), control of budgets and events, cost.
- **Why GCP and not AWS?** Credits and data were on GCP and it was fastest; code is cloud-neutral (fsspec paths, plain Postgres/Redis, containers).
- **Who can deploy?** Linus. Teammates open PRs into `milestone2`.
- **How do I run it myself?** `make sync && make up` (laptop, fake agent + fake search, no keys or data, password "dev", http://localhost:9000; `make sample` builds a Rhode Island index from public data); `make e2e` for one query end to end; `cd src/frontend && npm ci && npm run dev:mock` for the web app alone.

## 17. Glossary

- **Cell:** one stored location (40 m × 40 m in the index). **Tile:** an AlphaEarth file (~82 km, one UTM zone). **Shard/region:** one state's file pair (`US-MA`). **Layer:** a resolution + year (`l40-2024`). **Build:** one versioned index (`aef-v1-2024-l40-k65536-…`).
- **Centroid / cluster:** k-means group of similar cells; its average vector. **Scan fraction:** share of cells actually compared. **Recall@50:** overlap of the fast top 50 with the exact top 50. **Precision@50:** share of top 50 that are real examples.
- **Seed:** an example place used to build the query vector. **Probe:** a logistic regression whose 64 weights act as a query vector. **Multi-query:** one search per seed, results interleaved. **Site:** neighbouring hit cells merged into one place (`merge_m`). **typical_size_m:** the agent's estimate of one object's extent.
- **Chip:** an aerial image crop. **NAIP:** US National Agriculture Imagery Program aerial photos. **COG:** cloud-optimised GeoTIFF. **SAS token:** Azure time-limited access token.
- **Sweeper:** cron that fails jobs whose worker died. **Tunnel:** cloudflared's outbound connection that brings web traffic to a VM without open ports. **IAP:** Google Identity-Aware Proxy, used for SSH.

## 18. Timeline (19–20 Oct, ET)

- 19 Oct afternoon: resolution analysis; decision 40 m; coverage estimates; region pre-filter design; global clustering design.
- ~18:30: index build started on the spot VM (k changed to 65,536 before launch).
- ~19:45: repo tidy pass 1; architecture review (Core + App VMs + queue).
- ~21:15: frontend/API contract written for Alvin (shared password, jobs + events).
- ~21:40–23:30: serving infra created (eg-core, eg-app-1/2), tunnel, IPv6 fix for gcloud, routing proof.
- ~23:45: Cloudflare Zero Trust outage; `dev.earthgrep.com` as temporary open hostname.
- 20 Oct ~00:40: decision for the live agent MVP; three parallel build sessions (search, tools, agent). 00:50–00:59: #12, #10, #13 merged.
- ~01:15: index verified (5.35 B cells, recall rule), search deployed; ~02:00 first live agent query.
- ~02:30: Geo VM created (quota raised 300 → 1,000 GB); ~02:55: 11 live jobs measured; traces live; Access removed from `app`; `dev` deleted.
- 03:18–03:38: #16, #14, #15, #17 merged; imagery session started.
- 03:18–05:47: US OSM import on eg-geo (serving at 05:26, key indexes by 05:47).
- ~04:30: direct imagery deployed to both App VMs (`b235560`).
- 10:17: Alvin's web app (#21) merged.
- 13:34–13:53: #18, #19, #20 merged; ~14:02 deploy of `milestone2` to all VMs, `connect-geo.sh` (PostGIS on); 14:03–14:07 browser e2e + 5-query parallel test; 14:14 #22 (integration docs) merged.
- ~15:00: Linus's TX solar and airport queries; 15:15–15:27 analysis, PR #23 opened; ~15:58 golf/quarries part 2.
- ~15:52: block-cache race found; 16:18 #24 merged and eg-core deployed (`500c56f`).
- 16:24: #25 merged; ~16:26 Linus deploys both App VMs (`91495b9`); 16:28 golf MA smoke test: 77 confirmed.
- 16:54: #23 merged (docs). Code frozen for MS2 (product behaviour).
- 17:11–17:18: docs PRs #26, #27. 17:35: #28 (password screen at `/`, app landing page dropped) merged and deployed to both App VMs (`3b0a099`).

## 19. MS2 rubric mapping (draft from 04:00, not reviewed)

Linus will go through the rubric and deliverables together with Claude after this document is final; this table is unchanged from 04:00 except for paths that now exist.

| Deliverable | Where |
|---|---|
| Screenshot of running instances | app screenshots in `docs/ms2/screenshots/`; still to take: GCP VM list, tunnel replicas, `egc ps`, whoami |
| Dockerfiles + build instructions; `pyproject.toml` (uv) per container | `src/*/Dockerfile`, `src/*/pyproject.toml`, `infra/geo/Dockerfile`, `infra/pg-backup/Dockerfile`, `infra/README.md` |
| Scripts / docker-compose | `docker-compose.yml` with profiles, `infra/compose/*`, `infra/gcp/*`, `Makefile` |
| Pipeline documentation + exact run instructions | `docs/ms2/README.md`, `docs/ms2/*.md`, `infra/README.md` |
| Evidence end to end (logs + sample input → output) | `docs/ms2/logs/` (index build, verification, infra proofs, agent runs with events JSONL and `query_runs` rows, integration), `make sample`, `make e2e` |
| Ingestion + preprocessing pipeline | index build (decode, dedupe, state rasterization, k-means, two-pass shard write); OSM import into PostGIS |
| Baseline model + datasets, hyperparameters, versions | `docs/ms2/model.md` (k-means), manifests, centroid version |
| Experiment logs + next iteration | `docs/experiments.md`, `docs/ms2/index-build.md`, `docs/ms2/agent.md`, `docs/ms2/query-analysis-2026-10-20.md`; roadmap section 13 |
| App mock-up + working skeleton | live app at `app.earthgrep.com` (password), Alvin's frontend, MS1 wireframe refined |
