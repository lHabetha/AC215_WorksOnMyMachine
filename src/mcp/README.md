# mcp

**Status: stub, planned for MS3. Not used in MS2.**

**Milestone:** MS3

MCP server exposing the API as tools (find_similar, search, list_concepts, query, export) to Claude or any MCP client. Calls the API over HTTP only.

## Inputs and outputs

In: MCP tool calls. Out: compact GeoJSON and counts.

## Run

```bash
uv run python -m earthgrep_mcp --api-url http://localhost:9000
docker compose run --rm mcp --api-url http://localhost:9000   # if in compose, else: docker build -f src/mcp/Dockerfile -t earthgrep-mcp .
```

## Status

CLI skeleton; add the `mcp` SDK dependency when implementing.

## Open

Transport (stdio for local clients, streamable HTTP for the hosted one). See `docs/decisions.md`.
