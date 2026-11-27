# MS2: CI/CD and how we developed

Every change to the code reaches `milestone2` the same way: a feature branch, a pull request, a green CI run, a
squash merge. CI is one GitHub Actions workflow, [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). It runs
on every pull request and on every push to `main` and `milestone*`. Deploys to the VMs are not automated yet (see
[What is not CI yet](#what-is-not-ci-yet)).

## Since 4 Nov 2026: CI on a minutes budget

> **Current state:** [`docs/testing.md`](../testing.md) (since 27 Nov 2026, D45: drafts get no CI, `make ci-local`
> mirrors the per-PR job). This section and the ones below are the record as of 4 Nov and MS2.

The MS2 layout below cost about 33 billed minutes per run (18 jobs, each rounded up to the minute) and ran twice per
PR (on the PR and again on the merge to `main`). GitHub Free gives this private repo 2,000 minutes a month, which that
spent in a few days. CI is now four workflows (decision D34 in `docs/decisions.md`):

| Workflow | When | Jobs | Billed minutes |
|---|---|---|---|
| `ci.yml` | every PR push except docs-only and frontend-only; `milestone*` pushes; manual | one job: lock, ruff, ty, API contract, gitleaks over the PR's commits, unit tests + coverage floor (drafts: no tests; experiments/infra-only PRs: no tests) | ~3 |
| `frontend.yml` | PRs touching `src/frontend/`, the API contract or `scripts/ci/` | one job: gitleaks, schema diff, types, lint, Vitest and build (drafts: no Vitest, no build) | ~2 |
| `docs.yml` | PRs touching `docs/` or `*.md` | one job: ruff format (Markdown), gitleaks over the PR's commits | ~1 |
| `full.yml` | nightly 3 AM Boston on what `main` changed that day; PRs touching compose, Dockerfiles, `uv.lock`, `pyproject.toml`, `infra/compose`, `infra/geo` or the stack scripts; manual run on any branch; `milestone*` pushes | `postgis` (~4), `stack` = e2e then smoke in one job (~6), `images` = all 10 Dockerfiles in one job (~10), each only when its files changed | 1–20 |

Pushes to `main` no longer run CI: every merge already passed its PR run, and `full.yml` re-checks `main` overnight.
To run the slow suites on a risky PR by hand: Actions, Full, Run workflow, pick the PR's branch (or `workflow_dispatch`
through the API). Every job has a `timeout-minutes`, so a hung compose stack cannot burn hours. The tables below
describe the MS2 layout as submitted.

## The development loop

```
branch from milestone2 ──> commit (pre-commit: ruff, ty, uv.lock, large files, private keys)
        │
        └──> push ──> pull request into milestone2 ──> CI: 18 checks
                          │                              │ red: fix on the branch, push again
                          │                              ▼
                          └── update from milestone2 ──> green ──> squash merge (one commit per PR)
                                                                     │
                                                                     ▼
                                     CI runs again on the merged milestone2 (push event)
                                                                     │
                                                                     ▼
                                     Linus deploys: infra/gcp/deploy.sh <vm> milestone2 (manual)
```

- **Branches:** one per piece of work (`ms2/search`, `ms2/agent`, `ms2/geo`, `ms2/imagery`, …). Several Claude Code
  sessions built pieces in parallel, each in its own git worktree and branch, and each opened its own PR.
- **Rules (team rule; branch protection needs GitHub Pro):** never push directly to `main` or `milestone2`, never
  force-push, squash-merge only after a fully green run, and update the branch from `milestone2` first so CI tests
  what will actually land. No stacked PRs.
- **Local checks first:** `make hooks` installs the pre-commit hooks (`.pre-commit-config.yaml`): ruff check + format,
  ty, `uv lock --check`, check-added-large-files (2 MB), merge-conflict markers, TOML/YAML syntax, private keys.
  The Makefile mirrors CI: `make check`, `make test`, `make smoke`, `make e2e`, `make openapi`.

## The CI jobs (18 checks per run)

| Check | What it runs | What it protects |
|---|---|---|
| `lint, types, lock` | `uv lock --check`, `ruff check`, `ruff format --check` (also the Python blocks inside Markdown), `ty check` | one lock file for the uv workspace; style and types across all `src/` packages |
| `unit tests + coverage` | `pytest --cov` over all packages, with fakes for Claude (recorded turns), the tools and the search service; network tests deselected | behaviour of every component; **coverage floor 70 %** (`pyproject.toml`), currently **87.1 %** (297 passed, 10 skipped) |
| `osm_find on PostGIS (Rhode Island)` | builds a local PostGIS like the Geo VM from the Rhode Island extract (`src/tools/tests/postgis_ri.sh`), runs `pytest -m postgis` | the PostGIS backend of `osm_find` returns what the Overpass backend returns (6 tests) |
| `frontend (schema, types, lint, tests, build)` | `npm ci`; regenerate the API types from `openapi.yaml` and fail on any diff; `tsc`; ESLint; Vitest; `vite build` | the web app compiles against the current contract (55 tests in 6 files) |
| `gitleaks (full history)` | gitleaks 8.30 over the whole git history | no secret ever enters the repo, not even in an old commit |
| `build <component>` × 10 | `docker build` of `ingest`, `labels`, `index`, `search`, `api`, `agents`, `mcp`, `probes`, `eval`, `frontend` (layer cache in GitHub Actions) | every Dockerfile builds from a clean checkout |
| `API contract (oasdiff)` | `scripts/check_openapi.sh`: exports FastAPI's generated spec, runs `oasdiff breaking` against `docs/ms2/api/openapi.yaml`, fails if a contract path or schema is missing | the API keeps the contract the frontend is built against |
| `end-to-end (fake agent)` | `scripts/e2e_laptop.sh`: the whole stack with `docker compose`, fake agent and fake search (no index data), one query through the public API (session, job, events), checks the `query_runs` and `agent_traces` rows | the request path works: API → Redis queue → agent worker → Postgres (the real search is covered by unit tests on a synthetic index) |
| `compose smoke test` | `scripts/smoke.sh`: compose up (no index data), healthchecks, the web page and the API's health/session/401 answers through the proxy, compose down | the compose file and the service wiring start cleanly |

CI grew with the code: the repo-structure PR set up tests and the Docker matrix; the tooling commit added lint/types/lock,
gitleaks and the compose smoke test; #17 (API + agent) added the API contract check and the end-to-end test; #21 (web
app) added the frontend job; #19 (Geo VM) added the PostGIS job.

