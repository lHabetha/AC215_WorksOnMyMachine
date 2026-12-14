# Testing and CI

How Earthgrep is tested: why the tests are built the way they are, the tools, what each suite covers, how to run it
on your own machine, and what GitHub Actions runs and when. This page is the test documentation for Milestone 4
(deliverable 5); a developer who follows "Running the tests on your machine" should get the numbers quoted here. CI
runs on a monthly minutes budget, so **the default place to run checks is your machine** (`make ci-local`), and GitHub
re-checks a PR once it is ready for review. Decisions: D34 (4 Nov 2026, the minutes budget), D45 (27 Nov 2026, no
CI on drafts, local mirror of CI) and D48 (2 Dec 2026, system test on merges to main, slow suites weekly) in
[`decisions.md`](decisions.md). [`ms2/ci.md`](ms2/ci.md) is the MS2 record (18
jobs per run) and is kept as submitted.

## Testing strategy

Five rules shape the tests. Each comes from a decision or a team rule, cited in brackets.

- **Everything runs offline and without keys by default** ([`CONTEXT.md`](CONTEXT.md) §16 rule 5: every feature
  comes with a test and a way to run it on the `data/sample/` subset offline; D10). `uv run pytest` needs no internet,
  no API key, no real data and no Redis: layers are synthetic, HTTP answers are recorded, the model's turns are
  scripted or replayed, and Redis is fakeredis (how each works is under "Fakes and fixtures"). What does need
  something outside is behind a marker: `network` tests are deselected, `postgres` and `postgis` tests skip when their
  database is missing.
- **Code is tested against written contracts** (D33). The v2 agent was built by 11 coding agents: one wrote the
  contracts first (tool schemas, migrations, `ChatStore`, API 1.3.0, frontend fixtures, agent interfaces and fakes),
  ten then built in parallel against them, each PR with tests and an offline path; a contract changes only through a
  `contract:` PR. So the public API is held to [`ms2/api/openapi.yaml`](ms2/api/openapi.yaml) from both ends (the
  backend's generated spec and the frontend's types and mock data), and where a fake and a real implementation exist,
  the same checks run on both (the chat store on memory and on Postgres, `MemoryAccounts` and `PgAccounts`).
- **A fast path is checked against a slow, obvious one on the same data.** The exact scan, FAISS, the change search
  and the change store are each compared with a brute-force answer on synthetic layers; the LR library and the
  registry evaluation are tested on data with a planted direction or planted sites, so the right answer is known.
- **Whole-stack behaviour is tested on Docker Compose with a fake agent.** The system tests bring up the containers
  and drive them only through the public API, as the browser does, with `EARTHGREP_FAKES=1` (scripted model, fake
  tools, fake search). Real models run only by hand.
- **Whether the agent's answers are good is measured, not asserted** (D37). The agent is not deterministic and a live
  run costs money, so result quality is a benchmark (precision of the shown places, recall against frozen OSM truth,
  tracked in W&B; [`agent/benchmark.md`](agent/benchmark.md)), not a pass/fail test. The tests check that the agent
  behaves: the right tools in the right order, gates, refusals, budgets, ledger rows.

Two rules decide where the checks run. Hooks run on every commit but hold no tests (D10: too slow); the full check
runs on your machine before pushing (`make ci-local`, D45), CI re-checks a PR once it is ready for review, the system
test runs on each code merge to `main`, and the slowest suites run weekly (D48). The coverage floor is 70 %, raised and never lowered (D10).

## Testing tools

