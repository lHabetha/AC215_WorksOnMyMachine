# Common tasks. Everything Python goes through uv (one workspace, one lock file).
.PHONY: sync lint fmt test up down build

sync:            ## install all workspace packages + dev tools into .venv
	uv sync --all-packages

lint:            ## ruff lint + format check (same as CI)
	uv run ruff check .
	uv run ruff format --check .

fmt:             ## auto-fix lint and format
	uv run ruff check --fix .
	uv run ruff format .

test:            ## all component tests with coverage
	uv run pytest --cov=src --cov-report=term-missing:skip-covered

up:              ## local stack on data/sample: map :3000, API :9000
	docker compose up --build

down:
	docker compose down

build:           ## build every image (same as CI)
	docker compose --profile jobs build
	for c in agents mcp probes eval; do docker build -f src/$$c/Dockerfile -t earthgrep-$$c .; done
