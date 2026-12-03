# MS4: application design document

This is MS4 deliverable 1. It describes the app as it runs on `main` in December 2026. Every name in it is a file,
an endpoint or a table in this repository. Older design write-ups stay where they were: the MS1 proposal
([`docs/milestones/ms1/`](../milestones/ms1/)), the MS2 ground truth ([`docs/ms2/ground-truth.md`](../ms2/ground-truth.md))
and the agent design ([`docs/agent/README.md`](../agent/README.md)).

## 1. What the app does

A user types a kind of place in plain words, for example "golf courses in Rhode Island" or "solar farms built in
the Netherlands since 2021". Earthgrep answers with a map of matching places. An AI checks each place on an aerial
photo, and the user can ask follow-up questions in the same chat.

The search runs over Google DeepMind's AlphaEarth Foundations Satellite Embedding dataset (AEF): one 64-number
vector for each 10 m of land, for each year from 2017 to 2025. We train no foundation model. Our model is a k-means
cluster index over these vectors. LLMs plan the search and check the results. They never read the vectors.

## 2. UI wireframes and the main user flow

### 2.1 From wireframe to app

| Stage | Picture | What it showed |
|---|---|---|
| MS1 wireframe (Sep 2026) | [`docs/ms2/slides/ms1-wireframe.png`](../ms2/slides/ms1-wireframe.png) | query plan and seed places on the left, a heat map, a ranked result list with the estimated precision |
| MS2 app (Oct 2026) | [`docs/ms2/screenshots/`](../ms2/screenshots/) (`app-01` … `app-10`) | one query, one answer: landing page, running job, results map, one site |
| MS4 app (Dec 2026, `/app2`) | [`screenshots/`](screenshots/README.md) | a chat next to the map, result tiers, an image check per place, a year slider, files to download |

![MS1 wireframe](../ms2/slides/ms1-wireframe.png)

The MS1 idea stayed: words in, a map out, and a reason for every result. Three things changed. The query plan became
a chat, because users ask follow-up questions. The heat map became places with outlines, because users want to
open one place and look at it. The single precision number became a check per place (sure yes, likely, unsure,
likely no, sure no), because each place has its own aerial photo.

### 2.2 Screens of `/app2`

| Area | Component (`src/frontend/src/app2/`) | What the user sees |
|---|---|---|
| Sign-in | `src/frontend/src/pages/` | email and password, sign-up, password reset |
| Chat list | `ChatsPane.tsx` | earlier chats; open one to see its map again |
| Chat | `ChatPane.tsx`, `AgentTurn.tsx`, `StatusWord.tsx`, `ProcessPanel.tsx`, `FinalMessage.tsx` | the question, a live status word while the agent works, the steps, the answer |
| Map | `MapPane.tsx`, `placesLayer.ts`, `YearSlider.tsx` | MapLibre map with the places of the newest round, colour by check result, year slider for older imagery |
| Results | `ResultsPane.tsx`, `FindsCard.tsx`, `ResultPreview.tsx` | the places as a list, grouped by check result |
| One place | `PlaceDetail.tsx`, `ChipViewer.tsx` | the aerial photo the AI looked at, its verdict and a link to Google Maps |
| Files and account | `FileCards.tsx`, `AccountMenu.tsx`, `UsagePanel.tsx`, `ApiKeyPanel.tsx` | CSV, GeoJSON and PDF downloads; spend; API key |

Long calls show progress: the status word changes with each agent step, and places appear on the map as soon as a
round is checked. Errors and empty answers have their own states: a failed job says what failed and offers a retry,
a "can't answer" reply says why (for example, a region we do not cover), and a polling loop that loses the network
backs off and then stops with a message (`src/frontend/src/api/jobs.ts`, `neverStuck.test.ts`). The layout is made
for a desktop browser.

### 2.3 Main user flow

