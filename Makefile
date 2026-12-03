# Common tasks. Everything Python goes through uv (one workspace, one lock file). `make check` = what CI runs first.
.PHONY: sync hooks lint fmt typecheck check test test-network up down build smoke sample sample-docker

sync:            ## install all workspace packages + dev tools into .venv
	uv sync --all-packages

hooks:           ## install the git pre-commit hooks (once per clone)
	uv run pre-commit install

lint:            ## ruff lint + format check
	uv run ruff check .
	uv run ruff format --check .

fmt:             ## auto-fix lint and format
	uv run ruff check --fix .
	uv run ruff format .

typecheck:       ## ty over src/
	uv run ty check

check: lint typecheck  ## lint + types + lock file, as in CI
	uv lock --check

test:            ## unit tests with coverage (fails under the floor in pyproject.toml); network tests skipped
	uv run pytest --cov

test-network:    ## tests that read real public data (Source Cooperative, ...); downloads to data/cache
	uv run pytest -m network

# What GitHub's per-PR jobs run, on this machine and for free (docs/testing.md). Run before pushing, and before marking
# a draft PR ready: drafts get no CI at all (D45). BASE is what the branch will merge into.
BASE ?= origin/main
.PHONY: ci-local ci-frontend
ci-local:        ## ci.yml locally: lock, ruff, ty, API contract, gitleaks over the branch's commits, tests + coverage
	uv lock --check
	uv sync --all-packages --frozen
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check
	@# oasdiff and gitleaks run as containers: without Docker both are skipped, loudly (CI still runs them)
	@if docker info >/dev/null 2>&1; then \
		scripts/check_openapi.sh && \
		BASE_SHA=$$(git merge-base $(BASE) HEAD) HEAD_SHA=$$(git rev-parse HEAD) scripts/ci/gitleaks.sh; \
	else echo "*** API contract (oasdiff) and gitleaks SKIPPED: Docker is not running ***"; fi
	uv run pytest --cov

ci-frontend:     ## frontend.yml locally: schema diff, types, lint, Vitest, build
	cd src/frontend && npm ci && npm run gen:api && git diff --exit-code src/api/schema.d.ts && \
		npm run typecheck && npm run lint && npm test && npm run build

LAPTOP := docker compose -f docker-compose.yml -f infra/compose/laptop.yml --profile data --profile worker

up:              ## whole stack on one machine with data/sample (all profiles but the tunnel): map :3000, API :9000
	$(LAPTOP) up --build

down:
	$(LAPTOP) down

.PHONY: up-core up-app
up-core:         ## on the Core VM (as root, in /opt/earthgrep/repo): data + search; .env sets COMPOSE_FILE/PROFILES
	infra/gcp/vm/deploy-vm.sh

up-app:          ## on an App VM (as root, in /opt/earthgrep/repo): api, agents, tunnel
	infra/gcp/vm/deploy-vm.sh

build:           ## build every image
	docker compose --profile jobs build
	for c in agents mcp probes eval; do docker build -f src/$$c/Dockerfile -t earthgrep-$$c . || exit 1; done

smoke:           ## compose up on data/sample, check health end to end, compose down (as in CI)
	scripts/smoke.sh

.PHONY: e2e openapi
e2e:             ## `make up` stack with the fake agent: login, one query, poll to done, query_runs row (as in CI)
	scripts/e2e_laptop.sh

.PHONY: up-v2 e2e-v2
up-v2:           ## `make up` with the v2 agent (AGENT_HARNESS=v2, scripted model, fakes): new app at :3000/app2
	$(LAPTOP) -f infra/compose/laptop-v2.yml up --build

e2e-v2:          ## CP2 on the laptop: one v2 message (polygon, examples, search, check, LR, show), rules on events/chat/ledger
	scripts/e2e_v2.sh

.PHONY: e2e-web
e2e-web:         ## `make up-v2` stack, then Playwright drives the web app in Chromium (src/frontend/e2e/)
	scripts/e2e_web.sh

openapi:         ## FastAPI's generated spec vs docs/ms2/api/openapi.yaml (oasdiff breaking + missing paths)
	scripts/check_openapi.sh

sample:          ## Rhode Island cluster index (k = 256) from public data only -> data/sample/index (git-ignored)
	uv run python -m earthgrep_index.clusters sample --store data/sample --scratch data/sample/work

sample-docker:   ## the same inside the pipeline image
	docker compose --profile jobs run --rm sample
