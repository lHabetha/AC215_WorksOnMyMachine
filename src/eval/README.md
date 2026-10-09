# eval

**Milestone:** MS3

Measures the MS1 success criteria: precision@k (k = min(100, true sites)) per concept and held-out state, recall, count vs registry; ANN recall vs brute force; LLM ablations. Every number tied to coordinates, chips and map links.

## Inputs and outputs

In: search results + registry truth tables. Out: `data/runs/{run_id}/` tables and an HTML report.

## Run

```bash
uv run python -m earthgrep_eval --concept solar_farm --state TX
docker compose run --rm eval --concept solar_farm --state TX   # if in compose, else: docker build -f src/eval/Dockerfile -t earthgrep-eval .
```

## Status

CLI skeleton.

## Open

Buffer distance for matching; which states are held out. See `docs/decisions.md`.
