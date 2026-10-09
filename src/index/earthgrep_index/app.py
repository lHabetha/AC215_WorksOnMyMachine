"""kNN over one level of embeddings, held in RAM.

MS2: exact brute force (int8 -> float32 chunks, matmul) over the ANN-tier layer; returns exact=True.
MS3: an ANN index over the same layer (library and parameters [open], docs/decisions.md D3), built by
`python -m earthgrep_index build` and loaded at start. The optional coarse tier (e.g. l320, 84 M cells for CONUS)
stays brute force: it fits in RAM and an exact scan takes well under a second.
"""

from fastapi import FastAPI, HTTPException

from earthgrep.config import Settings
from earthgrep.runlog import get_logger
from earthgrep.schemas import Health, KnnRequest, KnnResponse

settings = Settings.from_env()
log = get_logger("index")
app = FastAPI(title="earthgrep-index", version="0.1.0")


@app.get("/health")
def health() -> Health:
    return Health(status="ok", component="index")


@app.post("/knn")
def knn(req: KnnRequest) -> KnnResponse:
    level = req.level_m or settings.tiers.ann_m
    raise HTTPException(501, f"knn not implemented yet (level l{level}); see src/index/README.md")
