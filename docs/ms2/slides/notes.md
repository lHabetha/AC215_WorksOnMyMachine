# Earthgrep MS2 deck: slide text draft

Drafted 20 Oct 2026 from branch `milestone2` (last code commit `3b0a099`). Every `path:line` is relative to the repo root.
Where docs disagreed, `docs/ms2/README.md` and `docs/ms2/ground-truth.md` won; the disagreements are listed under Open questions.

---

## 1. Title

- **Headline:** Earthgrep
- **Body:**
  - Team "Works on my Machine", AC215 Milestone 2, 20 Oct 2026
  - Linus Habetha (@lHabetha), Alvin Ekelund (@alvinekelund), Anthony Sciola (@asciola)
  - Luca Grossmann (@LucaGrossmann), Nic Bohm (@nicbohm)
  - Live at https://app.earthgrep.com (shared password)
- **Brief:** none (title).
- **Speaker notes:** We're Works on my Machine, and this is Earthgrep. It's a search engine for places, built on Google's satellite embeddings. Everything we show today runs at app.earthgrep.com, and the demo at the end uses the live site. The repo is on the milestone2 branch if you want to follow along.
- **Sources:**
  - Team name, course: `README.md:1-3`
  - Names and handles: `README.md:88-94` (the table gives only "Alvin" and "Nic"; surnames from `docs/milestones/ms1/change-notes.md:30` and the author line of `docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf` page 1)
  - MS2 date: `README.md:101`
  - Live URL, shared password: `README.md:5`, `docs/ms2/README.md:3`

---

## 2. What it is

- **Headline:** Type a kind of place, get a checked map
- **Body:**
  - Plan, find seeds, look at them, search the index, check the hits
  - No foundation model trained; AlphaEarth gives every place its vector
  - The LLMs plan and look at photos; they never see a vector
  - Demo query: "golf courses in Massachusetts"
  - Typical run: 31 seeds, 100 image checks, 66 s, $0.13
- **Brief:** Overview for the whole deck (no single brief section).
- **Speaker notes:** You type something like golf courses in Massachusetts. Claude Sonnet plans the search, then pulls known golf courses from OpenStreetMap as seed examples. Claude Haiku looks at an aerial photo of each seed and only the ones that pass are kept. We average their AlphaEarth vectors, search the index for the most similar places, and every one of the top 100 results is checked: results that are our own seeds count as confirmed, and Haiku looks at a photo of each of the others. We don't train a foundation model, and the language models never touch the vectors: they only get statistics and verdicts back. On the run we will repeat in the demo, 77 of the 100 results were confirmed, 10 of them our own seeds.
- **Sources:**
  - Product sentence and two example queries: `docs/ms2/README.md:10-12`
  - "does not train a foundation model": `docs/ms2/README.md:14`, `README.md:15`
  - Flow (plan, seeds, look, search, check): `docs/ms2/README.md:51-71`
  - Sonnet 5.5 plans, Haiku 5.5 checks images: `docs/ms2/README.md:56`, `docs/ms2/README.md:62-63`
  - Orchestrator sees only verdicts, never images: `docs/ms2/ground-truth.md:286`
  - `seed_vector` returns only statistics to the model: `docs/ms2/agent.md:58-59`
  - "LLMs never touch the vector layers" as a design rule: `docs/milestones/ms1/proposal.html:315`, project `CLAUDE.md` ("LLMs (planner, verifier) never touch the vector layers")
  - 31 seeds, 100 checks, 77 confirmed + 8 uncertain, first results 30 s, done 66 s, $0.13: `docs/ms2/README.md:73-75`, `docs/ms2/ground-truth.md:352`

---

## 3. Where it runs

- **Headline:** Four VMs on GCP behind a Cloudflare tunnel
- **Body:**
  - Diagram instead of text: browser, Cloudflare tunnel, two App VMs, then Core VM and Geo VM on the private network
  - eg-app-1, eg-app-2 (e2-standard-2): web app, API, agent workers
  - eg-core (n2d-standard-8, local NVMe): search index, Redis queue, Postgres log
  - eg-geo (n2d-standard-8, 500 GB SSD): PostGIS with all US OpenStreetMap
  - No open inbound ports; SSH only through Google IAP
- **Brief:** Brief §1, virtual environment setup (running instances, setup documentation).
- **Speaker notes:** The two App VMs are identical and stateless. Each one opens an outbound tunnel to Cloudflare, so no VM has a public port. We tested failover by stopping one connector, and the other served every request. The Core VM holds the 385 GB index on local NVMe plus Redis and Postgres, and the Geo VM runs our own PostGIS copy of US OpenStreetMap so seed lookups take under a second instead of 30 to 60 on public Overpass. Setup is scripted in infra/gcp, and infra/README.md is the runbook. Everything together costs about 25 dollars a day.
- **Screenshot status:** there is no VM screenshot in the repo. `docs/milestones/ms2/vm.png` (named in `docs/ms2/checklist.md:27`) does not exist, and there is no `docs/milestones/ms2/` folder. `docs/ms2/img/` holds only frontend figures. `docs/ms2/ground-truth.md:772` lists "GCP VM list, tunnel replicas, `egc ps`, whoami" as still to take. Text proofs that exist: `docs/ms2/logs/infra-whoami.txt` (60 requests through the tunnel, VM name per answer), `docs/ms2/logs/infra-failover.txt` (one connector stopped, 20/20 served), `docs/ms2/logs/infra-ports.txt`. Someone with GCP console access (Linus) needs to take the instance-list screenshot before the presentation.
- **Sources:**
  - Four VMs, machine types, roles: `docs/ms2/README.md:23-36`, `docs/ms2/ground-truth.md:169-173`
  - eg-core 2×375 GB local NVMe RAID0: `docs/ms2/ground-truth.md:171`
  - eg-geo 500 GB pd-ssd: `docs/ms2/ground-truth.md:173`
  - All US OSM in PostGIS (98 M polygons, 63 M lines, 48 M points): `docs/ms2/README.md:32-33`
  - Tunnel opened outbound, no open inbound port: `docs/ms2/ground-truth.md:145-147`, `README.md:23-24`
  - Inbound only tcp:22 from IAP: `docs/ms2/ground-truth.md:199`, `infra/README.md:198-208`
  - Failover 20/20: `docs/ms2/ground-truth.md:231`, `docs/ms2/logs/infra-failover.txt`
  - Index 385.5 GB: `docs/ms2/index-build.md:164`
  - OSM in under a second vs Overpass 30-60 s per state: `docs/ms2/ground-truth.md:310`, `docs/ms2/ground-truth.md:397`
  - ≈ $25.4/day for all four: `docs/ms2/ground-truth.md:177`, `infra/README.md:230`
  - Setup docs: `infra/README.md:1-5`; scripts listed `infra/README.md:235-256`
  - Batch build VM (spot, stopped, not one of the four): `docs/ms2/ground-truth.md:174`

