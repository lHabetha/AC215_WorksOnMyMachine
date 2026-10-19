# search

**Milestone:** MS2

Runs the search phases: optional coarse pass → ANN candidates from `index` → re-score children at the fine tier → grow objects (`earthgrep.objects`).

## Inputs and outputs

In: `SearchRequest` (seeds, year, bbox). Out: `SearchResponse` (objects with score, area, centroid; tiers used; run_id).

## Run

```bash
uv run uvicorn earthgrep_search.app:app --reload --port 9200
# or as part of the stack: make up
```

## Status

Service with `/health`; `/search` returns 501. MS2 target: mean-of-seeds vector, ANN + fine tiers, objects.

## Open

Tier levels (D3). See `docs/decisions.md`.
