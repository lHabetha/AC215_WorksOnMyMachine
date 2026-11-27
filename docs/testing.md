# Testing and CI

How Earthgrep is tested: what each suite covers, how to run it on your own machine, and what GitHub Actions runs and
when. CI runs on a monthly minutes budget, so **the default place to run checks is your machine** (`make ci-local`),
and GitHub re-checks a PR once it is ready for review. Decisions: D34 (4 Nov 2026, the minutes budget) and D45
(27 Nov 2026, no CI on drafts, local mirror of CI, optional self-hosted runner) in [`decisions.md`](decisions.md).
[`ms2/ci.md`](ms2/ci.md) is the MS2 record (18 jobs per run) and is kept as submitted.

## What to run when

| When | Run | Time on a laptop |
|---|---|---|
| every commit | pre-commit hooks (`make hooks` once per clone): ruff check + format (also the Python blocks in `.md` files), ty, `uv lock --check`, large files, merge markers, TOML/YAML syntax, private keys | seconds |
| before pushing, and before marking a draft PR ready | `make ci-local`: exactly what `ci.yml` runs (below) | ~1.5 min (M-series Mac, 27 Nov 2026) |
| you changed `src/frontend/` or the API contract | `make ci-frontend`: exactly what `frontend.yml` runs | ~2 min |
| you changed compose, a Dockerfile or the stack wiring | `make e2e`, `make smoke`, `make build` (or Actions, Full, Run workflow on the branch) | 5–15 min |
| you changed the v2 agent's loop or tools | `make e2e-v2` (the CP2 message on the laptop stack, rules on its events and rows) | ~5 min |
| you changed something that reads public data | `make test-network` | minutes, downloads to `data/cache` |

## The suites

**Unit tests** (`uv run pytest`, `make test`). Every component has a `tests/` folder (`src/<component>/tests/`, run
together from the repo root; importlib mode, so test files need no `__init__.py`). 1,233 tests are collected; 46 are
marked `network` and deselected by default. No test needs real data or a real model:

- `earthgrep.testing` (`src/common/earthgrep/testing.py`) writes synthetic layers: random unit vectors around a few
  cluster centres, masked cells, and tiles in two UTM zones, one north-up and one south-up (AEF stores them south-up).
- The agent tests replay recorded Claude turns (`src/agents/tests/fixtures/`) or a scripted model, with fake tools and a
  fake search service, so the loop, the tools and the stop rules are tested without an API key.
- Coverage floor **70 %** (`[tool.coverage.report]` in `pyproject.toml`, the MS5 target); 88.9 % on 27 Nov 2026.
  Raise the floor, never lower it; `pytest --cov` fails under it.

**Markers** (`[tool.pytest.ini_options]` in `pyproject.toml`):

| Marker | Tests | Needs | Without it |
|---|---|---|---|
| `network` | 46 | internet (Source Cooperative, Overpass, Nominatim, ...) | deselected; `make test-network` runs only these |
| `postgres` | 10 | an empty `postgres:16`: `EARTHGREP_TEST_PG_DSN`, else a throwaway docker container | skipped when neither is there |
| `postgis` | 8 | the Rhode Island PostGIS (`src/tools/tests/postgis_ri.sh`, `EARTHGREP_TEST_OSM_DSN`) | skipped; `full.yml` runs them |

