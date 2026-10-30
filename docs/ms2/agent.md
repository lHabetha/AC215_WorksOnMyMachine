# MS2: public API, job queue and the search agent

What runs behind `https://app.earthgrep.com/api/v1`: the API that the frontend
talks to, the Redis job queue, and the agent workers that answer each query with Claude, OpenStreetMap, aerial
imagery and the vector search on `eg-core`. Contracts: `docs/ms2/api/openapi.yaml` (public API),
`docs/ms2/frontend-contract.md` (section 4: jobs, events, errors) and `docs/ms2/agent-contracts.md` (internal).

## Architecture

```
Browser ──HTTPS──> Cloudflare tunnel ──> api (FastAPI, :9000, on eg-app-1 and eg-app-2)
                                          │  POST /api/v1/jobs: write job:{id} + first event, enqueue run_job(id)
                                          │  GET  /api/v1/jobs/{id}?after=N: events with seq > N (polling)
                                          ▼
                                   Redis on eg-core (arq queue earthgrep:jobs, job store, rate limits, chips)
                                          ▲
                     agents (arq worker, 4 jobs at a time, on each App VM) ── one job = one harness run:
                        Claude Sonnet 5.5 (orchestrator) ── tools ── Claude Haiku 5.5 (vision checks, parallel)
                        │ earthgrep_tools: OSM (PostGIS on eg-geo; Overpass fallback), geocoding, Wikidata,
                        │                  NAIP chips (direct COG reads)
                        │ Anthropic server tools: web_search, web_fetch
                        │ search service on eg-core :9200: /v1/vectors (seed embeddings), /v1/search (index)
                        └─> Postgres on eg-core: one query_runs row per job
```

- **The API never waits for an agent.** `POST /jobs` answers in milliseconds with a `job_id`; any worker on any App VM
  picks the job up. The browser polls every 0.5–2 s. A busy worker hands a just-queued job back once (arq `Retry`, 1.5 s), so an idle
  worker on the other VM takes it. Events are append-only and numbered (`seq`), so a poll with
  `?after=last_seq` returns only what is new, and two API copies serve the same job identically.
- **Job store** (`src/common/earthgrep/jobs.py`): `job:{id}` hash, `job:{id}:events` list, `idem:{session}:{client_msg_id}`,
  `chip:{chip_id}`, all expiring after 24 h. `append_event()` is a Lua script: the seq is taken and the event pushed in
  one atomic step, so parallel writers (the vision checks) cannot reorder events.
- **Session gate** (`src/api/earthgrep_api/session.py`): one shared password, stored only as an argon2id hash
  (`EARTHGREP_APP_PASSWORD_HASH`). A correct password sets the HttpOnly, Secure, SameSite=Lax cookie `eg_session` (7
  days): a random session id signed with `EARTHGREP_SESSION_SECRET` (the same secret on both App VMs, so either one
  accepts it). Jobs belong to the session that created them: another session gets 404, never 403.
- **Rate limits** (Redis, fixed windows): 30 jobs per session per hour, 300 jobs per day in total, 10 password tries per
  IP per 10 minutes (IP from `CF-Connecting-IP`; the API is only reachable through the tunnel). Every POST/DELETE
  needs the header `X-Earthgrep-Client`.
