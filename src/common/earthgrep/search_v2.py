"""Search service v2 API (contract P07, docs/agent/CONTRACTS.md): request/response models, the scan rule and the
client protocol the agent codes against. Shared here so agents and the search service import one definition.

All additive to the MS2 service (src/search/earthgrep_search/app.py): the old /v1/search body keeps working and
means what it meant (scan_fraction / min_cells). New fields and endpoints:

- POST /v1/search   + scan_rule, scope_id, return_cells, cell_vectors; k_sites up to 500       (P16, P17, P21)
- POST /v1/vectors  + return_cells: an outline's cells (<= 20 closest to its own mean)           (P17)
- POST /v1/sample   random background cells from a scope                                          (P18)
- POST /v1/scopes, GET /v1/scopes/{scope_id}: polygon masks                                      (P20)
- POST /v1/lr       train an anchored LR on labelled cells + background and scan with it, in one call  (P35)
- POST /v1/change   cells that became like a vector between two years, or stopped being like it (the change store,
                    docs/multiyear-change-store.md); the service's own models are in earthgrep_search.app

Cells are earthgrep.grid ids (int64). Vectors stay on the search box: LR takes cell ids, not vectors.
"""

import math
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from earthgrep.agent_schemas import (
    EMBED_DIM,
    LR_BACKGROUND_CELLS,
    LR_BACKGROUND_EXCLUDE_M,
    LR_DIRECTION_DIM,
    LR_EXAMPLE_CELLS,
    LR_SCAN_CAP_CELLS,
    LR_SCAN_FRACTION,
    MAX_BEST_CELLS,
    MAX_POTENTIAL,
    SCAN_FRACTION,
    SCAN_N_CELLS,
    layer_name,
)

LAYER_PATTERN = r"^l\d+-\d{4}$"
V2_LAYER = layer_name(40)  # l40-2025


class ScanRule(StrEnum):
    """How many cells a scan reads; the service computes it from the scope (scan_cells())."""

    base = "base"  # initial search: max(0.6 % of the scope's cells, n)
    lr = "lr"  # refine: max(base, min(4 % of the scope's cells, LR cap))


def scan_cells(rule: ScanRule, scope_cells: int, n: int = SCAN_N_CELLS) -> int:
    """Cells a scan reads for a scope of `scope_cells` cells (never more than the scope: small scopes scan in full)."""
    base = max(math.ceil(SCAN_FRACTION * scope_cells), n)
    if rule is ScanRule.lr:
        base = max(base, min(math.ceil(LR_SCAN_FRACTION * scope_cells), LR_SCAN_CAP_CELLS))
    return min(base, scope_cells)


def _vector(v: list[float]) -> list[float]:
    if not all(math.isfinite(x) for x in v) or not any(v):
        raise ValueError("vector must be finite numbers, not all zero")
    return v


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")  # requests: a typo is an error


class _Out(BaseModel):
    model_config = ConfigDict(extra="allow")  # responses: the service may add fields (MS2 stats has more)


class Cell(_Out):
    cell_id: int
    lon: float
    lat: float
    score: float | None = None  # the query's score (search) or closeness to the outline's mean (vectors)
    vector: list[float] | None = Field(None, min_length=EMBED_DIM, max_length=EMBED_DIM)  # only if asked for


class Where(_M):
    """A scope: whole index regions, or a stored polygon mask (scope_id wins; the 60-region limit is gone with it)."""

    regions: list[str] = Field(default_factory=lambda: ["US"], min_length=1)
    scope_id: str | None = None
    layer: str | None = Field(None, pattern=LAYER_PATTERN)  # None = the service's default; v2 sends V2_LAYER


class SearchV2Request(Where):
    """POST /v1/search with the v2 fields. scan_rule None = the MS2 behaviour (scan_fraction, min_cells)."""

    vector: list[float] = Field(min_length=EMBED_DIM, max_length=EMBED_DIM)
    k_sites: int = Field(100, ge=1, le=MAX_POTENTIAL)
    scan_rule: ScanRule | None = None
    scan_fraction: float = Field(0.004, gt=0, le=1)
    min_cells: int = Field(655_360, ge=0)
    return_cells: bool = False  # each site's best <= 10 cells
    cell_vectors: bool = False  # ... with their 64 numbers
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)

    @field_validator("vector")
    @classmethod
    def _finite(cls, v: list[float]) -> list[float]:
        return _vector(v)

    @property
    def v2(self) -> bool:
        """Uses a field the MS2 service does not have (the route answers 501 until P16/P17/P21 land)."""
        return bool(self.scan_rule or self.scope_id or self.return_cells or self.cell_vectors)


class SiteV2(_Out):
    site_id: str
    lon: float
    lat: float
    similarity: float  # cosine (initial) or LR score (refine): the best cell's score
    cell_count: int
    area_m2: float
    region: str
    bbox: tuple[float, float, float, float]
    cells: list[Cell] | None = Field(None, max_length=MAX_BEST_CELLS)  # return_cells: best first


