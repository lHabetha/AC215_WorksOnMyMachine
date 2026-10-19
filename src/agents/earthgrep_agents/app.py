"""LLM roles (MS3). LLMs never touch the vector layers (docs/CONTEXT.md 16.4).

- /plan: user text -> structured query (concept, OSM tags, region, years, seeds).
- /check-seeds: chips of candidate seeds -> keep/drop + reason, balance seeds across regions.
- /verify: chips of top-k results -> keep/drop + reason, logged per run_id.
Seed check and verifier are measured as ablations against the plain probe/search (MS1 proposal).
LLM provider is [open] (Gemini on Vertex vs Claude), docs/CONTEXT.md 13.
"""

from fastapi import FastAPI, HTTPException

from earthgrep.schemas import Health

app = FastAPI(title="earthgrep-agents", version="0.1.0")


@app.get("/health")
def health() -> Health:
    return Health(status="ok", component="agents")


@app.post("/plan")
@app.post("/check-seeds")
@app.post("/verify")
def not_yet() -> None:
    raise HTTPException(501, "agents not implemented yet (MS3); see src/agents/README.md")