`end-to-end` and `smoke` start only after `lint` and `unit tests` pass. Newer pushes to the same branch cancel the
running CI (`concurrency`), which is why the history shows some cancelled runs.

## How CI was used on 19–20 Oct (GitHub Actions history)

66 workflow runs from 19 Oct to 20 Oct 21:35 UTC: 58 green, 2 red, 6 cancelled by a newer push. Every PR into `milestone2` (#10, #12–#28)
was merged after a green run of all checks, and every one of the 18 pushes to `milestone2` (the merged state) was green.

| PR | Branch | Runs | What CI showed |
|---|---|---|---|
| #12 index build | `ms2/index-build` | 1 | green |
| #13 serving infra | `ms2/infra` | 2 | green |
| #14 search | `ms2/search` | 3 | green; index, sites, vectors and BLAS-thread tests in `src/search/tests` |
| #16 tools | `ms2/tools` | 3 (2 cancelled) | green |
| #17 API + agent | `ms2/agent` | 2 | green; harness tests on recorded Claude turns, API tests, end-to-end with the fake agent |
| #18 imagery | `ms2/imagery` | 2 | green; NAIP reads, chip size, merge distance and sweeper tests |
| #19 geo | `ms2/geo` | 2 | green, including the new PostGIS job |
| #20 contract 1.1.0 | `ms2/contract-1.1` | 3 (1 red, 1 cancelled) | **red first:** oasdiff reported the 1.1.0 schemas `ToolData`, `Seed`, `SeedsData`, `CheckData` missing from FastAPI's spec, and an API unit test failed. Fixed by adding those pydantic models to the API (`3a37205`), then green with 0 contract errors |
| #21 web app | `ms2/frontend` | 2 (1 red) | **red first:** gitleaks flagged `const KEY = "…"` in `conversations.ts` (a browser-storage slot name, a false positive). Fixed by renaming the constant to `STORAGE` and recording the fingerprint in `.gitleaksignore` |
| #22 integration docs | `ms2/integration-docs` | 1 | green; full suite on the merged state: 290 passed, 10 skipped |
| #23 query analysis | `ms2/query-analysis` | 2 | green (docs + experiment scripts; CI excludes `experiments/`) |
| #24 cache race | `ms2/vectors-cache-race` | 1 | green; three new tests reproduce the production `FileNotFoundError` with fake COG blocks. They fail on the old code and pass with the fix, so CI proves the bug stays fixed |
| #25 top-100 checks | `ms2/agent-100` | 2 (1 cancelled) | green; tests for seed matching, seed results without a new image, `finish` keeping every confirmed site |
| #26, #27 docs | `docs/ms2-*` | 1 each | green |
| #28 password screen at `/` | `ms2/skip-landing` | 1 | green |

So CI stopped two problems before they reached `milestone2`: a contract mismatch between the frontend's spec and
the API (#20), and a secret-scanner hit that needed a decision (#21). It also turned a live production bug into a
permanent test (#24, the eviction race), and the stuck-job sweeper (#18) is covered by its own tests.

## What is not CI yet

- **Deploys are manual.** Linus runs `infra/gcp/deploy.sh <vm> milestone2` over IAP SSH: `git fetch` + checkout with
  a read-only deploy key, `docker compose build`, `up`, then a health check. Both App VMs are deployed to the same
  commit; `/api/v1/health` reports the running version. This is deliberate for MS2: one person controls what runs.
- **No image registry.** Images are built on each VM from the checked-out commit. CI builds every image but does not
  push it.
- **Later (CD):** build once in CI and push to Artifact Registry, deploy from GitHub Actions on merge (with a manual
  approval for `app`, automatic for a password-protected `dev.earthgrep.com`), secrets from Secret Manager instead
  of `.env` files, the frontend as a Cloudflare Worker deployed from Actions, and a nightly job that runs the
  network tests (`make test-network`) and a live smoke query.