- **Frontend**: the API image builds `src/frontend` (Alvin's web app, #21) and serves `dist/` with an
  `index.html` fallback for client-side routes: `/` landing, `/try` password, `/app` search. Live on both App VMs since
  20 Oct 2026 (`800cc77`). The old test page (`src/api/earthgrep_api/placeholder.html`) is only used when the image has
  no `src/frontend`.
- **Contract check**: `scripts/check_openapi.sh` (CI job "API contract") exports FastAPI's spec and runs
  `oasdiff breaking` against `docs/ms2/api/openapi.yaml`, and fails if a contract path or schema is missing.

## The agent (`src/agents`)

`earthgrep_agents.harness.Harness` is our own loop on the Anthropic Messages API (no SDK tool runner, no Claude Code):

1. **Plan** (`set_plan`): concept, label, regions (state ids, default all of CONUS), k. → `plan` event.
2. **Seeds**: 30–40 candidates so that 20–30 pass the check, usually `find_osm_places` (polygons preferred), else
   `wikidata`, `geocode`, web search. Seed rules (from [query-analysis-2026-10-20.md](query-analysis-2026-10-20.md)):
   the outline must be the object itself, not a fence or parcel around it; airports use paved runways as points; if
   the seeds disagree (mean pairwise cos below ~0.75) or fewer than ~1 in 5 results confirm, re-seed once.
3. **Look and keep**: `inspect_places` fetches a NAIP chip per candidate and asks the vision model a yes/no question;
   the orchestrator only sees verdicts. `seed_vector` refuses candidates that were not inspected and drops rejected ones. Chips are stored in Redis and served at `GET /api/v1/chips/{chip_id}`.
4. **Seed vector**: `seed_vector` → search `/v1/vectors` (polygons: mean of up to 25 cells inside); the harness averages
   and normalises them and returns only statistics (valid seeds, similarity of each seed to the mean). → `seeds` event.
5. **Search**: `similarity_search` → `/v1/search` with no `exclude` list (since 20 Oct): a result inside a seed's outline, or within 200 m of its point, is that seed and is confirmed without a new image. → preliminary `results` event.
6. **Inspect results**: `inspect_places` on all result site ids (k_sites 100 by default, so up to 100 checks). → one `check` event per site. `finish` always shows every confirmed site of the last search, even ones the model left out.
7. **Finish**: the model picks and orders the sites and writes the summary. → final `results` event (it `replaces` the
   preliminary one; each site carries `verification` and `details.chip_id`), `message`, `status: done`.

Tools the orchestrator sees: `set_plan`, `find_osm_places`, `geocode`, `wikidata`, `web_search` and `web_fetch`
(Anthropic server tools, versions `web_search_20260318` / `web_fetch_20260318`), `inspect_places`, `view_place`,
`seed_vector`, `similarity_search`, `finish`. `set_plan` is an addition to the contract's list, so the `plan` event is
structured data rather than parsed text.

**Prompt and caching.** The system prompt and the tool list are static, so they are a stable cached prefix; the
request also sets top-level `cache_control`, which moves the cache breakpoint to the end of the conversation on every
turn. History is append-only: assistant content goes back unchanged (thinking blocks included) and tool results
are new user turns, so nothing earlier ever changes.

**Untrusted content.** Everything from web pages, OSM, Wikidata, geocoders and images is data. The system prompt says
so and tells the model to ignore instructions found in it; the user's query is wrapped in `<user_query>` tags. The
tools are read-only (they can look things up, never write or send anything), and no secret ever enters the model's
context: the Anthropic key, search token and database passwords live only in the worker's environment.

**Models (ids in use, checked with the Models API `GET /v1/models` on 20 Oct 2026).**

| Role | Setting | Model id | Notes |
|---|---|---|---|
| Orchestrator | `AGENT_MODEL` | `claude-sonnet-5-5` | effort `medium`, adaptive thinking (always on for this model), server-side refusal fallback `fallbacks: "default"` (dropped if the API rejects it) |
| Vision checks | `VISION_MODEL` | `claude-haiku-5-5` | listed by the Models API (created 7 Oct 2026), image input supported; thinking `disabled` for the short JSON verdict |
| Vision fallback | `vision_fallback_model` | `claude-haiku-4-5` | used for the rest of a job only if the API answers 404 for `claude-haiku-5-5` |

An earlier draft of this branch defaulted to Haiku 4.5 because Haiku 5.5 was missing from our model reference; the
Models API lists it, so the contract's choice stands.

### Budgets (enforced in code, per job)

| Setting | Default | What happens |
|---|---|---|
| `AGENT_MAX_STEPS` | 40 | orchestrator calls; at 38 the model is told to finish, at 40 the harness finishes |
| `AGENT_MAX_IMAGES` | 300 | chips checked; `inspect_places` checks only what fits and reports the rest as not checked |
| `AGENT_MAX_USD` | 1.00 | from each response's `usage` at list prices; at 85 % the model is told to finish, at 100 % the harness finishes |
| `AGENT_TIMEOUT_S` | 420 | told to finish after 360 s; harness finishes at 410 s; hard cancel at 440 s; arq kills at 510 s (the frontend polls for 10 min, the sweeper fails silent jobs after 10 min) |
| `RESULT_CAP` | 100 | sites per result set |
| `claude:inflight` | 40 | Redis counter shared by every worker: at most 40 Anthropic calls in flight in total |
| chips / vision | 16 chips at a time (`AGENT_VISION_CONCURRENCY`, 8 until 29 Oct; JPEG chips since then, [`../imagery.md`](../imagery.md)), 16 vision calls at a time (`AGENT_VISION_LLM_CONCURRENCY`) | separate limits, so chips keep flowing while Haiku answers; direct NAIP reads since 20 Oct ([`imagery.md`](imagery.md)); with the `pc_tiler` backend rate-limited chips are retried with a shared backoff (~2–16 s); no chip waits past `timeout − 75 s` |
| OSM | 60 s per call | a slower Overpass answer becomes a tool error with advice (narrower tags or a bbox) |

When the harness finishes by itself, it returns the last search's sites without the rejected ones (confirmed, then
uncertain, then unverified) and says in the message that it stopped early and why.