1. The user signs in (or signs up) at `/app2`.
2. The user types "golf courses in Rhode Island" and sends it.
3. The chat shows a status word ("Finding examples", "Searching", "Checking photos").
4. Places appear on the map, coloured by the AI check. The answer says how many were found and how sure.
5. The user opens one place and sees the aerial photo and the verdict.
6. The user asks a follow-up ("only the ones near the coast", "show me 2018"). The agent changes the same search.
7. The user downloads the places as CSV or GeoJSON.

## 3. Solution architecture

```mermaid
flowchart LR
  user([Browser]) -->|HTTPS| cf[Cloudflare tunnel]
  cf --> api["api: FastAPI /api/v1<br/>serves the web app"]
  api <-->|jobs and events| redis[(Redis)]
  api <-->|accounts, chats, results| pg[(Postgres)]
  redis --> agents["agents: arq workers<br/>agent loop v2"]
  agents -->|plan, answer| sonnet[Claude Sonnet]
  agents -->|photo checks| haiku[Claude Haiku]
  agents -->|"/v1/search, /v1/lr, /v1/change"| search["search: FastAPI<br/>k-means cluster index"]
  agents -->|example places, areas| postgis[(PostGIS: OpenStreetMap)]
  agents -->|chips| imagery[Aerial imagery providers]
  agents --> pg
  search --> nvme[(NVMe: hot regions)]
  search --> s3[(S3: index, change store, cold regions)]
```

| Component | Folder | Job | Runs on (AWS, `us-west-2`) |
|---|---|---|---|
| Web app | `src/frontend/` | chat, map, results, account | built into the `api` image |
| Public API | `src/api/` | accounts, sessions, jobs, chats, chips, files, usage, API keys | App VMs (Kubernetes on dev, Docker Compose on app) |
| Agent workers | `src/agents/` | the agent loop: one job per chat message | App VMs, 2 to 4 workers |
| Agent tools | `src/tools/` | OpenStreetMap, imagery router and chips, geocoding, Wikidata, polygons | inside the agent workers |
| Search service | `src/search/` | ranked places for a query vector, logistic regression, change search, polygon masks | search box (`im4gn.2xlarge`, ARM, NVMe; `i7ie.3xlarge` until 2 Dec 2026) |
| Index build | `src/index/`, `infra/aws/pipeline/`, `infra/aws/recluster/` | k-means training and cell assignment | SageMaker jobs |
| Shared library | `src/common/` | AEF decoding, regions, settings, run logs, job store, chat store, SQL migrations | everywhere |
| Data box | `infra/aws/data.py`, `infra/aws/osm/` | Postgres, Redis, PostGIS with OpenStreetMap | `r7i.xlarge` |
| Monitoring | `infra/aws/monitoring/` | Grafana, CloudWatch, CloudTrail, GuardDuty | ops |

The browser only talks to the public API. Only the agent workers hold the token for the search service. The LLMs
only see text, tool results and photos. The vectors stay inside the search service.

## 4. Technical architecture

| Layer | Technology | Why |
|---|---|---|
| Frontend | Vite, React 19, TypeScript, MapLibre GL, Tailwind; Vitest; ESLint and Prettier | a map-first single-page app; types generated from the OpenAPI spec (`npm run gen:api`) |
| API | Python 3.14, FastAPI, pydantic, asyncpg | one typed spec (`docs/ms2/api/openapi.yaml`, OpenAPI 3.1) checked against the code in CI |
| Jobs | Redis + arq | a search takes 30 to 200 s, so it is a job the browser polls, not one long request |
| Agent | Anthropic Messages API: Sonnet plans and answers, Haiku checks photos | each call goes through a meter and writes one `llm_calls` row with its cost |
| Search | FastAPI, NumPy, memory-mapped cluster files | a query reads only the clusters whose centroids match it |
| Model | k-means (k = 65,536) over 40 m AEF vectors, trained on SageMaker | a cheap, exact-enough index; retrained once a year with a quality gate |
| Data | S3, NVMe on the search box, Postgres 16, PostGIS 18 | hot regions on NVMe, cold regions and older years in S3 |
| Packaging | uv workspace (one `pyproject.toml` per component), Docker images built from the repo root, Docker Compose | `make up` starts everything on one laptop |
| Infrastructure | Pulumi (Python), k3s, Cloudflare tunnel and Access | everything as code; no inbound port open to the internet |
| Quality | ruff, ty, pytest with coverage (floor 70 %), gitleaks, oasdiff, GitHub Actions | see [`docs/testing.md`](../testing.md) |