---

## 4. Containerized pipeline and CI

- **Headline:** One command brings up the whole stack
- **Body:**
  - A Dockerfile and uv pyproject per component; one compose file with profiles
  - `make up`, `make e2e`, `make smoke` run on fakes, no keys needed
  - CI runs 18 checks on every PR, including all 10 image builds
  - Data versions: build IDs and manifests, logged per query (no DVC)
  - Secrets live in `.env` on each VM, never in git
- **Brief:** Brief §2, containerized pipeline (Dockerfiles, pyproject per container, compose, run instructions, evidence, data versioning); also the presentation note on how containers get credentials.
- **Speaker notes:** Every Python component under src has its own pyproject and the services have a Dockerfile; common and tools are libraries inside other images. One docker-compose file defines every service, and each VM just turns on its profiles. make up starts the whole stack on a laptop with a scripted fake agent and fake search, so a grader needs no API key and no data; make sample builds a small real Rhode Island index from public data. CI runs lint and types, unit tests with a 70 percent floor, a PostGIS test, the frontend build, gitleaks over the full history, the ten Docker builds, an API contract check, and the end-to-end and smoke tests on the fake stack. We decided against DVC: each index build carries a manifest with checksums, and every query row in Postgres records the build ID, models and code version that produced it. Secrets sit in a root-only .env on each VM, typed in once through a script over IAP; the VMs reach the bucket through their own service accounts, so no key file exists. Two things are stubs today: probes and the MCP server.
- **Sources:**
  - Dockerfiles: `src/{agents,api,eval,frontend,index,ingest,labels,mcp,probes,search}/Dockerfile`, plus `infra/geo/Dockerfile`, `infra/pg-backup/Dockerfile` (ls of the repo)
  - pyproject per Python component; `common` and `tools` are libraries: `src/README.md:3-4`, `src/README.md:36-37`, `docs/ms2/ground-truth.md:434`
  - Compose profiles: `docs/ms2/ground-truth.md:181`, `docker-compose.yml:29-32`, `README.md:44`
  - `make up` / `e2e` / `smoke` / `sample`: `Makefile:30-33`, `Makefile:49-54`, `Makefile:59-60`; fakes default on in the laptop overlay: `infra/compose/laptop.yml:26`; "no keys, no data": `docs/ms2/README.md:95-97`, `docs/ms2/README.md:103-104`
  - `make sample` RI index k = 256: `docs/ms2/README.md:104-105`, `data/README.md:23-24`
  - 18 checks, job names: `.github/workflows/ci.yml:13-120` (checks, test, postgis, frontend, secrets, docker matrix of 10 at line 84, openapi, e2e, smoke); described in `docs/ms2/ci.md:34-46`
  - Coverage floor 70 %, currently 87.1 % (297 passed, 10 skipped): `docs/ms2/ci.md:39`
  - CI on every PR and push to `main`/`milestone*`: `.github/workflows/ci.yml:3-6`
  - Evidence: green run 39504705207 on `milestone2`: `docs/ms2/README.md:108-112`; build log with `run_id` `20261019T234323Z-79c7e579`: `docs/ms2/logs/build-aef-v1-2024-l40-k65536-20261019T2342Z.log:2`; sample run log: `docs/ms2/logs/sample-ri-k256.log`; live `query_runs` rows: `docs/ms2/logs/*-query-run.json`
  - No DVC, manifests + `query_runs` + `agent_traces`: `data/README.md:15-18`, `docs/ms2/ground-truth.md:702` (decision 17)
  - Data versions table: `data/README.md:8-13`
  - Secrets in `/opt/earthgrep/.env` (root, 600), `.env.example` lists names: `infra/README.md:117-131`, `.env.example:1`
  - gitleaks over full history in CI: `.github/workflows/ci.yml:70-76`, `README.md:82`
  - VMs run as their own service accounts: `infra/gcp/create.sh:49-56`, `infra/README.md:213-219`, `docs/ms2/ground-truth.md:202`
  - Stubs: `src/README.md:22-23`; `ingest`, `labels`, `eval` not in the MS2 path: `src/README.md:19-21`
  - Deploys manual (Linus, `deploy.sh`, read-only deploy key, no registry): `docs/ms2/ci.md:84-88`

---

## 5. Data and the "model"

- **Headline:** Our one fitted model is a k-means index
- **Body:**
  - AlphaEarth: 64 int8 numbers per 10 m patch, one layer per year
  - We use 2024 at 40 m: 5.35 billion cells for the contiguous US
  - Spherical k-means, k = 65,536, trained on a 20 M-cell sample
  - Search scores the centroids, scans the best clusters, merges cells into sites
  - No trained classifier in MS2: k-means is the baseline, probes come after