class ScanStats(_Out):
    layer: str
    mode: Literal["clusters", "exact"]
    scan_rule: ScanRule | None = None
    regions: list[str]
    scope_id: str | None = None
    cells_in_scope: int | None = None
    cells_scanned: int
    clusters_probed: int
    ms: float
    build_id: str


class SearchV2Response(_Out):
    sites: list[SiteV2] = Field(max_length=MAX_POTENTIAL)
    stats: ScanStats


class VectorsCellsRequest(_M):
    """POST /v1/vectors with return_cells: per outline its <= 20 cells closest to its own mean (LR example cells)."""

    points: list[dict[str, Any]] = Field(default_factory=list, max_length=500)  # {id, lon, lat}
    polygons: list[dict[str, Any]] = Field(default_factory=list, max_length=50)  # {id, geometry}
    max_cells_per_polygon: int = Field(25, ge=1, le=25)
    layer: str | None = Field(None, pattern=LAYER_PATTERN)
    return_cells: bool = True
    cells_per_item: int = Field(LR_EXAMPLE_CELLS, ge=1, le=LR_EXAMPLE_CELLS)
    cell_vectors: bool = False  # each returned cell with its 64 numbers (change lines are calibrated on them)


class SampleRequest(Where):
    """POST /v1/sample: random cells of a scope (LR background). Same seed + scope = the same cells."""

    n: int = Field(LR_BACKGROUND_CELLS, ge=1, le=100_000)
    seed: int = 0
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=5000)  # (lon, lat) of yes places
    exclude_m: float = Field(LR_BACKGROUND_EXCLUDE_M, ge=0)
    return_vectors: bool = False


class SampleResponse(_Out):
    cells: list[Cell]
    cells_in_scope: int
    ms: float


class ScopeCreate(_M):
    """POST /v1/scopes: store a polygon mask. The service rasterizes it to the layer's cells."""

    geometry: dict[str, Any]  # GeoJSON Polygon / MultiPolygon, WGS84
    layer: str | None = Field(None, pattern=LAYER_PATTERN)
    name: str | None = None

    @field_validator("geometry")
    @classmethod
    def _polygon(cls, g: dict[str, Any]) -> dict[str, Any]:
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError("geometry must be a GeoJSON Polygon or MultiPolygon")
        return g


class ScopeInfo(_Out):
    scope_id: str
    layer: str
    name: str | None = None
    cells: int  # cells inside the polygon that the index holds
    regions: list[str]  # index regions it touches
    area_km2: float
    coverage: float = Field(ge=0, le=1)  # share of the polygon's area the index covers
    bbox: tuple[float, float, float, float]


class LabelledPlace(_M):
    """One LR training place: its cells, class and weight. The weight is split over the cells, so one big outline
    does not outweigh ten small places. Examples: weight 1, up to 20 cells; checked results: |score|, best <= 10."""

    cell_ids: list[int] = Field(min_length=1, max_length=LR_EXAMPLE_CELLS)
    y: Literal[1, -1]
    weight: float = Field(gt=0, le=2)  # user marks may count double
    place_id: str | None = None  # echoed in diagnostics


class BackgroundSpec(_M):
    n: int = Field(LR_BACKGROUND_CELLS, ge=0, le=100_000)
    seed: int = 0  # the same set every round of a search
    exclude_m: float = Field(LR_BACKGROUND_EXCLUDE_M, ge=0)  # drop background cells this close to a yes cell
    weight_total: float | None = Field(None, gt=0)  # None = the total weight of the yes places


class Regularization(_M):
    c: float | None = Field(None, gt=0)  # inverse L2 strength on w only (gamma and b are free); None = default / CV
    cv: bool = False  # choose c by cross-validation over held-out places (>= 10 yes and 10 no)


class LrRequest(Where):
    """POST /v1/lr: fit score = w·x + gamma·(m·x) + b on the labelled cells + background, scan with it (scan rule
    `lr`), merge into places, delete the model. Returns the places and the 65-number direction."""

    anchor: list[float] = Field(min_length=EMBED_DIM, max_length=EMBED_DIM)  # m: the initial direction
    places: list[LabelledPlace] = Field(min_length=1, max_length=2 * MAX_POTENTIAL + 200)
    background: BackgroundSpec = BackgroundSpec()
    regularization: Regularization = Regularization()
    k_sites: int = Field(100, ge=1, le=MAX_POTENTIAL)
    return_cells: bool = True
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)
    scan: bool = True  # False: fit only (no sites; the direction and the fit), e.g. to refine a change query

    @field_validator("anchor")
    @classmethod
    def _finite(cls, v: list[float]) -> list[float]:
        return _vector(v)

    @model_validator(mode="after")
    def _has_yes(self) -> LrRequest:
        if not any(p.y == 1 for p in self.places):
            raise ValueError("LR needs at least one yes place")
        return self


