# Earthgrep MS2: what runs, how it works, how to run it

**Live:** https://app.earthgrep.com (closed preview: shared password). State at the MS2 freeze (20 Oct 2026, 21:00 UTC):
`milestone2` @ `91495b9` (#25) on both App VMs, `500c56f` (#24) on the Core VM, OSM from PostGIS on the Geo VM.
Integration log with the browser test, screenshots and the parallel run: [integration.md](integration.md). The whole
MVP in one file (architecture, code, numbers, decisions, roadmap): [ground-truth.md](ground-truth.md). Slides for the TF
presentation: [slides/index.html](slides/index.html) (open in a browser, arrow keys; speaker notes and sources in [slides/notes.md](slides/notes.md)).

## What Earthgrep is

A search engine for the physical world. You type a kind of place ("golf courses in Massachusetts", "quarries in
Pennsylvania") and get a map of the places in the contiguous US that look most like it in satellite data, each with an
aerial image and a verdict from an image check.

It does not train a foundation model. Every 40 m × 40 m cell of the US carries Google's AlphaEarth embedding for 2024
(64 numbers per cell, 5.35 billion cells). A query becomes a vector: an agent finds a few known examples (from
OpenStreetMap, Wikidata or the web), looks at their aerial images, and averages the embeddings of the ones that pass.
The index returns the cells whose embeddings are most similar, merged into sites; the agent checks the top sites'
images and writes the answer.

## Architecture as built

```
Browser ──HTTPS──> Cloudflare tunnel "earthgrep-app" (app.earthgrep.com; 2 connectors)
                     │
       ┌─────────────┴─────────────┐
   eg-app-1                    eg-app-2            e2-standard-2 each, identical:
   api (FastAPI :9000)         api                 api: /api/v1 + the web app (src/frontend, built into the image)
   agents (arq worker ×4)      agents              agents: Claude Sonnet 5.5 orchestrator + Haiku 5.5 image checks
       └─────────────┬─────────────┘
                     │ VPC only
   eg-core (n2d-standard-8, local NVMe)            eg-geo (n2d-standard-8, 500 GB pd-ssd)
   redis: job queue, events, chips, limits         PostGIS: all US OpenStreetMap (98 M polygons,
   postgres: query_runs, agent_traces                       63 M lines, 48 M points), read-only role
   search-gate :9200 → search → index              
   (CONUS 2024 40 m, k-means k = 65,536,
    one file pair per state)
                     │
   outside GCP: NAIP aerial imagery (direct COG reads, Azure), Anthropic API, Wikidata, Nominatim,
                GCS bucket gs://earthgrep-dev-layers (index builds, traces, NAIP footprint index, backups)
```

| Part | Code | Write-up |
|---|---|---|
| Index (40 m, k-means, state shards) | `src/index` | [index-build.md](index-build.md), [model.md](model.md), [costs.md](costs.md) |
| Search service (`/v1/search`, `/v1/vectors`) | `src/search` | [search.md](search.md) |
| Agent tools (OSM, geocoding, Wikidata, NAIP chips) | `src/tools` | [tools.md](tools.md), [imagery.md](imagery.md), [geo.md](geo.md) |
| Public API, job queue, agent | `src/api`, `src/agents`, `src/common/earthgrep/jobs.py` | [agent.md](agent.md), [agent-contracts.md](agent-contracts.md) |
| Web app | `src/frontend` | [frontend.md](frontend.md), [frontend-contract.md](frontend-contract.md), [api/openapi.yaml](api/openapi.yaml) (1.1.0) |
| Machines, tunnel, secrets, deploys | `infra/`, `docker-compose.yml` | [infra/README.md](../../infra/README.md), [costs-serving.md](costs-serving.md) |

## How a query flows

1. **Browser → API.** `POST /api/v1/jobs` with the text. The API checks the session cookie and rate limits, writes the
   job to Redis and enqueues it; it answers at once with a `job_id`. The browser then polls
   `GET /api/v1/jobs/{id}?after=N` and draws each new event (status, plan, tool steps, seeds, results, checks).
2. **Plan.** A free agent worker on either App VM takes the job. Claude Sonnet 5.5 sets the plan: what to look for,
   which states, the typical size of one place (`typical_size_m`).
3. **Seeds.** The agent looks for 30–40 candidates so that 20–30 pass the image check, preferring outlines that
   are the object itself (a course, a pit, panel rows; paved runway points for airports). `find_osm_places` asks
   PostGIS on `eg-geo` for matching OSM places (for example `leisure=golf_course` in
   US-MA: 359 outlines in ~0.5 s); Wikidata, geocoding or web search when OSM has nothing.
4. **Look.** `inspect_places` reads a NAIP aerial image for each candidate straight from the public COGs and asks
   Claude Haiku 5.5 a yes/no question. Only places that pass become seeds.
5. **Search.** `seed_vector` averages the seeds' embeddings (`/v1/vectors` on `eg-core`; the agent re-seeds if the
   seeds disagree); `similarity_search` scores the 65,536 cluster centroids, reads the best clusters of the chosen
   states and merges the top cells into 100 sites (`/v1/search`, 0.2–0.4 s per state, 1.6–2.0 s for all of CONUS).
   Seeds are not excluded: a site that is a seed is marked and counts as confirmed. A preliminary `results` event goes
   to the browser.
6. **Check and finish.** All 100 sites get the same image check (one `check` event each; seeds need no new image);
   the agent shows every confirmed site, then the uncertain ones, and writes the summary. Final `results`, `message`, `status: done`. The job is logged in Postgres (`query_runs`) and
   its full trace goes to `gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job>.jsonl.gz`.

Typical numbers on 20 Oct 2026 (golf courses in MA): with the current agent (`91495b9`) 31 seeds, 100 checks, 77
confirmed + 8 uncertain shown, first results after 30 s, done after 66 s, $0.13; with the earlier 25-check agent
(`800cc77`) done after ~30 s for ~$0.06 (see [agent.md](agent.md) and [integration.md](integration.md)).

## Model, experiments and mock-up

- **Baseline model:** the k-means clustering of the 2024 embeddings (dataset, hyperparameters, objective curve,
  verification, next iterations): [model.md](model.md). We train no classifier in MS2 (ground truth decision 8).
  <!-- link to the baseline + experiments write-up goes here -->
- **Experiments:** Experiments 1–5 (14–18 Oct) in [`docs/experiments.md`](../experiments.md), the index build and
  its verification in [index-build.md](index-build.md), the query analysis in
  [query-analysis-2026-10-20.md](query-analysis-2026-10-20.md).
- **Mock-up → app:** the MS1 mock-up is section 4 of the MS1 proposal
  ([submitted PDF](../milestones/ms1/Earthgrep-MS1-Submitted.pdf), [HTML](../milestones/ms1/proposal.html)); the app
  built from it is in [screenshots/](screenshots/) and [frontend.md](frontend.md).

## Running it

### On a laptop (Docker + uv, no keys needed)

```bash
make sync            # Python 3.14 workspace
make up              # whole stack with a fake agent and fake search (no keys, no data): http://localhost:9000, password "dev"
make e2e             # the same stack, one query through the public API, query_runs row checked, stack down
make smoke           # compose health check, as in CI
make test            # unit tests (fake Anthropic client, fake tools, fake search)
make openapi         # FastAPI's spec vs docs/ms2/api/openapi.yaml (needs Docker)
make sample          # optional: build the Rhode Island sample index from public data into data/sample
```

The laptop stack runs on fakes (scripted LLM, fake tools, fake search), so it needs no keys and no data; `data/sample`
is empty in git. `make sample` builds a real Rhode Island index (k = 256) from public data, ~3 min
([log](logs/sample-ri-k256.log)). To try the real agent locally, set `EARTHGREP_FAKES=0` and an `ANTHROPIC_API_KEY` in
`.env` (never commit it) and see [agent.md](agent.md).

**Evidence that it runs:** CI starts this stack on every pull request and every push to `milestone2`: the "end-to-end
(fake agent)" job runs `make e2e` (login, one query, poll to done, `query_runs` row and trace checked) and the
"compose smoke test" job runs `make smoke`. Example: the green run on `milestone2` after #30,
[actions/runs/39504705207](https://github.com/lHabetha/WorksOnMyMachine/actions/runs/39504705207); all runs:
[ci.md](ci.md). Live runs through the real system are in [logs/](logs/) (each `*-query-run.json` is a `query_runs` row).

### In the cloud (`infra/gcp`, Linus deploys)

Needs the gcloud configuration `earthgrep` (project `earthgrep-dev`) and IAP SSH access. All scripts source
`infra/gcp/config.sh`, which also forces IPv4 for gcloud.

```bash
infra/gcp/deploy.sh eg-core milestone2           # pull, build, up; check search health
infra/gcp/deploy.sh eg-app-1 milestone2          # then check https://app.earthgrep.com/api/v1/health
infra/gcp/deploy.sh eg-app-2 milestone2          # keep both App VMs on the same commit
infra/gcp/connect-geo.sh milestone2              # osm_find → PostGIS on eg-geo (rollback: --rollback)
infra/gcp/set-secret.sh ANTHROPIC_API_KEY        # secrets: hidden input, onto every App VM, never in git
infra/gcp/query-run.sh --last 5                  # the newest query_runs rows
python3 scripts/e2e_query.py https://app.earthgrep.com "golf courses in Massachusetts" \
  --ipv4 --password-file ~/.config/earthgrep/app-password --out events.jsonl
```

Creating the VMs from scratch, the tunnel, firewall, service accounts and costs: [infra/README.md](../../infra/README.md).

## Everything in this folder

| File | What |
|---|---|
| [ground-truth.md](ground-truth.md), [overview.pdf](overview.pdf) | the whole MVP in one file (architecture, code, numbers, decisions, roadmap), and a 4-page summary; state at the MS2 freeze |
| [checklist.md](checklist.md) | the MS2 submission checklist (Luca, 19 Oct): deliverables mapped to files and verify commands; written before the freeze, so some paths and ports predate the live system |
| [ci.md](ci.md) | CI/CD and the development process: the 18 CI checks, branch → PR → green → squash merge, the GitHub Actions history, what is not automated yet |
| [integration.md](integration.md) | 20 Oct integration: merges, deploys, PostGIS switch, browser test, parallel run |
| [agent.md](agent.md) | API, queue, agent loop, models, budgets, costs, traces, known limits |
| [agent-contracts.md](agent-contracts.md) | internal contracts between agent, tools and search |
| [api/openapi.yaml](api/openapi.yaml) | public API contract (1.1.0-ms2), checked in CI with oasdiff |
| [frontend.md](frontend.md), [frontend-contract.md](frontend-contract.md) | the web app and its contract with the API |
| [index-build.md](index-build.md), [model.md](model.md) | the CONUS 2024 40 m k-means index |
| [search.md](search.md) | search service, recall and latency |
| [tools.md](tools.md) | the agent's tools library |
| [imagery.md](imagery.md) | direct NAIP reads, before/after evaluation, stuck-job sweeper |
| [geo.md](geo.md) | Geo VM: PostGIS with all US OSM |
| [costs.md](costs.md), [costs-serving.md](costs-serving.md) | build and serving costs |
| [logs/](logs/) | raw logs of every run cited in these files (`integration-*.txt` for 20 Oct) |
| [screenshots/](screenshots/) | the web app on app.earthgrep.com, 20 Oct |
| [img/](img/) | figures used by the docs |
