# MS4: design and development

This file is the entry point for MS4 (branch `milestone4`). It maps each MS4 objective and deliverable to the code
and says how to run everything on one machine. MS3 material stays in [`docs/ms3/`](../ms3/README.md).

| Where | What |
|---|---|
| [`design-document/Earthgrep-MS4-Design-Document.pdf`](design-document/Earthgrep-MS4-Design-Document.pdf) | deliverable 1: the application design document (wireframes, user flow, architecture, data flow, sequence diagram, API table, code layout) |
| [`screenshots/`](screenshots/README.md) | the web app working end to end on the local stack |
| [`../testing.md`](../testing.md) | deliverable 5: test strategy, tools and how to run every test by hand |
| https://dev.earthgrep.com/app2 | the newest build from `main`, on AWS. Self-signup is open. |

## Rubric map

| MS4 item | Our answer | Where |
|---|---|---|
| Objective 1, deliverable 1: app design, code organization | design document; one uv workspace with one folder per component, frontend, backend and data science code apart | [design document](design-document/Earthgrep-MS4-Design-Document.pdf) §2, §3, §7; [`src/README.md`](../../src/README.md) |
| Objective 2, deliverable 2: APIs and frontend | public API `/api/v1` (FastAPI, OpenAPI 3.1) and the web app `/app2` (React, MapLibre), a chat next to a map; loading, error and empty states | [design document](design-document/Earthgrep-MS4-Design-Document.pdf) §1, §6; `src/api/`, `src/frontend/` (states: `src/frontend/src/app2/StatusWord.tsx`, `ChatPane.tsx`, `AgentTurn.tsx`, `FinalMessage.tsx`) |
| Containers, one command | every service has a Dockerfile; `make up-v2` starts Postgres, Redis, search, API, agent worker and web app | [Run it locally](#run-it-locally) |
| Screenshot of the app working end to end | the local stack, one question from the browser to the map | [`screenshots/`](screenshots/README.md) |
| Objective 3, deliverable 3: CI | GitHub Actions on every ready PR: lint and format (ruff, ESLint, Prettier), types (ty, tsc), lock check, API contract, secrets scan, unit and integration tests with test counts and coverage on the run page; frontend build. On each code merge to `main`: the system test (`system.yml`, builds the stack). On a milestone push: everything, including the browser tests (`full.yml`). Decisions D45, D48 | [`../testing.md`](../testing.md#github-actions), [`.github/workflows/`](../../.github/workflows/) |
| Objective 4, deliverable 4: automated tests | unit, integration and system tests for the API, the agent, the search service and the frontend, including browser tests with Playwright (`src/frontend/e2e/`); coverage report in CI, floor 70 % (the course asks 50 %) | [`../testing.md`](../testing.md) |
| Deliverable 5: test documentation | tools, strategy, how to run each suite by hand | [`../testing.md`](../testing.md) |

CI runs to look at: a ready PR with unit and integration tests and coverage per component
([run 46993535019](https://github.com/lHabetha/AC215_WorksOnMyMachine/actions/runs/46993535019): 1,158 passed,
coverage about 89 %), and the system test after a merge to `main`
([run 46994146177](https://github.com/lHabetha/AC215_WorksOnMyMachine/actions/runs/46994146177), 4 min 55 s), and
the full run with the browser tests, all 10 images and PostGIS
([run 47056201095](https://github.com/lHabetha/AC215_WorksOnMyMachine/actions/runs/47056201095), 3 Dec 2026, 12 min).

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

Every number below comes from a real run: the dev chat report (`infra/aws/ops/chat-report.sh`, PRs #394 and #395,
seconds per tool for each message on dev.earthgrep.com), the job events of the dev API, or the test named in the PR.

Where the time of a search goes, "solar farms in Rhode Island" on dev, three runs from 26 Nov to 1 Dec 2026:

| Part | Seconds |
|---|---|
| Whole message | 60 to 62 |
| Photo checks (`check`, two rounds, about 200 places) | 31 to 36 |
| Finding examples (`find_examples`) | 13 to 15 |
| Model turns (Sonnet, about 8) | 10 to 15 |
| Search over the index (`search`, two rounds) | 1 to 2 |

The index search itself is the fast part. The time goes to the AI looking at photos and to finding good examples.
So the MS4 work went there:

| Change | PR | Before | After | Measured on |
|---|---|---|---|---|
| Fewer Esri Wayback date lookups for the older photo of a change search | #286, on for dev in #361 | 100 before/after photo pairs in 57 to 81 s | 44 s, same number of sharp photos (43 of 100) | 130 places in Ontario, research VM, empty cache each run |
| Examples for floating things straight from an OpenStreetMap tag (`floating=yes`), time per lookup stage in the step output | #398 (with #397, #399) | "solar farms built on lakes in the Netherlands": 295 s, of which 187 s finding examples (1 Dec) | 168 s, of which 17 s finding examples (rerun on dev, 2 Dec) | dev |
| A refine in a cold region reads only the sampled rows from S3, not whole clusters | #344 | "wind turbines in Quebec": the refine round failed (65 GB to read, cap 20 GB) | the sample reads under a third of the region (test `test_a_sample_of_a_cold_region_fetches_only_its_rows`) | test on synthetic data, then dev |

After these changes the photo checks are the largest part of a search (129 of the 168 s in the Netherlands query,
which needs two photos per place). So we tried more checks at once on dev: 32 instead of 16
(`AGENT_HAIKU_CONCURRENCY` and `AGENT_VISION_CONCURRENCY`, PR #409), measured with fresh questions on 3 Dec 2026
(9:09 PM to 10:17 PM ET):

| Question | Checks at once | Whole message | Check time per place checked |
|---|---|---|---|
| solar farms in Rhode Island | 16 | 58 s | 204 ms (100 places) |
| solar farms in Connecticut | 16 | 65 s | 161, 161, 204 ms (three rounds) |
| golf courses in Delaware | 16 | 98 s | 303, 303 ms (two rounds) |
| solar farms in New Jersey | 32 | 76 s | 166, 182 ms (two rounds) |
| golf courses in Vermont | 32 | failed twice ("worker stopped") | |
| golf courses in Vermont | 16 again | 51 s | 198 ms (98 places) |

At 32 the checks were not faster per place, and two golf searches lost their worker in the middle of the job. The
agent worker has a 2 GiB memory limit on dev, so twice as many photos in memory at once is the likely cause; we did
not confirm it. We undid the change (PR #410) and the same Vermont question finished again. So raising this number
alone does not make the checks faster.

### Cost reduction

Done on 2 Dec 2026 (9:26 to 11:28 PM ET), with Pulumi and checks before each step. The run report is a comment on
PR #401. The dollar amounts are rough monthly list prices, not billed numbers. Cost Explorer shows the real drop only
after a few days.

| Change | Before | After | Rough saving per month |
|---|---|---|---|
| Search box | `i7ie.3xlarge` (x86, 96 GB RAM, 7.5 TB NVMe) | `im4gn.2xlarge` (ARM, 32 GB RAM, 3.75 TB NVMe) | ~$610 (~$1,140 to ~$530) |
| S3 data bucket | old build scratch 4,401 GB, old change store 4,394 GB, old 2025 index 1,967 GB, MassGIS 1,009 GB | deleted: 87,053 objects, 11,771 GB | ~$270 |
| Teammate VMs | `eg-research-anthony`, `eg-lab-luka`, 460 GB of root disks | deleted (their roles and logins stay) | ~$100 to $140 |
| **Total** | roughly $2.6k to $3.0k per month | roughly $1.6k to $2.0k per month | **~$1.0k** |

The new box serves the same index and change store. A search on it uses about 9.5 GB of RAM at peak, so 32 GB is
enough. Before the switch: a cold search (Quebec, read from S3) took 7.9 s and a hot one (Rhode Island) 0.4 s. After
the switch, "solar farms in Rhode Island" on dev gave 69 results in 34 s (3 Dec, 1:45 AM ET). The old box was deleted
only after dev and app both used the new one. MassGIS files and their IAM rights left this project.

## Team

| Name | GitHub | MS4 |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | lead; infrastructure, cost reduction, search agent |
| Luka Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | test documentation |
| Anthony Sciola | [@asciola](https://github.com/asciola) | CI and local CI mirror |
| Nic Bohm | [@nicbohm](https://github.com/nicbohm) | monitoring |
| Alvin Ekelund | [@alvinekelund](https://github.com/alvinekelund) | web app, write-up |

The MS4 column is a first draft; the team confirms it in the write-up.