| tool | used for | configured in |
|---|---|---|
| pytest (>= 8.3) | every Python test under `src/`; importlib mode (no `__init__.py` in test folders), markers, `-m "not network"` by default | `[tool.pytest.ini_options]` in `pyproject.toml` |
| pytest-cov (coverage.py) | statement coverage, the 70 % floor, `coverage.xml` in CI | `[tool.coverage.run]` and `[tool.coverage.report]` in `pyproject.toml`; `--cov` in the `Makefile` and `ci.yml` |
| pytest-asyncio | async tests and fixtures without decorators (`asyncio_mode = "auto"`) | `pyproject.toml` |
| FastAPI `TestClient` (on httpx) | the API, search and index services called in process | tests in `src/api`, `src/search`, `src/index` |
| `httpx.MockTransport`, the `Replay` transport | HTTP answered by a function, or from recorded fixtures | tests in `src/agents`, `src/api`, `src/tools`; `src/tools/tests/conftest.py` |
| fakeredis | Redis in the job store, rate limits, worker and sweeper tests | `dev` group in `pyproject.toml` |
| pytest's `monkeypatch` | environment variables, settings, swapping a dependency for a fake | in the tests |
| ruff | lint (rules E, F, I, B, UP, RUF, SIM, PT, ANN; tests exempt from ANN) and format, also the Python blocks in Markdown | `[tool.ruff]` in `pyproject.toml` |
| ty | type check of `src/` | `[tool.ty]` in `pyproject.toml` |
| `uv lock --check` | the lock file matches every `pyproject.toml` | `Makefile`, `ci.yml`, pre-commit |
| pre-commit | on every commit: ruff, ty, lock check, large files (2 MB), merge markers, TOML/YAML syntax, private keys; no tests | `.pre-commit-config.yaml` |
| oasdiff (Docker image `tufin/oasdiff:v1.11.7`) | FastAPI's generated spec against the contract, `breaking` | `scripts/check_openapi.sh` |
| openapi-typescript | frontend types generated from the contract (`npm run gen:api`); `check:api` stops a build with stale types | `src/frontend/package.json`, `src/frontend/scripts/check-api.mjs` |
| Vitest 4 | frontend unit tests, Node environment | `npm test` in `src/frontend/package.json` (no Vitest config of its own) |
| `tsc`, ESLint, Prettier | frontend types, lint, format | `src/frontend/package.json`, `tsconfig.json`, `eslint.config.js`, `.prettierrc.json` |
| msw, Ajv | msw is the mock backend for `npm run dev:mock`; its fixtures and handlers are tested, and Ajv validates them against the contract | `src/frontend/src/mocks/`, `vite.config.ts` |
| Docker Compose | the stack for the system tests; a throwaway `postgres:16` for the Postgres tests | `docker-compose.yml`, `infra/compose/laptop.yml`, `infra/compose/laptop-v2.yml`, `src/common/earthgrep/testing.py` |
| shell and Python scripts | drive the stack through the public API, then check rows by SQL | `scripts/smoke.sh`, `scripts/e2e_laptop.sh` + `e2e_query.py`, `scripts/e2e_v2.sh` + `e2e_v2.py` |
| gitleaks (Docker image `v8.30.0`) | secret scan of the branch's commits | `scripts/ci/gitleaks.sh`, `.gitleaksignore` |
| Playwright (`@playwright/test` 1.63, Chromium) | the browser tests of the web app on the laptop v2 stack (`make e2e-web`); also two older scripts run by hand from a scratch folder | `src/frontend/playwright.config.ts`, `src/frontend/e2e/`; `scripts/e2e_browser.mjs`, `scripts/e2e_app2.mjs` |
| GitHub Actions | CI | `.github/workflows/` (below) |

## What to run when

| When | Run | Time on a laptop |
|---|---|---|
| every commit | pre-commit hooks (`make hooks` once per clone): ruff check + format (also the Python blocks in `.md` files), ty, `uv lock --check`, large files, merge markers, TOML/YAML syntax, private keys | seconds |
| before pushing, and before marking a draft PR ready | `make ci-local`: what `ci.yml` runs, with two differences (below) | ~1.5 min (M-series Mac, 27 Nov 2026) |
| you changed `src/frontend/` or the API contract | `make ci-frontend`: what `frontend.yml` runs, except its gitleaks step | ~2 min |
| you changed compose, a Dockerfile or the stack wiring | `make e2e`, `make smoke`, `make build` (or Actions, Full, Run workflow on the branch) | 5–15 min |
| you changed the v2 agent's loop or tools | `make e2e-v2` (the CP2 message on the laptop stack, rules on its events and rows) | ~5 min |
| you changed something that reads public data | `make test-network` | minutes, downloads to `data/cache` |

`make ci-local` and `ci.yml` differ in two ways (`Makefile` lines 30 to 45). Without Docker, `make ci-local` skips
the API contract check and gitleaks and prints "API contract (oasdiff) and gitleaks SKIPPED: Docker is not running";
CI always runs both. And CI has a `postgres:16` service with `EARTHGREP_TEST_PG_DSN` set, while on your machine
Postgres comes from Docker or a DSN you set, or the Postgres tests skip (see "Markers").

## Running the tests on your machine

### Prerequisites

| what | version | needed for |
|---|---|---|
| uv | 0.12 or newer (root `README.md`; CI pins 0.12.24) | everything Python; uv installs Python 3.14 (`.python-version`) and the tool versions in `uv.lock` |
| Node and npm | Node 22 or newer (`engines` in `src/frontend/package.json`; `frontend.yml` uses 22; there is no `.nvmrc`) | the frontend checks |
| Docker, running | | the Postgres tests (without it they skip), the API contract check and gitleaks in `make ci-local` (without it they are skipped with a warning), every system test |
| a clone with `origin/main` fetched | | gitleaks in `make ci-local` scans from the merge base with `origin/main` (`BASE=` changes it) |

### From a fresh clone

From the repo root:

```bash
make sync          # uv sync --all-packages: every component and the dev tools into .venv
make hooks         # once per clone: the pre-commit hooks
make check         # ruff lint + format check, ty, uv lock --check
make test          # uv run pytest --cov: every test but the network ones, fails under the coverage floor
make ci-frontend   # npm ci, generated types up to date, tsc, ESLint + Prettier, Vitest, vite build
make ci-local      # in place of check + test: lock, ruff, ty, API contract, gitleaks, tests + coverage
```

What came out on 1 Dec 2026 (`main` at 8d12820, the commit that removed the Massachusetts mode; M-series Mac,
Python 3.14.7, Docker not running):

| command | result |
|---|---|
| `uv run pytest --collect-only -q` | 1,238 tests collected; 44 deselected (`network`), 1,194 selected |
| `make test` (`uv run pytest --cov`) | **1,153 passed, 40 skipped, 1 failed, 44 deselected in 89 s**; total coverage 89.24 %, "Required test coverage of 70.0% reached" |
| `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run ty check` | pass on the tracked files |
| `make ci-frontend` | passes: Vitest 32 test files, **230 tests, all passed**, in about 1.5 s; then `vite build` |

The one failure is `src/search/tests/test_prune_builds.py::test_keeps_the_served_build_only`. It runs
`infra/aws/search/vm/prune-builds.sh`, which calls `df --output=avail -B1` (lines 13 and 30). macOS `df` has no
`--output`, so the script exits 64. The script is written for the Linux search VM, and the test passes on Linux (2 Dec
2026, below). On a Mac, `make test` and `make ci-local` end red on this one test.

Re-run on Linux on 2 Dec 2026 (`main` at abfb6c1, Python 3.14.6, a local `postgres:16` with `EARTHGREP_TEST_PG_DSN`
set, no Docker): **1,181 passed, 17 skipped, 44 deselected**, coverage 90.62 %. The 17 skips are the 8 PostGIS tests,
the 8 Rhode Island sample tests and the one memory-store concurrency test. `make check` passes.

The 40 skips, by the reason pytest prints:

| tests | reason | to run them |
|---|---|---|
| 17 | "no postgres: set EARTHGREP_TEST_PG_DSN or start docker" | start Docker, or set the DSN (below) |
| 6 | "EARTHGREP_TEST_PG_DSN not set" (the two `src/api/tests/*_pg.py` files, which have no Docker fallback) | set the DSN |
| 1 | "concurrency matters across connections" | none: a Postgres-only test, skipped on its memory-store parameter by design |
| 8 | "set EARTHGREP_TEST_OSM_DSN (src/tools/tests/postgis_ri.sh)" | build the Rhode Island PostGIS (below) |
| 8 | "Rhode Island sample index not found under data/sample/index (make sample)" | `make sample` (below) |

Not run on 1 Dec 2026, because Docker was not running: the Postgres-backed tests, the PostGIS tests, `make openapi`,
gitleaks, `make smoke`, `make e2e`, `make e2e-v2` and `make build`. What each of them asserts is under "The tests by
type".

### One component, one file, one test

The paths are relative to the repo root; the `network` deselection from `pyproject.toml` still applies.

```bash
uv run pytest src/search                                                                   # one component
uv run pytest src/search/tests/test_change.py                                              # one file
uv run pytest src/search/tests/test_change.py::test_scan_floor_keeps_every_cell_above_it   # one test
uv run pytest -k forged_cookie                                                             # tests whose name matches
uv run pytest -m postgres                                                                  # one marker (also: postgis)
make test-network                                                                          # only the network tests
```

### Markers

Set in `[tool.pytest.ini_options]` in `pyproject.toml`; counts from 1 Dec 2026.

| Marker | Tests | Needs | Without it |
|---|---|---|---|
| `network` | 44 | internet (Source Cooperative, Overpass, Nominatim, ...) | deselected; `make test-network` runs only these |
| `postgres` | 10 | an empty `postgres:16`: `EARTHGREP_TEST_PG_DSN`, else (in `src/common` only) a throwaway docker container | skipped when neither is there |
| `postgis` | 8 | the Rhode Island PostGIS (`src/tools/tests/postgis_ri.sh`, `EARTHGREP_TEST_OSM_DSN`) | skipped; `full.yml` (weekly, manual) runs the 7 in `src/tools` (`uv run pytest src/tools -m postgis`), the one in `src/agents/tests/test_v2_truth_osm.py` is in no workflow |

More tests need Postgres than carry the marker: the chat store suite (`src/common/tests/test_chats.py`) runs once per
store through a fixture, and its Postgres run is not marked. That is why 23 tests skip without Postgres (17 + 6 in the
table above) while 10 carry the marker.