Design patterns we use:

- **Job queue with event polling.** `POST /jobs` returns 202 at once. The worker writes events with a sequence
  number, and the browser asks for `GET /jobs/{id}?after=<seq>`. Only `src/frontend/src/api/jobs.ts` knows that
  events come by polling, so a switch to Server-Sent Events would change one file.
- **Tools with gates.** The agent can only act through tools. Code checks the rules before a tool runs (for example
  "at least 3 examples before a search") and answers a refusal as a normal tool result (D30).
- **Interfaces and fakes.** `src/agents/earthgrep_agents/v2/api.py` defines the interfaces; `fakes.py` gives an
  in-memory version of each. The laptop stack and the tests use the fakes and a scripted model, so they need no
  API key and no AWS.
- **One settings object.** `earthgrep.config.Settings` (pydantic-settings) reads every `EARTHGREP_*` variable.
- **Contract first.** The OpenAPI file is the contract between the frontend and the API. CI fails when they differ.

## 5. Data flow

```mermaid
flowchart TB
  subgraph offline["Offline (once a year, or monthly for OSM)"]
    aef["AEF COGs<br/>Source Cooperative mirror"] --> train["SageMaker: k-means training<br/>quality gate, model registry"]
    train --> assign["Cell assignment per region<br/>(cluster files, 40 m and 320 m)"]
    aef --> history["Change store build<br/>(cells that changed, 2017-2025)"]
    assign --> s3[(S3 data bucket)]
    history --> s3
    s3 -->|hot regions| nvme[(Search box NVMe)]
    geofabrik["Geofabrik OSM extracts"] -->|osmium import| postgis[(PostGIS)]
  end
  subgraph online["Online (one chat message)"]
    q["User question"] --> api["API: job row, chat row"]
    api --> agent["Agent worker"]
    agent -->|examples by OSM tag| postgis
    agent -->|example vectors, query vector| search["Search service"]
    search --> nvme
    search -->|cold regions, older years| s3
    search -->|ranked places| agent
    agent -->|chip per place| imagery["Imagery router: NAIP, national orthophotos, Esri Wayback, Sentinel-2"]
    imagery -->|photo| haiku["Haiku check"]
    haiku -->|verdict| agent
    agent -->|events, places, labels| pg[(Postgres)]
    pg --> api2["API: events and results"]
    api2 --> map["Map in the browser"]
  end
```

