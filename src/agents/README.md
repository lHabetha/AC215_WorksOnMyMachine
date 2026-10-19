# agents

**Status: stub, planned for MS3. Not used in MS2.**

**Milestone:** MS3

All LLM roles in one service: planner (text → structured query), seed check, verifier (chips → keep/drop + reason). LLMs never touch the vector layers. Seed check and verifier are measured as ablations.

## Inputs and outputs

`POST /plan`, `/check-seeds`, `/verify`.

## Run

```bash
uv run uvicorn earthgrep_agents.app:app --reload --port 9300
# or as part of the stack: make up
```

## Status

Stub endpoints (501).

## Open

LLM provider (Gemini on Vertex vs Claude); chip source (Sentinel-2 vs Esri). See `docs/decisions.md`.