- **Brief:** Brief §4, data ingestion and preprocessing pipeline; baseline model with datasets, hyperparameters, model versions.
- **Speaker notes:** AlphaEarth gives every 10 meter patch a 64-number unit vector per year, stored as int8; we de-quantise each value as v over 127.5, squared, with its sign, and normalise. We read the 40 meter overview that's already in Google's files, which gives 5.35 billion cells for the contiguous US in 2024. The build fits spherical k-means with 65,536 clusters on a 20 million cell sample, then sorts every cell into one file pair per state, grouped by cluster. A query ranks the 65,536 centroids, scans the best clusters until it has read at least 0.4 percent of the region or 655,360 cells, keeps the top cells and merges neighbours into sites. The whole build took about three spot-VM hours and cost about five dollars. We train no classifier in MS2: the k-means is our baseline, and probes plus feedback come after MS2.
- **Team's stated reason (exact text):** Decision 8, "No probes / no ML training in MS2", by Linus: "keep MS2 simple; k-means is the baseline model for the rubric; probes + feedback after MS2" (`docs/ms2/ground-truth.md:693`). Also "We train no classifier in MS2 (ground truth decision 8)." (`docs/ms2/README.md:80`) and "no trained classifier in MS2; `probes` is a stub" (`src/README.md:43`).
- **Diagram suggestion:** the pipeline from `docs/ms2/index-build.md:12-23` (COG tiles, extract, k-means, assign, shard per state, index files).
- **Sources:**
  - 64-d int8 unit vectors per 10 m pixel per year, `-128` masked: `docs/ms2/ground-truth.md:61`, `README.md:14-15`
  - De-quantisation `(v/127.5)^2 · sign(v)` then normalise: `docs/ms2/model.md:24`, `docs/ms2/ground-truth.md:61`
  - 40 m = COG overview 2, mean of 4×4 re-normalised by Google: `docs/ms2/model.md:13`
  - 2024 only: `docs/ms2/ground-truth.md:47`, `data/README.md:10`
  - 5,353,701,161 cells kept: `docs/ms2/model.md:15`, `docs/ms2/index-build.md:65`
  - k = 65,536, objective in float64, HNSW assignment, stop rule: `docs/ms2/model.md:28-37`
  - 20,000,000 cell sample, seed 0: `docs/ms2/model.md:22-23`
  - Converged after 10 iterations (~70 s), exact objective 0.9672: `docs/ms2/model.md:56-58`
  - Centroid version `km-aef-v1-2024-l40-k65536-20261019T2342Z-s0-71f2376d3107`: `docs/ms2/model.md:39`
  - Build ID `aef-v1-2024-l40-k65536-20261019T2342Z`: `docs/ms2/index-build.md:3`
  - One file pair per state, grouped by cluster: `docs/ms2/index-build.md:6-8`
  - Search: rank centroids, scan max(0.4 %, 655,360 cells), top 20,000 cells, merge into sites: `docs/ms2/ground-truth.md:257`, `docs/ms2/search.md:42-53`
  - Why the 655,360 floor (MA recall 0.854 at 0.4 %, 1.000 with the floor): `docs/ms2/model.md:81`, `docs/ms2/model.md:87`
  - ~2.91 VM-hours, ~$5.06: `docs/ms2/costs.md:12`
  - Step timings: `docs/ms2/index-build.md:150-157`
  - Next iterations (concept averages, probes, k-means knobs): `docs/ms2/model.md:94-102`

---

## 6. Experiments and the decisions they drove

- **Headline:** Experiments showed the query matters more than the index
- **Body:** (a small table on the slide, one row per experiment: question, finding, decision)
  - Exp 1: cluster index matched exact search; compression not needed
  - Exp 2: every search method scored the same; the query is the bottleneck
  - Exp 3 to 5: 40 m nearly as good as 10 m; averaging seeds beats resolution
  - 20 Oct analysis: averaged seeds drift to "average Texas"; agent now re-seeds
  - Next: one search per seed, a probe from the seeds
- **Brief:** Brief §4, experiment logs with early results and the planned next iteration.
- **Speaker notes:** Experiment 1 asked whether we can search all of the US fast: a k-means index scanning 0.4 percent of cells gave the same answers as exact search, so we dropped the PCA and 4-bit compression ideas we had tested. Experiment 2 was a showdown of search methods on airports and solar farms, and they all landed at about 0.26 precision, which told us to work on the query instead. Experiments 3 to 5 built a 10 meter index and compared 10, 20 and 40 meters on 370 concepts: 40 meters lost only a little precision and costs fourteen times less storage, so we built 40. They also showed that averaging several examples helps far more than finer pixels, and that point labels poison seeds, so the agent uses outlines. On deadline day two live queries, solar in Texas and airports, failed; the analysis showed the averaged seed vector looked like average Texas rangeland. That gave us the seed rules and the re-seed step that went live before the freeze. The next iteration is one search per seed and a probe trained on the seeds, both measured against OpenStreetMap already.
- **Sources:**
  - Exp 1 (16,384 clusters, 0.4 % scan identical to exact, 87 ms; compression not needed): `docs/experiments.md:71`, `docs/experiments.md:86-92`, `docs/ms2/ground-truth.md:89`
  - Exp 2 (precision@50 ≈ 0.26 for every method; "the bottleneck is the query"): `docs/experiments.md:100`, `docs/ms2/ground-truth.md:91`
  - Exp 3 (10 m, 65,536 clusters, recall 0.996 at 0.1 %; float32 objective bug fixed with float64): `docs/experiments.md:108-112`, `docs/ms2/ground-truth.md:93`
  - Exp 4 (10 m beat 40 m only for parking; averaging helped more): `docs/experiments.md:125`, `docs/experiments.md:141`
  - Exp 5 (10 / 20 / 40 m: 0.171 / 0.167 / 0.163; probe best; point labels poison seeds): `docs/experiments.md:171`, `docs/experiments.md:157-167`, `docs/experiments.md:176`, `docs/ms2/ground-truth.md:109-114`
  - Decision 40 m, 14× less storage than 10 m: `docs/ms2/ground-truth.md:687` (decision 2)
  - Decision polygons over points: `docs/ms2/ground-truth.md:709` (decision 24)
  - Experiments proposed 20 m (D12, never decided): `docs/experiments.md:182`, `docs/decisions.md:146-148`; MS2 chose 40 m: `docs/ms2/ground-truth.md:661`
  - Query analysis ("average Texas", cos 0.87 to the TX mean): `docs/ms2/query-analysis-2026-10-20.md:23-35`, `docs/ms2/ground-truth.md:365`
  - Seed rules and re-seed live since #25: `docs/ms2/ground-truth.md:375-381`, `docs/ms2/ground-truth.md:712` (decision 27)
  - Next: multi-query (solar 0.06 to 0.30), probe (0.42 but unstable): `docs/ms2/ground-truth.md:383`, `docs/ms2/ground-truth.md:639-642`

