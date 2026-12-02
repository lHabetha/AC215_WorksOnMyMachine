# MS4: design and development

This file is the entry point for MS4 (branch `milestone4`). It maps each MS4 objective and deliverable to the code
and says how to run everything on one machine. MS3 material stays in [`docs/ms3/`](../ms3/README.md).

| Where | What |
|---|---|
| [`design.md`](design.md) | deliverable 1: the application design document (wireframes, user flow, architecture, data flow, sequence diagram, API table, code layout) |
| [`screenshots/`](screenshots/README.md) | the web app working end to end on the local stack |
| [`../testing.md`](../testing.md) | deliverable 5: test strategy, tools and how to run every test by hand |
| https://dev.earthgrep.com/app2 | the newest build from `main`, on AWS. Self-signup is open. |

## Rubric map

| MS4 item | Our answer | Where |
|---|---|---|
| Objective 1, deliverable 1: app design, code organization | design document; one uv workspace with one folder per component, frontend, backend and data science code apart | [`design.md`](design.md) §3, §4, §8; [`src/README.md`](../../src/README.md) |
| Objective 2, deliverable 2: APIs and frontend | public API `/api/v1` (FastAPI, OpenAPI 3.1) and the web app `/app2` (React, MapLibre), a chat next to a map; loading, error and empty states | [`design.md`](design.md) §2, §7; `src/api/`, `src/frontend/` |
| Containers, one command | every service has a Dockerfile; `make up-v2` starts Postgres, Redis, search, API, agent worker and web app | [Run it locally](#run-it-locally) |
| Screenshot of the app working end to end | the local stack, one question from the browser to the map | [`screenshots/`](screenshots/README.md) |
| Objective 3, deliverable 3: CI | GitHub Actions on every ready PR: lint and format (ruff, ESLint, Prettier), types (ty, tsc), lock check, API contract, secrets scan, unit and integration tests with test counts and coverage on the run page; frontend build. On each code merge to `main`: the system test (`system.yml`, builds the stack). On a milestone push: everything, including the browser tests (`full.yml`). Decisions D45, D48 | [`../testing.md`](../testing.md#github-actions), [`.github/workflows/`](../../.github/workflows/) |
| Objective 4, deliverable 4: automated tests | unit, integration and system tests for the API, the agent, the search service and the frontend, including browser tests with Playwright (`src/frontend/e2e/`); coverage report in CI, floor 70 % (the course asks 50 %) | [`../testing.md`](../testing.md) |
| Deliverable 5: test documentation | tools, strategy, how to run each suite by hand | [`../testing.md`](../testing.md) |

CI runs to look at: a ready PR with unit and integration tests and coverage per component
([run 46993535019](https://github.com/lHabetha/AC215_WorksOnMyMachine/actions/runs/46993535019): 1,158 passed,
coverage about 89 %), and the system test after a merge to `main`
([run 46994146177](https://github.com/lHabetha/AC215_WorksOnMyMachine/actions/runs/46994146177), 4 min 55 s).

## Run it locally

You need Docker, uv 0.12 or newer and Node 22 (Node only for frontend work).

```bash
git clone https://github.com/lHabetha/AC215_WorksOnMyMachine && cd AC215_WorksOnMyMachine
make up-v2        # builds and starts the whole stack; first build takes a few minutes
```

| URL | What |
|---|---|
| http://localhost:3000/app2 | the web app. On a fresh stack it asks for the first admin account: shared password `dev`, then any email and password. Later accounts use "Create an account". |
| http://localhost:9000/api/v1/health | the public API |
| http://localhost:9200/health | the search service |

The laptop stack needs no API key and no AWS login. The agent worker runs with a scripted model and fake tools
(`EARTHGREP_FAKES=1`, `infra/compose/laptop-v2.yml`), so a question gives the same answer every time.
`make down` stops it.

Checks on that stack:

```bash
make e2e-v2       # one message through the public API, rules on events, chat rows and the cost ledger
make e2e-web      # Playwright drives the web app in Chromium (once: cd src/frontend && npx playwright install chromium)
make sync && make test         # Python unit and integration tests with coverage
make ci-frontend               # frontend: types, lint, Vitest, build
```

## Beyond the deliverables

Besides the deliverables, MS4 had two engineering goals: faster searches and a smaller AWS bill.

### Query speed

Work in progress: measured numbers follow.

### Cost reduction

Work in progress: measured numbers follow.

## Team

| Name | GitHub | MS4 |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | lead; infrastructure, cost reduction, search agent |
| Luka Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | test documentation |
| Anthony Sciola | [@asciola](https://github.com/asciola) | CI and local CI mirror |
| Nic Bohm | [@nicbohm](https://github.com/nicbohm) | monitoring |
| Alvin Ekelund | [@alvinekelund](https://github.com/alvinekelund) | web app, write-up |

The MS4 column is a first draft; the team confirms it in the write-up.
