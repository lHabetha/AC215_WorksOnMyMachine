# api

**Milestone:** MS2 skeleton, MS3

The public FastAPI service. The frontend and the MCP server only talk to this. OpenAPI at `/docs` is the contract.

## Inputs and outputs

`GET /health` (with downstream status), `POST /search` (forwards to `search` with a run id). Planned: CONTEXT §5.10.

## Run

```bash
uv run uvicorn earthgrep_api.app:app --reload --port 9000
# or as part of the stack: make up
```

## Status

Health and search forwarding work; downstream search is a stub.

## Open

Auth and rate limits before MS5. See `docs/decisions.md`.