---

## 7. Mock-up to app

- **Headline:** The app kept the mock-up's map-and-list shape
- **Body:** (two pictures side by side, little text)
  - Left: MS1 wireframe (submitted PDF, page 2)
  - Right: `docs/ms2/screenshots/app-05-site-golf-ma.png`
  - Kept: search box, agent steps, map of hits, ranked list, download
  - Added: the aerial photo the agent checked, with its verdict
  - Dropped for now: "built since 2020" (we index 2024 only)
- **Brief:** Brief §5, application mock-up and a working app skeleton with UI and backend interaction; refine the MS1 design.
- **Speaker notes:** In MS1 we drew a search box, a line saying what the agent did, a map of Texas with dots and a ranked list you could download. The built app has the same layout on a satellite map: the left column shows the agent's steps while it works, then the summary and the places best first, with CSV and GeoJSON download. The biggest change is the place card, which shows the aerial photo Haiku looked at and its verdict, because in MS1 the wireframe only said "an AI checked every hit"; now every card shows the photo Haiku checked and its verdict, and the check decides what we show. We dropped the "built since 2020" part of the query because MS2 indexes only 2024. Results arrive in two steps, a preliminary list after about half a minute and the checked list at the end, because a full query takes a minute. Alvin built the app against the API contract with a mock backend, and CI fails if the contract and the API drift apart.
- **Which screenshots:** `docs/ms2/screenshots/app-04-results-golf-ma.png` (results list and map) and `docs/ms2/screenshots/app-05-site-golf-ma.png` (place card with the checked photo). Do not use `app-01-landing.png`: that landing page was removed in #28. Do not use `docs/ms2/img/frontend-app-list.jpg` or `frontend-app.jpg` as "our app": they come from a local test backend that is not in the repo (`docs/ms2/frontend.md:10-12`).
- **Mock-up image:** no PNG of the MS1 wireframe exists in the repo. Crop it from `docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf` page 2 (right side of section 4, captioned "Wireframe: simplified UI").
- **Sources:**
  - Submitted wireframe contents (query "solar farms in Texas built since 2020", agent line, Texas map with dots, "30 solar farms found", Download results): `docs/milestones/ms1/Earthgrep-MS1-Submitted.pdf` page 2
  - Submitted PDF is the scope reference: `docs/decisions.md:102`, `docs/milestones/ms1/change-notes.md:11`
  - Built screen (steps while working, title, summary, CSV/GeoJSON, places best first, card with checked image, verdict, Yes/No): `docs/ms2/frontend.md:35-47`, `docs/ms2/ground-truth.md:275`
  - Layout kept from the earlier prototype: `docs/ms2/frontend.md:4-6`
  - Vision check was an ablation in MS1 design: `docs/milestones/ms1/proposal.html:315` ("Dashed boxes are ablations")
  - Haiku checks all top 100, every confirmed site shown: `docs/ms2/ground-truth.md:711` (decision 26)
  - 2024 only: `docs/ms2/ground-truth.md:47`, `docs/ms2/ground-truth.md:687`
  - Preliminary then final results: `docs/ms2/README.md:67-70`
  - Queue + events + polling because a query takes a minute: `docs/ms2/ground-truth.md:696` (decision 11)
  - Built against the contract with MSW mocks: `docs/ms2/frontend.md:76-80`, `docs/ms2/ground-truth.md:52`
  - CI contract and type checks: `docs/ms2/ci.md:41`, `docs/ms2/ci.md:44`
  - Screenshot list: `docs/ms2/integration.md:69-80`

---

## 8. What's next

- **Headline:** What's next (eyebrow: Upcoming)
- **Body:**
  - Password-protected dev site, then user accounts and per-user spend
  - Query optimisation: one search per seed, seeds that are the object itself, a probe trained on the seeds
  - User feedback on results to find better seeds and retrain the probe
  - Robust benchmarking: precision against OSM for more concepts and seed sets
  - Coarser 160 m and 320 m levels, more years, Europe
  - Images built in CI, deploys from CI, Secret Manager instead of .env files
- **Brief:** Brief §4 "planned next iteration"; presentation "what's next".
- **Speaker notes:** On the infrastructure side, we want a password-protected dev site next to the app; the shared password becomes user accounts, and the query log already stores cost per session, so per-user spend is mostly bookkeeping. The query analysis already measured the next search changes: one search per seed with the results interleaved, seeds that are the object itself such as runway points instead of aerodrome outlines, and a probe, a logistic regression trained on the seed cells against the background. The probe then learns from feedback: Experiment 5 retrained it on five rounds of twenty marked results and precision went from 0.145 to 0.20, so marks on results become the way to find better seeds. Today's benchmark is precision at 50 against OSM for two concepts, solar and airports, and the probe result swings between seed sets, so we need a wider benchmark before we trust any of these changes. After that come coarser levels for large objects like airports, other years, and more regions, plus images built once in CI, CI deploys and Secret Manager instead of the .env files.
- **Sources:**
  - Roadmap order (Linus): `docs/ms2/ground-truth.md:631-652`
  - Multi-query and probe with feedback: `docs/ms2/ground-truth.md:639-642`
  - dev.earthgrep.com, password protected: `docs/ms2/ground-truth.md:635`
  - Artifact Registry, CI deploys, Secret Manager: `docs/ms2/ground-truth.md:651`, `docs/ms2/ci.md:89-92`
  - Accounts and per-user spend (`query_runs` stores session, cost): `docs/ms2/ground-truth.md:636-637`
  - Seeds that are the object itself: `docs/ms2/ground-truth.md:640`
  - Feedback: 5 rounds of 20 marked results, 0.145 → 0.20: `docs/ms2/ground-truth.md:112`, `docs/ms2/ground-truth.md:642`
  - Benchmark today: precision@50 vs OSM, solar and airports, probe unstable across seed sets: `docs/ms2/ground-truth.md:383`, `docs/ms2/query-analysis-2026-10-20.md:120`; fold `eval` into a benchmark package: `docs/ms2/ground-truth.md:536`
  - 160 m / 320 m levels: `docs/ms2/ground-truth.md:646`; other years, Europe: `docs/ms2/ground-truth.md:650`
  - MCP: stub, "build or drop" after MS2: `src/README.md:23`, `docs/ms2/ground-truth.md:536` (left off the slide, see Open questions)