**API contract** (`make openapi`, `scripts/check_openapi.sh`): exports FastAPI's generated spec and runs `oasdiff
breaking` against [`ms2/api/openapi.yaml`](ms2/api/openapi.yaml); fails if a contract path or schema is missing. The
frontend generates its types from the same file (`npm run gen:api`), and `frontend.yml` fails when they are stale.

**Frontend** (`src/frontend`, `make ci-frontend`): `tsc`, ESLint + Prettier, Vitest (33 test files) and `vite build`.

**Stack** (Docker): `make e2e` (`scripts/e2e_laptop.sh`: the laptop stack with the fake agent, one query through the
public API, the `query_runs` row), `make smoke` (`scripts/smoke.sh`: compose up on `data/sample`, health checks through
the proxy, compose down), `make e2e-v2` (`scripts/e2e_v2.sh`), `make build` (every image).

**By hand, not in CI** (they need a deployed stack, a browser, a password or money):

| Script | What |
|---|---|
| `scripts/e2e_browser.mjs`, `scripts/e2e_app2.mjs` | Playwright runs through the web app with screenshots |
| `scripts/live_prompts.py` | real Sonnet and Haiku on a deployed v2 stack, judged by the v2 rules |
| `scripts/bench_queries.py` | result quality (precision of shown places, recall against frozen OSM truth in `scripts/truth/`), tracked in W&B (D37, [`agent/benchmark.md`](agent/benchmark.md)) |

## GitHub Actions

Five workflows in `.github/workflows/`; each job runs only on the paths it covers, and a newer push to the same branch
cancels the running one.

| Workflow | Runs on | Job | Billed minutes |
|---|---|---|---|
| `ci.yml` | PRs that are ready for review, except docs-only and frontend-only; `milestone*` pushes; manual | lock, ruff, ty, API contract, gitleaks over the PR's commits, unit tests + coverage (experiments/infra-only PRs: no tests) | ~3 |
| `frontend.yml` | ready PRs touching `src/frontend/`, the API contract or `scripts/ci/` | gitleaks, schema diff, types, lint, Vitest, build | ~2 |
| `docs.yml` | ready PRs touching `docs/` or `*.md` | ruff format (Markdown), gitleaks | ~1 |
| `monitoring.yml` | ready PRs touching `infra/aws/monitoring*` | isolated monitoring checks, no AWS credentials (D36) | ~5 |
| `full.yml` | nightly 08:00 UTC on what `main` changed that day; ready PRs touching compose, Dockerfiles, `uv.lock`, `pyproject.toml`, `infra/compose`, `infra/geo` or the stack scripts; manual; `milestone*` pushes | PostGIS (~4), e2e + smoke (~6), all 10 images (~10), each only when its files changed | 1–20 |

**Draft PRs get no CI** (D45). Open a PR as a draft while working, run `make ci-local` yourself, and mark it ready for
review when it is done: that runs the jobs once. Pushes to `main` run nothing (the PR run checked the same code;
`full.yml` re-checks `main` overnight). To run the slow suites on a risky branch: Actions, Full, Run workflow.

### The minutes budget

The repo is private and owned by a GitHub Free account: **2,000 Actions minutes a month**, every job rounded up to a
whole minute, charged to the owner's account. When they are gone, every job fails within seconds with "The job was not
started because recent account payments have failed or your spending limit needs to be increased".

From the Actions history (27 Nov 2026): the MS2 layout (18 jobs, on the PR and again on the merge) used about 9,200
billed minutes from 20 Oct to 4 Nov, 4,260 of them on 30 Oct. 1–4 Nov used 2,097, so every run from 5 Nov on was
refused; the D34 layout went live on 4 Nov and has not run a full month yet. At the pace of 5–27 Nov (113 code PR
pushes, 100 docs pushes, 30 frontend, 20 full on PRs, 23 nightly) it would cost roughly 1,100–1,500 minutes a month,
before D45 drops the draft runs. Pushing every small commit from an agent session is what spends the budget: push when
a piece is done, after `make ci-local`.

If the budget is still too small, in order of how much they save:

1. **Make the repository public.** Standard GitHub-hosted runners are free and unmetered for public repositories. The
   repo has no secrets in it (gitleaks runs on every PR); course PDFs stay out (`CourseMaterials/` is ignored).
2. **GitHub Pro on the owner's account** (free with the GitHub Student Developer Pack): 3,000 minutes a month.
3. **A self-hosted runner** (no minutes charged by GitHub; the machine costs whatever it costs). `ci.yml`, `docs.yml`
   and `frontend.yml` read the repository variable `CI_RUNS_ON` (Settings, Secrets and variables, Actions,
   Variables); unset, they use `ubuntu-latest`. To switch: register a Linux runner with Docker under Settings,
   Actions, Runners with a label (e.g. `earthgrep-ci`), then set `CI_RUNS_ON=earthgrep-ci`; delete the variable to go
   back. `full.yml` and `monitoring.yml` stay on GitHub's runners (`full.yml` deletes preinstalled toolchains to make
   disk room). A runner executes the code of every PR, so it belongs on a machine with no production credentials, not
   on an App, search or data VM.