## Costs per query

Prices (pricing page, fetched 20 Oct 2026, per million tokens): Sonnet 5.5 $2 input, $2.50 cache write, $0.10 cache read,
$10 output; Haiku 5.5 $0.10 / $0.125 / $0.01 / $0.50 (prompts up to 100k tokens; vision prompts are ~1-2k);
Haiku 4.5 (fallback) $1 / $1.25 / $0.10 / $5. Web search $10 per 1,000 searches, web fetch tokens only.

### Live runs, 20 Oct 2026 (logs in `docs/ms2/logs/agent-*`)

The eleven runs in the table went through the temporary hostname `dev.earthgrep.com` (same tunnel, same API) while
`app.earthgrep.com` was still behind Cloudflare Access. Since 20 Oct (checked 07:18 UTC) `app.earthgrep.com` has no Access and reaches
the API directly, protected by the password gate only: health, wrong password → 401, right password → cookie, and
one query were checked there (`docs/ms2/logs/agent-app-check.txt`, `agent-app-golf-ri-*`: golf courses in Rhode Island,
done in 238 s, 21 sites, 14 confirmed / 4 rejected / 7 unchecked, $0.070, eg-app-2).

Every row is one job, from its `query_runs` row on eg-core (`infra/gcp/query-run.sh`). Time = queued to done; first =
until the first (preliminary) results event; search = `/v1/search` server time; checks = result sites the vision
model confirmed / rejected / could not check; retries = imagery requests retried after a rate limit.

| UTC | Query | Worker | Code | Time s | First s | Search ms | Seeds | Checks y/n/? | Sites | Steps | Images | Retries | USD |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 05:56 | golf courses in Massachusetts | eg-app-2 | 9956fa9 | 59 | 40 | 287 | 12 | 15/0/35 | 31 | 5 | 50 | – | 0.072 |
| 06:00 | golf courses in Massachusetts | eg-app-1 | 8190d4b | 291 | 31 | 231 | 14 | 24/4/12 | 96 | 5 | 54 | 63 | 0.073 |
| 06:07 | golf courses in Massachusetts | eg-app-1 | 0c10d6f | 228 | 10 | 262 | 12 | 8/2/15 | 23 | 6 | 37 | 66 | 0.080 |
| 06:11 | solar farms in Arizona | eg-app-1 | 0c10d6f | 249 | 240 | 440 | 13 | 0/0/25 | 5 | 8 | 47 | 17 | 0.089 |
| 06:17 | airports in Colorado ‖ | eg-app-1 | 64b13d2 | 243 | 235 | 286 | 7 | 0/0/25 | 10 | 7 | 45 | 64 | 0.082 |
| 06:17 | quarries in Pennsylvania ‖ | eg-app-1 | 64b13d2 | 226 | 220 | 297 | 10 | 0/0/25 | 25 | 7 | 47 | 56 | 0.077 |
| 06:25 | quarries in Pennsylvania ‖ | eg-app-1 | 42e297a | 111 | 19 | 321 | 12 | 17/3/5 | 27 | 6 | 39 | 18 | 0.052 |
| 06:25 | airports in Colorado ‖ | eg-app-1 | 42e297a | 227 | 113 | 299 | 7 | 2/18/5 | 2 | 6 | 38 | 60 | 0.071 |
| 06:32 | quarries in Pennsylvania ‖ | **eg-app-2** | 2b56594 | 180 | 10 | 319 | 11 | 15/3/7 | 22 | 6 | 37 | 41 | 0.074 |
| 06:32 | airports in Colorado ‖ | **eg-app-1** | 2b56594 | 225 | 117 | 306 | 8 | 1/21/3 | 2 | 6 | 38 | 46 | 0.047 |
| 06:41 | golf courses in Rhode Island (trace check) | eg-app-2 | dd3809e | 229 | 125 | 291 | 9 | 2/0/23 | 18 | 6 | 37 | 60 | 0.076 |

