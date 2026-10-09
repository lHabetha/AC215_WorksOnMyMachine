"""Multi-tier search: seeds -> query vector -> candidates -> refined objects.

Phases (levels from Settings.tiers, all [open] in docs/decisions.md D3):
1. coarse (optional, e.g. l320): brute-force score in RAM via index, keep the top regions.
2. ANN (l80 or l40): kNN candidates from index, restricted to phase-1 regions if any.
3. fine (l20 or l10): read the candidates' children from the stored fine layer (l20) or the source COGs
   (l10, range reads), re-score, then grow objects with earthgrep.objects.
MS2 target: phases 2+3 for a mean-of-seeds query vector over the stored layers, end to end on one command.
"""

import os

from fastapi import FastAPI, HTTPException

from earthgrep.config import Settings
from earthgrep.runlog import get_logger
from earthgrep.schemas import Health, SearchRequest, SearchResponse

settings = Settings.from_env()
INDEX_URL = os.environ.get("EARTHGREP_INDEX_URL", "http://localhost:9100")
log = get_logger("search")
app = FastAPI(title="earthgrep-search", version="0.1.0")


@app.get("/health")
def health() -> Health:
    return Health(status="ok", component="search")


@app.post("/search")
def search(req: SearchRequest) -> SearchResponse:
    raise HTTPException(501, f"search not implemented yet (tiers {settings.tiers.levels}); see src/search/README.md")