**Postgres.** With Docker running and no DSN, the `src/common` tests start their own `postgres:16` container and
remove it afterwards; the 6 API tests in `*_pg.py` still skip. To run all of them as CI does, start one server and
point the DSN at it (the form is the one in `ci.yml`):

```bash
docker run -d --rm --name earthgrep-test-pg -e POSTGRES_PASSWORD=test -p 5432:5432 postgres:16
docker exec earthgrep-test-pg pg_isready -U postgres   # repeat until it says "accepting connections"
EARTHGREP_TEST_PG_DSN=postgresql://postgres:test@127.0.0.1:5432/postgres uv run pytest --cov
docker stop earthgrep-test-pg
```

The `*_pg.py` tests drop and recreate the `public` schema of the database the DSN names, so never point it at a
database you want to keep. If port 5432 is taken on your machine, map another port and change the DSN to match.

**PostGIS.** `src/tools/tests/postgis_ri.sh` builds a local PostGIS from the Geofabrik Rhode Island extract, like the
Geo VM (needs Docker and internet, about 2 minutes by its own note). Then:

```bash
EARTHGREP_TEST_OSM_DSN=postgresql://osm_reader:dev-only-reader@127.0.0.1:5433/osm uv run pytest -m postgis
docker compose --profile geo down -v   # removes it again, with its volume
```

**Rhode Island sample.** `make sample` builds the Rhode Island cluster index (k = 256) from public data into
`data/sample/index` (git-ignored; it reads AEF over the internet); the 8 tests that need it then run.
`EARTHGREP_TEST_SAMPLE_INDEX` points them at another copy.

### The system tests

They need Docker. The first four bring the stack up and take it down again; `KEEP=1` leaves it running.

```bash
make smoke    # compose up, page + health + 401 checks through the proxy, compose down
make e2e      # laptop stack with the fake agent: one query through the public API, rows checked by SQL
make e2e-v2   # laptop stack with the v2 agent on the scripted model; needs make sync (imports earthgrep_agents)
make e2e-web  # laptop v2 stack, then Playwright drives the web app in Chromium; needs Node 22 and
              # `npx playwright install chromium` once in src/frontend (NO_UP=1 when make up-v2 already runs)
make build    # every image
```

### Coverage report in the browser

```bash
uv run pytest --cov --cov-report=html   # writes htmlcov/ (git-ignored); open htmlcov/index.html
uv run coverage report --include="src/search/*"   # one component, from the .coverage file of the last --cov run
```

### What can go wrong

- **Run pytest from the repo root, not from inside `src/`.** The agent tests write traces to `data/traces/` under the
  working directory; from `src/` that is `src/data/traces/`, which uv then reads as a broken workspace member, and
  `make check` fails.
- **Do not pipe pytest into `tail`** (or anything else) without `set -o pipefail`: the pipe hides pytest's exit code,
  and a failing test was once committed that way.
- **ruff lints untracked files too.** `uv run ruff check .` reads every file in the tree that is not git-ignored, so a
  local scratch `.py` or `.md` file that breaks a rule stops `make ci-local` at ruff before any test runs (it did on
  1 Dec). CI checks out only tracked files.
- **On a Mac, `test_keeps_the_served_build_only` fails** (above).

## The tests by type

The course asks for unit, integration and system tests. We draw the lines like this:

| type | what it means here | examples |
|---|---|---|
| unit | one module, with what it calls replaced by fakes or synthetic data, in one process | de-quantisation, the LR library, the exact scan against brute force, one v2 tool on fakes, the frontend's state and formatting code |
| integration | several of our modules together in one process, or our code against a real Postgres or PostGIS | an API route through FastAPI `TestClient` with the real app, middleware and in-memory stores; the agent loop with its real tools, gates and meter on fakes; the search service on an index in the real file format; migrations and stores on `postgres:16` |
| system | the whole stack in containers, driven through the public API or through the web app in a browser (Playwright) | `make smoke`, `make e2e`, `make e2e-v2`, `make e2e-web` |

Unit and integration tests live in the same `tests/` folders and run in the same `uv run pytest`; the line is drawn
per file in the table below, not counted.

### Python, per component

124 test files and 972 test functions under `src/`, 1,238 tests after parametrisation (1 Dec 2026). "Tests" is
test functions, then the collected count where it differs.