Preprocessing is done once, offline. The AEF values are int8; we de-quantise them with `((v/127.5)**2) * sign(v)` and
treat `-128` as masked (`src/common/earthgrep/aef.py`). The COG overviews give the 40 m and 320 m layers without our
own pooling code. Training and evaluation are in [`docs/ms5/recluster.md`](../ms5/recluster.md) and
[`docs/ms3/README.md`](../ms3/README.md#3-ml-pipeline).

## 6. Sequence diagram: one search

```mermaid
sequenceDiagram
  actor U as User
  participant W as Web app
  participant A as API
  participant R as Redis
  participant G as Agent worker
  participant L as Claude (Sonnet, Haiku)
  participant S as Search service
  participant O as PostGIS (OSM)
  participant P as Postgres

  U->>W: "golf courses in Rhode Island"
  W->>A: POST /api/v1/jobs
  A->>P: chat, user message, empty agent message
  A->>R: queue run_job(job_id)
  A-->>W: 202 job_id
  loop every 0.5 to 2 s until done
    W->>A: GET /api/v1/jobs/{id}?after=seq
    A->>R: events after seq
    A-->>W: new events (status, places, answer)
  end
  R->>G: run_job(job_id)
  G->>L: plan (Sonnet)
  L-->>G: tool call set_scope(Rhode Island)
  G->>O: find example golf courses (leisure=golf_course)
  G->>L: check each example on a photo (Haiku)
  G->>S: POST /v1/vectors, then POST /v1/search
  S-->>G: ranked places
  G->>L: check each place on a photo (Haiku)
  G->>P: places, labels, rounds, llm_calls
  G->>R: events: show places, final answer
  G->>L: write the answer (Sonnet)
```

The MS2 version of this flow, with logs of real runs, is in [`docs/ms2/README.md`](../ms2/README.md).

## 7. API contract summary

Spec: [`docs/ms2/api/openapi.yaml`](../ms2/api/openapi.yaml) (OpenAPI 3.1, version 1.6.0, changelog at the top).
`make openapi` checks the code against it. Every `POST` needs the header `X-Earthgrep-Client`. All paths are under
`/api/v1`.

| Method and path | Request | Response |
|---|---|---|
| `GET /health` | none | `{status, search, layer, build_id, version}` |
| `POST /session` | `{email, password}` | sets the session cookie |
| `POST /session/signup`, `/session/forgot`, `/session/verify` | email, password, token | account created, reset mail sent, email verified |
| `GET /concepts`, `GET /regions` | none | what can be searched, and where |
| `POST /jobs` | `{text, conversation_id, client_msg_id}` | 202 `{job_id, …}` |
| `GET /jobs/{job_id}?after=` | sequence number | `{status, last_seq, events[]}` |
| `POST /jobs/{job_id}/cancel`, `/replay` | none | job stopped, events sent again |
| `GET /chats`, `GET /chats/{chat_id}` | none | chat list; one chat with its messages, searches and places |
| `GET /chats/{chat_id}/files/{file_id}` | none | CSV, GeoJSON or PDF |
| `GET /chips/{chip_id}` | none | the aerial photo the AI checked (JPEG) |
| `GET /steps/{step_id}` | none | one agent step, for the process panel |
| `GET /usage` | none | spend this month |
| `GET`/`POST`/`DELETE /api-key`, `POST /agent/messages`, `GET /agent/messages/{id}` | key, text | the agent for scripts, with an API key ([`docs/api-keys.md`](../api-keys.md)) |
| `/invites…`, `/users…` | admin only | invites and user management |

The internal search service (`/v1/search`, `/v1/vectors`, `/v1/change`, `/v1/lr`, `/v1/scopes`, `/v1/sample`) is
described in [`docs/ms3/README.md`](../ms3/README.md#5-api).

## 8. Code organization

The repository separates frontend, backend and data science code by folder. Each Python component is a package of
one uv workspace with its own `pyproject.toml`, `README.md`, `tests/` and, if it runs as a service, `Dockerfile`.

| Kind | Folders | Notes |
|---|---|---|
| Frontend | `src/frontend/` | npm project; imports only the generated API types |
| Backend services | `src/api/`, `src/agents/`, `src/tools/`, `src/search/` | FastAPI services and the agent worker |
| Shared library | `src/common/` (package `earthgrep`) | imported by every Python component; components never copy helpers |
| Data science and model | `src/index/` (k-means build), `infra/aws/pipeline/` (SageMaker pipeline), `experiments/` (finished research), `src/probes/`, `src/eval/` (MS1 research) | `experiments/` is never imported by `src/` |
| Infrastructure | `infra/aws/` (Pulumi), `infra/k8s/`, `infra/compose/`, `docker-compose.yml` | one compose file for every container |
| Tests and scripts | `src/*/tests/`, `src/frontend/src/**/*.test.ts(x)`, `scripts/` (end-to-end, smoke, contract) | see [`docs/testing.md`](../testing.md) |
| Docs | `docs/` | decisions in [`docs/decisions.md`](../decisions.md) |

How to run all of it on one machine: [`README.md`](README.md#run-it-locally).
