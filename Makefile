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

up:              ## local stack on data/sample: map :3000, API :9000
	docker compose up --build

down:
	docker compose down

build:           ## build every image
	docker compose --profile jobs build
	for c in agents mcp probes eval; do docker build -f src/$$c/Dockerfile -t earthgrep-$$c . || exit 1; done

smoke:           ## compose up on data/sample, check health end to end, compose down (as in CI)
	scripts/smoke.sh

sample:          ## Rhode Island cluster index (k = 256) from public data only -> data/sample/index (git-ignored)
	uv run python -m earthgrep_index.clusters sample --store data/sample --scratch data/sample/work

sample-docker:   ## the same inside the pipeline image
	docker compose --profile jobs run --rm sample