| component | test files | tests | what they cover | type |
|---|---|---|---|---|
| `agents` | 42 | 384 (462) | v1 harness: the pipeline on a scripted model, recorded Claude turns replayed, step, cost, time and image budgets. v2: the loop end to end on fakes (initial and refine round, can't answer, a gate refusal, Stop); one file per tool (`test_v2_tool_*.py`: set_scope, set_polygon, find_examples, search, refine, check, look, show, make_file); gates G1 to G7; the checker; meter and ledger; contracts of tool schemas and fakes; policy evals on the scripted model (10 cases); the eval drivers (rules, quality, LR quality and timing, check calibration, change); worker and sweeper on fakeredis. 1 PostGIS test | unit, integration |
| `api` | 7 | 89 (100) | All through FastAPI `TestClient`: the session flow, a forged cookie, the login rate limit per IP and job rate limits per user and per day, accounts (first admin, invites, sign-up, email verification, password reset, roles), API keys and the \$2 cap, jobs and chats (idempotent create, cancel, another user's job is 404), the routes against the contract's paths, ops status. The two `*_pg.py` files run the account and API-key stores on real Postgres | integration |
| `common` | 20 | 83 (106) | AEF reads and de-quantisation, the layer format, schemas and config, grid and levels, the LR library on synthetic vectors with a planted direction, the Redis job store on fakeredis, the `ChatStore` suite on memory and on Postgres, migrations 0001 to 0016 on `postgres:16`, the ledger | unit, integration (Postgres) |
| `search` | 23 | 150 (172) | The index file format and the exact scan against brute force, scopes and polygon masks, the change search against brute force, the change store, the cold tier read from a local stand-in for S3, the LR scan, the remote-layer mirror cache, `prune-builds.sh`; the service endpoints through `TestClient` on a synthetic index written in the real file format; 8 tests on the Rhode Island sample (`make sample`) | unit, integration |
| `tools` | 23 | 219 (347) | Geocoding, Overpass/OSM and Wikidata on recorded HTTP; imagery sources (NAIP on synthetic COGs, Esri, Wayback, Sentinel-2, CBERS, OGC); scope and aliases; the cache. 39 network tests (29 of them live OGC points), 7 PostGIS tests (`test_osm_pg.py`) | unit, integration (PostGIS) |
| `index` | 2 | 15 (16) | Exact search against brute force, FAISS with re-rank against exact; the service endpoints through `TestClient` | unit, integration |
| `eval` | 2 | 12 | The ANN benchmark on a synthetic layer; the registry evaluation's precision and recall on planted sites | unit |
| `ingest` | 1 | 6 | Failures counted and resumed, read retries, CLI choices; one real tile at 320 m (network) | unit |
| `labels` | 2 | 6 (9) | USPVDB load and version check, the CLI from a cached zip, OSM solar extraction | unit |
| `probes` | 1 | 6 | Training finds a planted concept and sets a threshold, an MLP on multi-scale features, the ensemble | unit |
| `mcp` | 1 | 2 | The component is a stub: the CLI parses and says "not implemented yet" | unit |

### Frontend

`src/frontend`: 32 `*.test.ts(x)` files, 230 tests, run by Vitest in Node (no jsdom, no testing-library). The 6
`.tsx` tests render components to a string with `react-dom/server`. All are unit tests. The browser tests in `src/frontend/e2e/`
(Playwright, files end in `.e2e.ts` so Vitest skips them) are system tests; see "System tests" below.

| folder | files | what they cover |
|---|---|---|
| `api` | 2 | the API client and jobs |
| `app2` | 20 | the chat app at `/app2`: chats and turns, results, the places layer, search area, year imagery, export, file cards, the API key panel, the final message |
| `lib` | 4 | imagery and status wording, imagery fill, Wayback |
| `mocks` | 3 | the msw mock backend: its fixtures and handlers; fixtures and the jobs and refusals the scenarios produce validate against the OpenAPI contract (Ajv) |
| `state` | 3 | conversations, events, places |

### The API contract

The public API is checked against [`ms2/api/openapi.yaml`](ms2/api/openapi.yaml) in four places:

- `make openapi` (`scripts/check_openapi.sh`) exports FastAPI's generated spec and runs `oasdiff breaking` against the
  contract; it fails on a breaking difference or a missing path or schema. In `ci.yml`, and in `make ci-local` when
  Docker runs.
- `test_openapi_matches_contract_paths` (`src/api/tests/test_app.py`) checks the routes in pytest.
- The frontend generates its types from the same file (`npm run gen:api`); `frontend.yml` and `make ci-frontend` fail
  when they are stale, and `npm run build` refuses to build with stale types (`check:api`).
- The mock backend's fixtures are validated against the contract (`src/frontend/src/mocks/fixtures.test.ts`).

### System tests

All four need Docker and build the images first. `make e2e` and `make smoke` run in `system.yml` on each code merge
to `main`. All three of `make e2e`, `make smoke` and `make e2e-web` run in `full.yml` (the stack job) when it is run
by hand or on a milestone push.

| test | brings up | asserts |
|---|---|---|
| `make smoke` (`scripts/smoke.sh`) | `docker compose up -d --build --wait` | the page at `:3000` has the title "Earthgrep"; `/api/health` through the nginx proxy says `ok`; the session endpoint says not authenticated; a protected endpoint answers 401; compose down |
| `make e2e` (`scripts/e2e_laptop.sh`, `scripts/e2e_query.py`) | the laptop stack (`infra/compose/laptop.yml`, `EARTHGREP_FAKES=1`) | creates the first admin and logs in, posts "golf courses in Massachusetts" to `/api/v1/jobs` and polls it to done; then by SQL: the newest `query_runs` row is done and has a user, an `agent_traces` row exists, and its gzipped trace file reads in the worker |
| `make e2e-v2` (`scripts/e2e_v2.sh`, `scripts/e2e_v2.py`) | the laptop stack plus `infra/compose/laptop-v2.yml` (v2 agent, scripted model, fake search and checker) | sends "golf courses in Middlesex County, Massachusetts"; the tools run in the order set_scope, set_polygon, find_examples, search, check, search, check, show, with an initial and a refine round, a polygon and at least one place shown; `earthgrep_agents.v2.evals.rules` on the events, the chat and the `llm_calls` ledger rows; then by SQL: one user and one finished agent message, and `agent_steps` rows. In no workflow |
| `make e2e-web` (`scripts/e2e_web.sh`, `src/frontend/e2e/app2.e2e.ts`) | the same v2 stack; Playwright with Chromium at 1440 × 900 | in the browser: a new account (the first admin on a fresh stack, else self-signup), the empty state with example questions, one question, the summary card with check results, the results pane, the scope line, CSV export, the map canvas, one place opened with its verdict, the chat in the chat list after a reload; and a wrong password shows an error and no app. On failure the HTML report and traces are uploaded |

**By hand, not in CI** (they need a deployed stack, a browser, a password or money):

| Script | What |
|---|---|
| `scripts/e2e_browser.mjs` | Playwright run through the web app on any stack (`BASE_URL`), with screenshots of every stage |
| `scripts/e2e_app2.mjs` | Playwright run of `/app2` on the laptop v2 stack (`KEEP=1 make e2e-v2` or `make up-v2`): one message, what the page shows, console and HTTP errors, screenshots |
| `scripts/live_prompts.py` | real Sonnet and Haiku on a deployed v2 stack, judged by the v2 rules |
| `scripts/bench.py` with `scripts/bench_queries.py` | result quality (precision of shown places, recall against frozen OSM truth in `scripts/truth/`), tracked in W&B (D37, [`agent/benchmark.md`](agent/benchmark.md)) |

## Fakes and fixtures

| fake | stands in for | where |
|---|---|---|
| `make_layer` | AEF layers: random unit vectors around a few cluster centres, masked cells, one north-up and one south-up tile in two UTM zones (AEF stores them south-up) | `src/common/earthgrep/testing.py` |
| `write_index` | a search index build in the real file format: random vectors around k centres on a 40 m grid near Rhode Island, one shard per region | `src/search/tests/conftest.py` |
| `Replay` transport | geocoder, Overpass/OSM, Wikidata and NAIP answers, recorded from the live services on 20 Oct 2026 (the Wikidata counts on 29 Oct) by `record_fixtures.py` (by hand, needs internet) into `fixtures/*.json.gz`; a request with no recorded answer fails the test | `src/tools/tests/conftest.py`, `src/tools/tests/record_fixtures.py` |
| `ScriptedLLM`, `ReplayLLM`, `FakeTools`, `FakeSearch` | the v1 agent's model, tools and search; `ReplayLLM` replays recorded Claude turns (`src/agents/tests/fixtures/golf_ma_turns.json`) | `src/agents/earthgrep_agents/fakes.py` |
| `ScriptedAnthropic` | the Anthropic messages API for the v2 loop: fixed scripts, picked by the user's text, with realistic usage so ledger rows have a cost | `src/agents/earthgrep_agents/v2/scripted.py` |
| `FakeSearch`, `FakeChecker`, `FakeMeter`, `make_context()` | the v2 search service, the image checker, the metered client, and a tool context wired to all of them | `src/agents/earthgrep_agents/v2/fakes.py` |
| fakeredis | Redis | `dev` group in `pyproject.toml` |
| `MemoryAccounts` (and `MemoryApiKeys`) | the Postgres stores in the API tests; the `*_pg.py` files run the same checks on Postgres | `src/api/tests/conftest.py`, `src/api/earthgrep_api/` |
| `STORE_FACTORIES`, `pg_server`, `pg_dsn` | the chat store suite runs once on `InMemoryChatStore` and once on Postgres; Postgres from the DSN or a throwaway container (`postgres_server`, `fresh_database`) | `src/common/tests/conftest.py`, `src/common/earthgrep/testing.py` |
| `EARTHGREP_FAKES=1` | the whole agent on the laptop stack: scripted model, fake tools, fake search, no keys, no network | `infra/compose/laptop.yml` |
| msw handlers | the backend, for `npm run dev:mock` | `src/frontend/src/mocks/` |

## Coverage

How it is measured: `[tool.coverage.run]` in `pyproject.toml` sets `source = ["src"]` and omits `*/tests/*`, so every
Python file under `src/` counts and the tests themselves do not. It is statement coverage; branch coverage is not
turned on. `pytest --cov` reads `fail_under = 70` from `[tool.coverage.report]` and fails under it; the terminal
report lists only the files below 100 % (`skip_covered`), with their missed lines. In CI, `ci.yml` runs
`uv run pytest --cov --cov-report=term --cov-report=xml --junitxml=pytest.xml`, writes the test counts and coverage
per component to the run's summary page (`scripts/ci/test_summary.py`), and uploads `coverage.xml` and `pytest.xml`
as the artifact "test-reports" of the run.

The course asks for at least 70 % on API and backend code at Milestone 5 (50 % at Milestone 4). Our floor is 70 %
(the comment in `pyproject.toml`). Earlier figures on this page: 90.1 % on 27 Nov 2026 and 89.24 % on 1 Dec 2026.
The final run, on 14 Dec 2026 (`bfdc49d`, no Docker, so the Postgres and PostGIS tests skipped): **1,176 passed,
41 skipped, 44 deselected; 89.24 %** coverage, 20,543 statements, 2,211 missed.

Per component, from that run (`uv run coverage report --include="src/<component>/*"`). These are lower bounds: in
`ci.yml` a `postgres:16` service runs the Postgres-backed tests too.

| component | statements | coverage |
|---|---|---|
| `agents` | 7,401 | 91 % |
| `search` | 4,442 | 88 % |
| `tools` | 3,458 | 90 % |
| `common` | 2,365 | 86 % |
| `api` | 1,587 | 90 % |
| `eval` | 454 | 81 % |
| `index` | 346 | 99 % |
| `probes` | 214 | 91 % |
| `labels` | 155 | 81 % |
| `ingest` | 107 | 67 % |
| `mcp` | 14 | 93 % (a stub) |

### Modules with little or no testing

Every file under `src/` with at least 15 statements and less than 70 % coverage in the run above, and why:

| file | coverage | why it is low |
|---|---|---|
| `common/earthgrep/chats_pg.py` | 30 % | the Postgres chat store. Its tests (the shared `ChatStore` suite) need Postgres and run in `ci.yml`; skipped without it |
| `common/earthgrep/db.py` | 37 % | Postgres helpers (query runs, ledger, chat messages); tested against Postgres in `ci.yml` |
| `tools/earthgrep_tools/osm_pg.py` | 56 % | OpenStreetMap queries on PostGIS; the PostGIS tests run in `full.yml` (weekly) against the Rhode Island extract |
| `agents/earthgrep_agents/v2/evals/truth_osm.py` | 15 % | builds the benchmark's frozen OSM truth from PostGIS; run by hand when the truth is rebuilt |
| `agents/earthgrep_agents/v2/evals/change_not.py`, `change_rank.py`, `check_calibration.py` | 36–50 % | evaluation drivers that call the live models; their rules are unit-tested, the paths that spend money are run by hand |
| `search/earthgrep_search/bench.py` | 18 % | latency benchmark of the search service, run by hand on the search box |
| `search/earthgrep_search/history/build.py` | 61 % | the change-store build; the parts that read the full AlphaEarth files run only on the build VM |
| `common/earthgrep/aef.py` | 62 % | reads of the public AlphaEarth files over HTTPS; those tests are `network` tests and deselected by default |
| `common/earthgrep/regions.py` | 56 % | named region boxes and AlphaEarth tile selection from the early feasibility tests; the paths that load the tile index are only used by the research tools |
| `common/earthgrep/testing.py` | 56 % | test helpers; the part that starts a throwaway Postgres runs only where Docker or a Postgres is available |
| `api/earthgrep_api/mail.py` | 57 % | sends mail through AWS SES; the SES call itself is not run in tests |
| `api/earthgrep_api/accounts.py` | 69 % | the Postgres account store (`PgAccounts`); its tests run with Postgres in `ci.yml` |
| `eval/earthgrep_eval/__main__.py`, `ingest/earthgrep_ingest/__main__.py` | 55–57 % | command-line entry points of research tools from the first weeks |

Not in the figure: the frontend (Vitest runs without coverage), `scripts/` (the system test drivers and the
benchmark), `infra/` and `experiments/`. Tests outside `src/` are not in `testpaths` either:
`infra/aws/monitoring/collector/tests` and `infra/aws/monitoring_infra_tests` run in `monitoring.yml`;
`infra/aws/pipeline` runs by hand (`uv run pytest infra/aws/pipeline`); `experiments/bench-40m/tests` and
`experiments/multiyear-ne/tests` belong to frozen experiments and run nowhere in CI.

## GitHub Actions

Six workflows in `.github/workflows/`. Each job runs only on the paths it covers, and a newer push to the same branch
cancels the running one (except `system.yml`, which queues).

| Workflow | Runs on | Job | Billed minutes |
|---|---|---|---|
| `ci.yml` | PRs that are ready for review, except docs-only and frontend-only; `milestone*` pushes; manual | lock, ruff, ty, API contract, gitleaks over the PR's commits, unit + integration tests with coverage; counts and coverage per component on the summary page (experiments/infra-only PRs: no tests) | ~4 |
| `frontend.yml` | ready PRs touching `src/frontend/`, the API contract or `scripts/ci/` | gitleaks, schema diff, types, lint, Vitest, build | ~2–3 |
| `docs.yml` | ready PRs touching `docs/` or `*.md` | ruff format (Markdown), gitleaks | ~1 |
| `monitoring.yml` | ready PRs touching `infra/aws/monitoring*` | isolated monitoring checks, no AWS credentials (D36) | ~5 |
| `system.yml` | each push to `main` that changes code, compose, Dockerfiles or the stack scripts (not docs- or tests-only); manual | system test: builds the stack, `make e2e` (fake agent, one query end to end) + `make smoke` | ~5 |
| `full.yml` | weekly, Sunday 08:00 UTC (3 AM Boston), on what `main` changed that week; manual; `milestone*` pushes | PostGIS (~4) and all 10 images (~12), each only when its files changed; the e2e + smoke + browser tests job (~8) only on manual and milestone runs | 1–28 |

**Draft PRs get no CI** (D45). Open a PR as a draft while working, run `make ci-local` yourself, and mark it ready for
review when it is done: that runs the jobs once. A merge to `main` runs only the system test, and only when code
changed. Merges come in bursts, so `system.yml` runs one at a time and a newer merge replaces a run still waiting: five
quick merges cost two runs. To run the slow suites on a risky branch (compose, a Dockerfile, `uv.lock`, `infra/geo`):
Actions, Full, Run workflow.

**Deployment.** GitHub holds no cloud credentials. The CD half runs on our side: the ops runner deploys the newest
`main` to dev.earthgrep.com after each merge that changes a file dev is built from (D46), and `deploy.sh release`
promotes exactly that commit to the app.

### The minutes budget

The repo is private and owned by a GitHub Free account: **2,000 Actions minutes a month**, every job rounded up to a
whole minute, charged to the owner's account. When they are gone, every job fails within seconds with "The job was not
started because recent account payments have failed or your spending limit needs to be increased". The count resets
on the 1st of the month.

From the Actions history: the MS2 layout (18 jobs, on the PR and again on the merge) used about 9,200 billed minutes
from 20 Oct to 4 Nov, 4,260 of them on 30 Oct. 1–4 Nov used up November's 2,000 minutes, so every job from 5 Nov to
30 Nov was refused (about 440 refused runs in the Actions history): CI was in effect off for most of November and the
local run was the check. The D34 layout (4 Nov) and D45 (no drafts, 28 Nov) never ran a full month. On 1–2 Dec 2026 the jobs billed about 120 minutes, and about 50 of those were two `full.yml`
runs (one nightly, one on a PR) at ~24 minutes each. D48 moved `full.yml` to weekly and manual and added the system
test on merges. [calc] At the early-December pace (about 4 code PRs and 4–5 merges to `main` a day) that is roughly
500 minutes for `ci.yml`, `frontend.yml` and `docs.yml`, 450–600 for `system.yml` and up to 100 for `full.yml`: about
1,000–1,200 a month. Pushing every small commit to a ready PR is what spends the budget: push when a piece is done,
after `make ci-local`.

If the budget is still too small, that is the repo owner's decision. A self-hosted runner was proposed and rejected
(D45, 28 Nov 2026): the workflows stay on GitHub's `ubuntu-latest` runners.

## Open

- `make e2e-v2` runs in no workflow: the v2 agent on the stack is checked only when someone runs it.
- The browser tests (`make e2e-web`) run in `full.yml` only, not on every PR: they need the whole stack (a few minutes
  more). The frontend's per-PR tests are unit tests in Node, without a DOM.
- The frontend has no coverage measurement.
- The PostGIS test in `src/agents/tests/test_v2_truth_osm.py` and the `infra/aws/pipeline` tests run in no workflow.
- `test_keeps_the_served_build_only` fails on macOS (`df --output` in `prune-builds.sh`); it passes on Linux (2 Dec).
- Thin spots: `mcp` is a stub with 2 tests; `ingest` is at 67 %.
- Coverage is statement coverage only, and the report is an XML artifact on the CI run, not published anywhere else.