---

## 9. Live demo

- **Headline:** The live app answers in about a minute
- **Body:**
  - Type at app.earthgrep.com: "golf courses in Massachusetts"
  - Watch: plan, OSM seeds, photo checks of seeds, first pins
  - Then: one check per result, final list, open a place card
  - Expect first pins near 30 s, done near 66 s
- **Brief:** Brief §5, working app with UI and backend interaction; brief §2, evidence it works end to end.
- **What to point at, in order (events):**
  1. `status` and `plan`: the plan line ("Golf course in Massachusetts"), region US-MA, typical size.
  2. `tool` steps: the OSM lookup (359 golf course outlines in MA from PostGIS in about half a second), then the seed photo checks.
  3. `seeds`: how many seeds passed (about 30 last time).
  4. Preliminary `results`: pins appear on the map (about 30 s).
  5. `check` events: one per result as Haiku answers.
  6. Final `results` and `message`: the confirmed list, the summary text. Click one place to show the checked aerial photo and the verdict.
- **Speaker notes:** I'll type the query and we'll watch the left column. The first lines are the plan and the OpenStreetMap lookup, which comes from our own PostGIS on the Geo VM. Next it checks each seed on an aerial photo; only the ones that pass go into the query vector. The search itself takes about a third of a second for Massachusetts, so the first pins show up after about 30 seconds, and most of that time is OSM and the photo checks. Then each of the 100 results is checked, Haiku looking at a photo of each one that is not already a seed, and the final list shows the confirmed places first. If the summary says a slightly different count than the list, trust the list: the summary is model text.
- **Fallback if the live app fails:** show, in order, `docs/ms2/screenshots/app-03-running-golf-ma.png` (agent steps while running), `docs/ms2/screenshots/app-04-results-golf-ma.png` (map and list), `docs/ms2/screenshots/app-05-site-golf-ma.png` (place card). These were taken with the earlier agent that checked 25 results, so they show 25 places, not about 85; say so. Backup live queries that worked: "quarries in Pennsylvania", "solar farms in North Carolina". Avoid solar in Arizona or Texas and airports.
- **Sources:**
  - Event types `status`, `plan`, `tool`, `seeds`, `results`, `check`, `message`: `docs/ms2/ground-truth.md:271`, `docs/ms2/frontend.md:56-59`
  - Plan carries `typical_size_m`: `docs/ms2/README.md:56-57`
  - 359 outlines in ~0.5 s from PostGIS: `docs/ms2/README.md:60-61`
  - Seeds 31, first results 30 s, done 66 s, $0.13: `docs/ms2/README.md:73-75`, `docs/ms2/ground-truth.md:352`
  - Search 0.29 s for MA; time goes to OSM and ~35 s of image checks: `docs/ms2/ground-truth.md:356`
  - Summary can miscount (said 79, list had 77): `docs/ms2/ground-truth.md:616`
  - Screenshots and what they show: `docs/ms2/integration.md:69-80`; taken with the 25-check agent `800cc77`: `docs/ms2/integration.md:3`, `docs/ms2/integration.md:44-50`
  - Demo-safe queries and ones to avoid: `docs/ms2/ground-truth.md:614`, `docs/ms2/integration.md:87-90`
  - Rate limit 30 jobs per session per hour (enough for rehearsal plus demo): `docs/ms2/agent.md:37`

---

## Open questions

