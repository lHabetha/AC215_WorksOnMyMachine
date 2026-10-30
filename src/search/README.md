# search

**Milestone:** MS2

The search service on `eg-core` (port 9200, behind the search gate; `X-Internal-Token` required on `/v1/*`):

- `POST /v1/search`: a 64-d query vector → sites, over the clustered, state-sharded l40 index
  (`index.py` plan + process-parallel scan, `sites.py` merge + exclude).
- `POST /v1/change`: a query vector and two layers (`l40-2018` → `l40-2023`) → sites that became (or stopped
  being) like the query between them (`change.py`: anchor-year scan above a line, join the other year by cell id). Off unless
  `EARTHGREP_CHANGE=1` (501 otherwise); nothing calls it yet.
- `POST /v1/vectors`: points / polygons → decoded, normalised vectors read from Google's AlphaEarth COGs
  (`vectors.py`, block cache in RAM + on disk).
- `GET /health`: `status` ok / loading / error, `loaded`, `build_id`.

Design, measurements and deviations from the contract: [docs/ms2/search.md](../../docs/ms2/search.md).

## Run

```bash
EARTHGREP_INDEX_DIR=data/sample/index SEARCH_INTERNAL_TOKEN=dev uv run uvicorn earthgrep_search.app:app --port 9200
uv run pytest src/search                                  # synthetic index; RI-sample tests when data/sample/index exists
uv run python -m earthgrep_search.bench recall --regions US-RI   # recall / latency / vectors measurements
```