class LrFit(_Out):
    gamma: float
    b: float
    c: float
    positives: int  # places
    negatives: int  # checked no places
    background: int  # background cells used
    cv_auc: float | None = None


class LrTimings(_Out):
    read_ms: float  # training cells read on the box
    fit_ms: float
    scan_ms: float
    total_ms: float


class LrResponse(_Out):
    sites: list[SiteV2] = Field(max_length=MAX_POTENTIAL)
    direction: list[float] = Field(min_length=LR_DIRECTION_DIM, max_length=LR_DIRECTION_DIM)  # w + gamma*m, then b
    fit: LrFit
    stats: ScanStats
    timings: LrTimings


class ChangeCondition(_M):
    """Another concept that must hold in one of the two years ("was farmland" for "farmland turned into solar"):
    its score must be >= min and/or < max in that year."""

    vector: list[float] = Field(min_length=EMBED_DIM, max_length=EMBED_DIM)
    layer: Literal["from", "to"] = "from"
    min: float | None = Field(None, ge=-1, le=1)
    max: float | None = Field(None, ge=-1, le=1)


class ChangeRequest(_M):
    """POST /v1/change: cells where q · v crosses the "is X" line between two layers of one resolution. gained: X in
    `layer_to`, not in `layer_from`; lost: the reverse. Over `regions`, or a stored polygon (`scope_id` from
    POST /v1/scopes on any layer; it wins over regions, and only the polygon's cells are read)."""

    vector: list[float] = Field(min_length=EMBED_DIM, max_length=EMBED_DIM)
    layer_from: str = Field(pattern=LAYER_PATTERN)
    layer_to: str = Field(pattern=LAYER_PATTERN)
    direction: Literal["gained", "lost"] = "gained"
    line_from: float = Field(ge=-1, le=1)
    line_to: float = Field(ge=-1, le=1)
    regions: list[str] = Field(default_factory=lambda: ["US"], min_length=1, max_length=60)
    scope_id: str | None = None
    k_sites: int = Field(100, ge=1, le=MAX_POTENTIAL)
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)
    conditions: list[ChangeCondition] = Field(default_factory=list, max_length=4)
    return_cells: bool = False  # each site's best <= MAX_BEST_CELLS cells (by change), e.g. to refine on its labels
    rank: Literal["change", "thing"] = "change"  # thing: most like X in the year it must be X, among the changed

    @field_validator("vector")
    @classmethod
    def _finite(cls, v: list[float]) -> list[float]:
        return _vector(v)


class ChangeSite(_Out):
    site_id: str
    lon: float
    lat: float
    change: float  # score_to - score_from (gained) or score_from - score_to (lost), at the best cell
    score_from: float
    score_to: float
    conditions: list[float] = Field(default_factory=list)  # each condition's score at the best cell
    cell_count: int
    area_m2: float
    region: str
    bbox: tuple[float, float, float, float]
    cells: list[Cell] | None = Field(None, max_length=MAX_BEST_CELLS)  # return_cells: best first, score = change


class ChangeStats(_Out):
    layer_from: str
    layer_to: str
    direction: Literal["gained", "lost"]
    mode: str  # store (the change store), exact or clusters
    exact: bool | None = None
    regions: list[str]
    cells_scanned: int
    ms: float
    scope_id: str | None = None
    rank: Literal["change", "thing"] = "change"


class ChangeResponse(_Out):
    sites: list[ChangeSite] = Field(max_length=MAX_POTENTIAL)
    stats: ChangeStats


class MassgisChipRequest(BaseModel):
    """POST /v1/massgis/chip: a MassGIS aerial photo from the search box NVMe (earthgrep_search.massgis)."""

    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=-74, le=-69.5)
    lat: float = Field(ge=41, le=43.1)
    year: int  # a flight year on the box (GET /v1/massgis lists them); others answer 404
    size_m: float = Field(120, ge=10, le=3000)
    px: int = Field(768, ge=64, le=2048)


class MassgisChipResponse(_Out):
    jpeg_b64: str
    year: int
    set: str  # MassGIS's set name, e.g. coq2025_jp2
    crs: str
    m_per_px: float
    native_m_per_px: float
    size_m: float
    tiles: list[str] = Field(default_factory=list)  # the MassGIS zips read


class SearchV2(Protocol):
    """What the v2 agent calls (earthgrep_agents.v2: HTTP client and FakeSearch implement it)."""

    async def search(self, req: SearchV2Request) -> SearchV2Response: ...
    async def vector_cells(self, req: VectorsCellsRequest) -> dict[str, Any]: ...  # /v1/vectors response
    async def sample(self, req: SampleRequest) -> SampleResponse: ...
    async def create_scope(self, req: ScopeCreate) -> ScopeInfo: ...
    async def get_scope(self, scope_id: str) -> ScopeInfo | None: ...
    async def lr(self, req: LrRequest) -> LrResponse: ...
    async def change(self, req: ChangeRequest) -> ChangeResponse: ...