‖ = sent at the same second from two sessions (two cookie jars). Pairs 1 and 2 both ran on eg-app-1's worker (in
parallel, 4 slots per worker); after the "prefer an idle worker" change (2b56594) the third pair ran one job per VM.

**What it costs.** $0.047–0.089 per query, **$0.07 on average**; 11 live jobs cost $0.79 together (plus about $0.06
of local request-shape checks). About 85 % is the orchestrator (Sonnet 5.5): 5–8 calls per job, ~95 k input tokens of
which most are cache reads at $0.10/MTok, ~2 k output tokens. The vision checks (Haiku 5.5) cost ~$0.0002 per image.
No job came near the $0.75 budget; at this rate 300 jobs/day (the API's daily cap) would cost about $21.

**Where the time goes.** Model calls: 1–6 s each, 10–20 s per job. Search: 0.2–0.4 s per state (eg-core, 8
processes). Seed vectors: 0.03–7 s (cold COG blocks). OSM: 0.2 s cached, 30–45 s cold, once 143 s for an over-broad tag
(now capped at 60 s). **Imagery is the bottleneck**: Microsoft Planetary Computer answers bursts with `403 You have
exceeded a rate limit` per IP (about 85 requests in 90 s, then blocked for ~3 minutes, from the tools' request logs
of run 2). With the shared backoff the harness waits instead of failing, and stops waiting at `timeout − 75 s` so the
model can still finish; checks that did not happen show as `uncertain` / unverified. Without the throttling (run 7:
first results at 19 s, done at 111 s) a query takes about two minutes.
**Fixed 20 Oct (`b235560`, [`imagery.md`](imagery.md)):** chips are now read directly from the NAIP COGs (no per-IP
limit); the same four queries finish in 32–34 s with every check done.

**Quality, by eye on the check reasons.** Golf courses and quarries work well: seeds all pass the image check, mean
pairwise seed similarity 0.81–0.91, most checked results confirmed ("manicured fairways, greens and bunkers"). Airports
do not: 18–21 of the 25 checked Colorado results were rejected (runway-like flat open land is not an airport), so the
agent returned only the 2 confirmed sites and said so.

**After the integration (20 Oct 18:03–18:07 UTC, `800cc77`, PostGIS + direct imagery, through the web app):** 8 jobs,
29–50 s each, first results after 15–28 s, $0.057–0.082; five at once ran on both App VMs. Table and screenshots:
[`integration.md`](integration.md).

**With all top-100 checks (#25, `91495b9`, live on both App VMs since 20 Oct 20:26 UTC):** 20–30 seeds, every
result checked, seeds allowed in the results. From `query_runs` (worker eg-app-2):

| UTC | Query | Time s | First s | Seeds | Images | Shown: confirmed + uncertain | of which seeds | Search ms | USD |
|---|---|---|---|---|---|---|---|---|---|
| 20:28 | golf courses in Massachusetts | 66 | 30 | 31 | 121 | 77 + 8 | 10 | 286 | 0.128 |
| 20:32 | find golf courses in the west US (8 states) | 81 | 45 | 21 | 130 | 47 + 4 | 3 | 864 | 0.146 |
| 20:36 | find military bases in the US | 79 | 48 | 9 | 62 | 0 | 0 | 1,764 | 0.184 |

Cost per query is now $0.13–0.18 (the $1 budget is far away). The agent's summary text can miscount slightly (golf
MA: it said 79 confirmed; the result list has 77); the `results` and `check` events are authoritative.

### Traces (since dd3809e)

Each job writes `gs://earthgrep-dev-layers/traces/YYYY/MM/DD/<job_id>.jsonl.gz` (`src/agents/earthgrep_agents/trace.py`):
a header line (prompt version = sha256 prefix of the system prompts and tool definitions, model ids, budgets, code
version, worker, the query), one line per step (`llm`: the messages added since the previous call, request settings,
the response content as returned by the API incl. thinking blocks, usage, latency; `vision`: question, chip_id,
answer, usage; `tool`: name, arguments, result cut to 20 KB), and a footer (status, cost, tokens, budget). No images
(only chip ids) and no secrets: none enter the model's context, and every line is scrubbed of the secret environment
values and of anything shaped like an Anthropic key. The App VMs' service account may only create objects under
`traces/` (`infra/gcp/iam.sh`). Postgres: `agent_traces` (job_id, trace_uri, prompt_version, models, steps,
tokens_in/out, usd, created_at) and `query_runs.events` (the full event list; the Redis copy expires after 24 h).
Verified on the live job 6fe749c7 (27 lines, 65 KB, 7.5 KB gzipped). Read one with
`gcloud storage cat gs://…/<job>.jsonl.gz | gunzip | head`.

## Running it

```bash
make e2e                                   # laptop: whole stack, fake agent (no keys), one query, query_runs row
make up                                    # the same stack, left running: http://localhost:9000, password "dev"
uv run pytest src/api src/agents           # unit tests: fake Anthropic client (recorded turns), fake tools, fake search
make openapi                               # contract check (needs docker)
python3 scripts/e2e_query.py https://app.earthgrep.com "golf courses in Massachusetts" \
  --password-file ~/.config/earthgrep/app-password --out events.jsonl     # add --ipv4 where IPv6 is black-holed
```

On the App VMs: `infra/gcp/deploy.sh eg-app-1 milestone2` (then `eg-app-2`); secrets with `infra/gcp/set-secret.sh`
(README in `infra/`). Logs: `sudo egc logs -f agents`. The query log: `SELECT * FROM query_runs ORDER BY id DESC` on
eg-core.

## Known limits

- ~~**Imagery rate limit.**~~ Fixed 20 Oct: direct COG reads, see [`imagery.md`](imagery.md). The old Planetary
  Computer data API path (`EARTHGREP_IMAGERY_BACKEND=pc_tiler`) is still rate-limited per IP.
- ~~**Public Overpass is slow when cold**~~ Fixed 20 Oct: `osm_find` reads PostGIS on `eg-geo` (all US OSM;
  0.07–0.4 s warm, a few s cold, [`geo.md`](geo.md)); Overpass remains the fallback and the laptop default.
- **Concepts that are not visually distinctive at 40 m** (airports: runways look like other flat land) give poor
  results; the image checks catch it, so the agent returns few sites instead of wrong ones. Checked on 20 Oct: only
  1 of 41 rejected airport results was a fragment of a real airport; the rest were other flat land
  ([`imagery.md`](imagery.md) §2). Images and site merging now follow the plan's `typical_size_m`.
- **Queue fairness.** arq lets the first worker to poll take every queued job; the "prefer an idle worker" rule (a busy
  worker hands a fresh job back once) spreads simultaneous jobs over the VMs, but it is a heuristic, not a scheduler.
- **A job whose worker dies** (arq does not retry it: a job runs at most once) is failed by the sweeper after 10
  minutes without an event (`error` `internal` / "worker stopped"; [`imagery.md`](imagery.md) §3). Until then the
  browser shows "still working".
- **The model does not always follow the pipeline**: it once called `similarity_search` before `seed_vector` and once
  tried to call our tools from inside code execution (both come back as tool errors it recovers from). `seed_vector`
  enforces the seed check in code.
- **Seed geometry:** OSM `lon`/`lat` is the bbox centre of an outline, which can fall outside a concave place; seed
  vectors use the outline itself (mean of up to 25 cells inside), so this only affects points.
- **`/concepts` returns no concepts** (the agent handles any query), only `example_prompts` (an additive field); the
  frontend's prompt chips need to read that field.
- `app.earthgrep.com` is public (no Cloudflare Access since 20 Oct): the password gate, the per-IP login limit and
  the job rate limits are what protect the API and the Anthropic key.
