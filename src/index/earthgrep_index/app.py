"""kNN service over one year and level (the ANN tier by default), held in RAM / page cache.

Backend: FAISS IVF index if one is built for EARTHGREP_INDEX_FACTORY (python -m earthgrep_index build), otherwise
exact brute force over the memory-mapped layer (docs/decisions.md D3). Loaded once at startup.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import numpy as np
from fastapi import FastAPI, HTTPException

from earthgrep.config import Settings
from earthgrep.runlog import get_logger
from earthgrep.schemas import Health, KnnHit, KnnRequest, KnnResponse
from earthgrep_index import backend
from earthgrep_index.backend import Backend

log = get_logger("index")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    year, level = settings.years[0], settings.ann_m
    state: dict[str, Backend | str] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        try:
            state["backend"] = backend.load(settings, year, level)
            log.info("backend loaded", extra={"year": year, "level_m": level, "exact": state["backend"].exact})
        except FileNotFoundError as e:
            state["error"] = f"no layer for {year} l{level}: {e}"
            log.warning("no backend", extra={"error": state["error"]})
        yield

    app = FastAPI(title="earthgrep-index", version="0.1.0", lifespan=lifespan)

    def get_backend() -> Backend:
        b = state.get("backend")
        if not isinstance(b, Backend):
            raise HTTPException(503, str(state.get("error", "index not loaded")))
        return b

    @app.get("/health")
    def health() -> Health:
        b = state.get("backend")
        kind = "none" if not isinstance(b, Backend) else ("exact" if b.exact else "faiss")
        return Health(status="ok", component="index", deps={"backend": kind})

    @app.post("/knn")
    def knn(req: KnnRequest) -> KnnResponse:
        b = get_backend()
        if req.level_m not in (None, b.layer.level_m):
            raise HTTPException(400, f"this index serves l{b.layer.level_m}, not l{req.level_m}")
        if req.year != year:
            raise HTTPException(400, f"this index serves {year}, not {req.year}")
        if req.bbox is not None:
            raise HTTPException(501, "bbox filtering not implemented yet; see src/index/README.md")
        q = np.asarray(req.vector, np.float32)
        hits = b.search(q / np.linalg.norm(q), req.k)
        cells = b.layer.cell_ids(hits.ids)
        lat, lon = b.layer.latlon(hits.ids)
        return KnnResponse(
            hits=[
                KnnHit(cell_id=int(c), score=float(s), lat=float(la), lon=float(lo))
                for c, s, la, lo in zip(cells, hits.scores, lat, lon, strict=True)
            ],
            level_m=b.layer.level_m,
            exact=b.exact,
        )

    return app


app = create_app()