1. **VM screenshot is missing.** The brief's §1 deliverable is a screenshot of running instances. Nothing in `docs/ms2/img`, `docs/ms2/screenshots`, `infra/` or `docs/milestones/` is one; `docs/milestones/ms2/` does not exist; `docs/ms2/ground-truth.md:772` says it is "still to take". Only Linus has console access (`docs/ms2/ground-truth.md:225`). Who takes it, and does it go into the repo before grading even though the code is frozen?
2. **Which MS1 mock-up?** The lead pointed to `proposal.html` section 4, but the submitted PDF is the scope reference (`docs/decisions.md:102`) and its wireframe is different. `proposal.html:192-263` shows a seeds list, a "grid 320 · 80 · 10 m" parameter, a heatmap and "est. precision@100"; none of that was built. The submitted PDF page 2 (map + list + download) is much closer to the app. I used the submitted one. Confirm.
3. **Years in AlphaEarth.** `docs/CONTEXT.md:57` and the submitted PDF say 2017 to 2025; `docs/ms2/ground-truth.md:61` says 2017 to 2024. Ground truth should win, but CONTEXT names the 2025 release (Mar 2026). The slide says "one layer per year" and avoids the range. Which is right?
4. **"Compressed first pass plus exact re-rank."** The lead's slide list implies this is a design we use. Experiment 1 tested it and found it not needed (`docs/experiments.md:86-92`, `docs/ms2/ground-truth.md:89`); MS2 scans the best clusters exactly in int8. I wrote it that way. Confirm.
5. **Surnames on slide 1.** The README team table lists only "Alvin" and "Nic"; I took "Ekelund" and "Bohm" from `docs/milestones/ms1/change-notes.md:30` and the submitted PDF. Also `docs/ms2/ground-truth.md:45` says the startup is "in stealth: no public team names or claims". Fine for a TF deck, but do not post this deck publicly without asking Linus.
6. **MCP on slide 8.** The lead listed MCP as an MS3 item. The submitted PDF puts an MCP server in MS3, but the MS2 roadmap only says "build or drop `mcp`" (`docs/ms2/ground-truth.md:536`) and does not list it in Linus's roadmap (`docs/ms2/ground-truth.md:631-652`). I left it off. Add it back only if the team commits to it.
7. **Run behind the headline numbers has no raw log.** The 77-confirmed / 66 s / $0.13 golf run (#25 agent, `91495b9`) appears in `docs/ms2/agent.md:171` and ground truth, but `docs/ms2/logs/` has no `query_runs` file for it (ground truth says so at `docs/ms2/ground-truth.md:334`). The logged golf MA runs are the earlier 25-check ones. If the TF asks for evidence of the 66 s run, point at `query_runs` on eg-core (`infra/gcp/query-run.sh`).
8. **eg-app-sa permissions disagree.** `infra/README.md:217` says the App VM service account has "no storage role"; `docs/ms2/ground-truth.md:202` and `docs/ms2/agent.md:186` say create-only on `traces/` and read on `imagery/`. Ground truth wins; `infra/README.md` is stale.
9. **AEF source bucket.** Project `CLAUDE.md` says to read from the Source Cooperative HTTPS mirror; `data/README.md:10` and `docs/ms2/model.md:12` say the MS2 build read Google's bucket anonymously over HTTPS. I did not put a source on the slides. If asked, the MS2 docs say Google's bucket.
10. **`make sample` time.** `docs/ms2/README.md:105` says ~3 min; `docs/ms2/index-build.md:231` says about 1 min. Not on a slide.
11. **Stale lines elsewhere.** `docs/ms2/agent.md:41` still lists "`/` landing" (removed in #28). `docs/ms2/ci.md:57` counts 66 runs to 21:35 UTC while `docs/ms2/ground-truth.md:568` counts 77 runs to 22:10 UTC (different cutoffs, not a conflict). The `app-03-running-golf-ma.png` screenshot shows a tool error line ("unknown id 'osm:way/...'"), which the agent recovered from; be ready to explain it if it is shown.
12. **Password for the demo.** The demo needs the shared password. Linus's runbook reads it from `~/.config/earthgrep/app-password` (`docs/ms2/README.md:127`). Confirm the presenter has it, and do not show it on screen.

## Facts I checked but left out

- Exact cell count 5,353,701,161 (4,879,514,916 in states, 474,186,245 outside every state): `docs/ms2/model.md:15`
- Texas is the largest shard: 430 M cells, 31 GB: `docs/ms2/index-build.md:169`
- Recall@50 at the serving rule: MA 1.000, NJ 1.000, CT 0.998, RI 1.000 at ~55 ms: `docs/ms2/model.md:87`
- Live search server times: MA 286 ms, 8 western states 864 ms, all of CONUS 1.55 to 1.96 s: `docs/ms2/ground-truth.md:259`
- Index copy into eg-core: 385.5 GB in 8.0 min (807 MB/s): `docs/ms2/ground-truth.md:171`
- Per-VM costs: eg-core $0.435/h, App VMs $0.070/h each, eg-geo $0.466/h: `docs/ms2/costs-serving.md:11-23`
- Experiments 1 to 5 compute: about $117 of the $300 credit: `docs/experiments.md:210`
- PostGIS import: 2 h 8 min start to serving: `docs/ms2/ground-truth.md:409`
- OSM table sizes: 98,453,326 polygons, 62,620,026 lines, 48,070,430 points: `docs/ms2/ground-truth.md:402-404`
- CI history: 77 runs, 66 green, 2 red, 9 cancelled; both reds fixed before merge (#20 contract, #21 gitleaks false positive): `docs/ms2/ground-truth.md:568-570`
- Frontend tests: 55 Vitest tests: `docs/ms2/ci.md:41`
- Agent budgets: 40 steps, 300 images, $1, 420 s per job: `docs/ms2/ground-truth.md:322-325`
- Capacity: 8 jobs at once (4 per App VM); 5 parallel queries all finished, about 10 s slower: `docs/ms2/ground-truth.md:728`
- Rate limits: 30 jobs per session per hour, 300 per day: `docs/ms2/ground-truth.md:210`
- k-means objective curve per iteration (0.9536 to 0.9671): `docs/ms2/model.md:44-56`
- HNSW efSearch 24 for assignment, 0.99949 top-1 agreement: `docs/ms2/model.md:70`
- Golf works because 1 to 3 % of a state scores as high as a golf cell; TX solar 29 %, airports 50 %: `docs/ms2/ground-truth.md:373`
- Exp 5 feedback: 0.145 to 0.20 after 5 rounds of 20 marks: `docs/ms2/ground-truth.md:112`
- Earlier 25-check agent: golf MA done in 29 s for $0.057: `docs/ms2/integration.md:48`
- Imagery fix: same four queries from 179-233 s to 32-34 s: `docs/ms2/ground-truth.md:424`
- Anthropic key expires 18 Nov 2026: `infra/README.md:126`


---

# Slides 3 and 4 (infrastructure), drafted 20 Oct 2026 evening, replacing the old slide 3

# Infrastructure slides (replace the old "Where it runs")

## Slide A: "Where it runs"

**Eyebrow:** Brief §1: virtual environment setup

**Headline:** All user traffic enters through one outbound Cloudflare tunnel
(9 words. The current "Four VMs on GCP behind a Cloudflare tunnel" is also accurate. Mine adds the security point the TF will ask about.)

### Boxes

| Box | Sub-label | Container chips (compose name: role) |
|---|---|---|
| Browser | app.earthgrep.com | none |
| Cloudflare tunnel | DNS, TLS, 2 connectors | none |
| eg-app-1 | e2-standard-2 | `cloudflared`: outbound tunnel end · `api`: web app + API · `agents`: agent workers, 4 jobs |
| eg-app-2 | identical to eg-app-1 | same three chips |
| eg-core | n2d-standard-8, 385 GB index on local NVMe | `redis`: job queue, events · `postgres`: run logs, traces · `pg-backup`: nightly dump to GCS · `search-gate`: token check · `search`: index scan, seed vectors |
| eg-geo | n2d-standard-8, 500 GB SSD | `postgis`: US OpenStreetMap |
| Anthropic API | outside | Sonnet plans, Haiku checks images |
| NAIP aerial imagery | public COGs, Azure | none |
| GCS bucket | gs://earthgrep-dev-layers | none |
| Wikidata, Nominatim | optional, one small box | none |
| AlphaEarth COGs | optional, public | none |

**Left out**
- **`whoami`** is a temporary routing proof that the team plans to delete after MS2. It adds nothing to the architecture.
- **`index`** is the legacy MS1 service and only answers health checks. It does run on eg-core, because the `search` container waits for it to start. If the TF runs `docker ps` and asks, say it is health-only and due for removal.
- **No `frontend` chip.** The web app is built into the `api` image, so there is no separate container on the VMs.

### Arrows

| From | To | Label |
|---|---|---|
| Browser | Cloudflare | HTTPS |
| `cloudflared` on each App VM | Cloudflare | dials out (arrowhead toward Cloudflare; requests flow back down) |
| `cloudflared` | `api` | local only |
| App VMs | eg-core `redis`, `postgres` | VPC only: jobs + events |
| App VMs (`agents`) | eg-core `search-gate` | VPC only: search + token |
| App VMs (`agents`) | eg-geo `postgis` | VPC only: read-only OSM |
| `agents` | Anthropic API | plan + image checks |
| `agents` | NAIP | aerial chips |
| `agents` | Wikidata, Nominatim | seed lookups (optional) |
| `agents` | GCS | traces, NAIP index |
| eg-core | GCS | index copy, backups |
| eg-core `search` | AlphaEarth COGs | seed vectors (optional) |
| Admin laptop (small, dashed) | all VMs | IAP SSH: deploy, secrets (optional; it sets up Slide B) |

If you want port numbers on the internal arrows: App VMs reach eg-core on 6379, 5432 and 9200, and reach eg-geo on 5432.

**Caption:** Either App VM carries all traffic alone; all four cost about $25 a day.
(14 words)

---

## Slide B: "What runs on each machine" (cut from the deck on 21 Oct)

The table slide was dropped to shorten the deck; the diagram on "Where it runs" carries the VMs. Say lines 3 to 5 below (IAP, root-only `.env`, service accounts) out loud on the "One command brings up the whole stack" slide, since the brief asks how containers get credentials.

**Eyebrow:** Brief §1 and §2: VMs and the containerized pipeline

**Headline:** One compose file; each VM runs its own profile
(9 words)

| VM | Machine type | Containers | What it is for |
|---|---|---|---|
| eg-app-1, eg-app-2 | e2-standard-2 (2 vCPU, 8 GB) | cloudflared, api, agents | Web app, API, agent workers; two copies for failover |
| eg-core | n2d-standard-8 (8 vCPU, 32 GB) + 2×375 GB local NVMe | redis, postgres, pg-backup, search-gate, search | Job queue, run logs, search over the 385 GB index |
| eg-geo | n2d-standard-8 (8 vCPU, 32 GB) + 500 GB SSD | postgis | All US OpenStreetMap for seed lookups |

(The App VMs share a row, so this is a header plus three rows. Split eg-app-1 and eg-app-2 if you want four data rows.)

**Lines under the table**
1. One docker-compose.yml; VM overlays and profiles choose what each runs.
2. deploy.sh builds our images on the VM; databases use stock images.
3. No inbound internet ports; admins reach VMs only through IAP SSH.
4. Secrets: a root-only .env per VM, generated or typed once over IAP.
5. Bucket access comes from each VM's service account, not key files.

**Profile sentence (for line 1, or as a footnote):** The profiles behind line 1 are `data` + `search` on eg-core, `app` on the App VMs and `geo` on eg-geo.

**Correction to the brief for line 2.** Not every service is built from the repo. Six containers use stock images: redis, postgres, postgis, cloudflared, nginx for search-gate, and whoami. The images we build are api, agents, search, index, pg-backup and osm-tools.

The VM screenshot is not on the slide, because none exists (see Open points).

---

## Sources

**Machines and cost**
- Machine types, RAM and disks: `docs/ms2/ground-truth.md:171-173`. The create commands are `infra/gcp/create.sh:47,51,55`.
- 8 vCPU and 2 vCPU: `docs/ms2/ground-truth.md:203` ("8+2+2+8 = 20").
- Index of 385.5 GB on 2×375 GB NVMe RAID0: `docs/ms2/ground-truth.md:171`.
- eg-geo 500 GB pd-ssd: `docs/ms2/ground-truth.md:173`.
- About $25.4 a day for all four VMs: `docs/ms2/ground-truth.md:177`, `infra/README.md:230`.

**Tunnel and failover**
- Tunnel opened outbound, 2 connectors, no inbound port: `docs/ms2/ground-truth.md:145-146`, `infra/README.md:81-82`.
- Tunnel routes to `http://api:9000`: `infra/README.md:88`, `docs/ms2/ground-truth.md:208`.
- Failover, 20/20 requests served by the other App VM: `docs/ms2/ground-truth.md:172,231`, `infra/README.md:93-94`.

**Containers**
- Container table with ports and roles: `docs/ms2/ground-truth.md:183-195`.
- Live container list per VM: `docs/ms2/ground-truth.md:242-245`.
- Compose definitions in `docker-compose.yml`:
  - redis `:33-35`, postgres `:46-48`, pg-backup `:60-63`
  - agents, 4 jobs each: `:69-73`
  - cloudflared, outbound only: `:81-87`
  - postgis `:92-95`, whoami (temporary) `:120-127`
  - index `:129-134`; search depends on index: `:150`
- eg-core overlay: `infra/compose/core.yml:31-55`. App overlay: `infra/compose/app.yml:17-27`.
- api serves the built frontend: `docs/ms2/ground-truth.md:186`.
- whoami is temporary and due for removal: `infra/README.md:114-115`, `docs/ms2/ground-truth.md:188`.
- index is legacy and health-only: `docs/ms2/ground-truth.md:194`, `infra/README.md:27`.

**Network**
- VPC-only firewall rules and ports: `docs/ms2/ground-truth.md:200`, `infra/README.md:200-205`, `infra/compose/core.yml:3-4`, `infra/compose/geo.yml:3-5`.
- Read-only `osm_reader` role: `docs/ms2/ground-truth.md:195,234`.
- Inbound traffic is only IAP tcp:22: `docs/ms2/ground-truth.md:199`, `infra/README.md:207-208`.
- Ports probed from outside are unreachable: `docs/ms2/ground-truth.md:201`.

**Outside services**
- List of outside services: `docs/ms2/ground-truth.md:160-163`, `docs/ms2/README.md:38-39`.
- Sonnet plans and Haiku checks images: `docs/ms2/README.md:28`.
- NAIP is read directly from Azure COGs: `docs/ms2/ground-truth.md:161`.
- AlphaEarth COG reads happen in `search` on eg-core: `docs/ms2/ground-truth.md:258`.

**GCS traffic**
- Index copy at boot is done by the host startup script, not a container: `infra/README.md:62-72`, `infra/gcp/startup-core.sh:97`.
- Backups: `docker-compose.yml:60`, `docs/ms2/ground-truth.md:191`.
- App VM traces and NAIP index: `infra/gcp/iam.sh:48-60`.

**Profiles and deploys**
- Profiles: `docs/ms2/ground-truth.md:181`, `infra/gcp/vm/deploy-vm.sh:43-57`.
- `COMPOSE_FILE` lines: `infra/compose/core.yml:2`, `infra/compose/app.yml:2`, `infra/compose/geo.yml:2`.
- deploy.sh does fetch, checkout, build and up over IAP SSH: `infra/gcp/deploy.sh:2,17-27`, `infra/gcp/vm/deploy-vm.sh:5,114-116`, `docs/ms2/ground-truth.md:224`.
- Stock images: `docker-compose.yml:34,47,83,93,122` and `infra/compose/core.yml:48`.
- Built images: `docker-compose.yml:62,72,131,138,155`.

**Secrets**
- Secret names and how each is set: `docs/ms2/ground-truth.md:220`, `infra/README.md:119-131`, `.env.example:23-43`.
- The .env is mode 600 and linked as the repo `.env`, which compose reads: `infra/gcp/vm/deploy-vm.sh:32-33`, `docker-compose.yml:7-10`.

**Service accounts**
- Each VM runs as its own service account: `infra/gcp/create.sh:49,53,56`.
- Roles per account: `infra/gcp/iam.sh:2-6`, `docs/ms2/ground-truth.md:202`.
- pg-backup gets its token from the metadata server: `infra/pg-backup/Dockerfile:2`, `infra/pg-backup/backup.sh:11`.
- Nothing in `infra/` or `docker-compose.yml` sets `GOOGLE_APPLICATION_CREDENTIALS` (grep).

**Screenshot**
- Listed as still to take: `docs/ms2/ground-truth.md:772`, `docs/ms2/checklist.md:27`.
- `docs/milestones/ms2/` does not exist. `docs/ms2/screenshots/` holds only app-*.png. `docs/ms2/img/` holds only frontend figures.

### Disagreements between docs

1. **App VM service account.** `infra/README.md:217` says `eg-app-sa` has "no storage role". `infra/gcp/iam.sh:4-5,48-60` and `docs/ms2/ground-truth.md:202` say it can create objects under `traces/` and read under `imagery/`. I followed ground-truth and iam.sh, and the infra README is stale.
2. **App VM cost.** `infra/README.md:226` labels $0.140/h as "each". `docs/ms2/ground-truth.md:172` gives $0.070/h each, so the README row is the two VMs together. Totals agree.
3. **App VM commit.** `docs/ms2/README.md:4` says the App VMs run `91495b9` (#25). `docs/ms2/ground-truth.md:243` and `infra/README.md:28` say `3b0a099` (#28). This is not on the slides.
4. **Who reads AlphaEarth.** `docs/ms2/ground-truth.md:160-162` lists the AlphaEarth bucket among services "called by the workers". `docs/ms2/ground-truth.md:258` puts those reads in `search` on eg-core. I drew it from eg-core.
5. **PostGIS image.** `docs/ms2/ground-truth.md:501` calls `infra/geo/` a "PostGIS image". Compose runs stock `postgis/postgis:18-3.6` (`docker-compose.yml:93`), and `infra/geo/Dockerfile` builds the osm-tools import image (`infra/geo/Dockerfile:1-3`).

---

## Open points

- **The VM screenshot does not exist.** It is the brief's §1 deliverable (`CourseMaterials/Milestone 2 _ AC215.md:58-60`). No running-instances image is in the repo, and ground-truth line 772 lists it as "still to take". Only Linus has console access (`docs/ms2/ground-truth.md:225`). The filtered `gcloud compute instances list` in `infra/gcp/create.sh:61` would give a text version if a console capture is not possible.
- **"Not key files" is supported by code but stated in no doc.** VMs run as their service accounts, pg-backup uses the metadata-server token, and nothing sets a key path. I could not check the VMs themselves. Ask Linus to confirm before it goes on the slide.
- **The batch VM is left off both slides on purpose.** The CONUS index build ran with uv in a venv on the spot VM, not in a container (`src/index/vm/ms2-build.sh:22-26`). A compose `build` service exists (`docker-compose.yml:201-205`), but that run did not use it. If the TF asks whether the build is containerized, the honest answer is: same code, container available, but the big run used uv.
- **"VPC only" is enforced by more than the tag firewall.** `default-allow-internal` still exists, so each service also relies on internal-IP binding, pg_hba, passwords and the search token (`docs/ms2/ground-truth.md:200`). This is worth one spoken sentence if the TF asks.
- **Suggested spoken answer to the credentials question:** "Each VM has a root-only .env that is never in git. Shared passwords are generated by a script on the VM. The tunnel token and Anthropic key are typed once over IAP SSH as hidden input and never land in argv or logs. Containers read them as environment variables, and GCS access comes from the VM's own service account."
