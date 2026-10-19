"""Public API. The frontend and the MCP server talk only to this service; it calls search (and later agents).
Draft endpoint list: docs/CONTEXT.md 5.10. OpenAPI at /docs and /openapi.json."""

import httpx
from fastapi import FastAPI, HTTPException

from earthgrep.config import Settings
from earthgrep.runlog import get_logger, run
from earthgrep.schemas import Health, SearchRequest, SearchResponse

settings = Settings()
DEPS = {"search": settings.search_url, "index": settings.index_url}
log = get_logger("api")
app = FastAPI(title="Earthgrep API", version="0.1.0")


def _probe(url: str) -> str:
    try:
        return "ok" if httpx.get(f"{url}/health", timeout=1.0).status_code == 200 else "error"
    except httpx.HTTPError:
        return "down"


@app.get("/health")
def health() -> Health:
    return Health(status="ok", component="api", deps={k: _probe(u) for k, u in DEPS.items()})


@app.post("/search")
def search(req: SearchRequest) -> SearchResponse:
    with run() as run_id:
        log.info("search", extra={"seeds": len(req.seeds), "year": req.year})
        try:
            r = httpx.post(
                f"{DEPS['search']}/search",
                json=req.model_dump(),
                timeout=settings.request_timeout_s,
                headers={"x-run-id": run_id},
            )
        except httpx.HTTPError as e:
            raise HTTPException(503, f"search service unreachable: {e}") from e
        if r.status_code != 200:
            raise HTTPException(r.status_code, r.json().get("detail", r.text))
        return SearchResponse.model_validate(r.json())
