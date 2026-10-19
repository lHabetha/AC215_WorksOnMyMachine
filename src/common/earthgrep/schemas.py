"""Request/response models shared by api, search, index and mcp. The api's OpenAPI spec (generated from these)
is the contract of record (docs/CONTEXT.md 5.10). Draft: fields will grow, keep changes backwards compatible."""

from pydantic import BaseModel, ConfigDict, Field

BBox = tuple[float, float, float, float]  # WGS84 west, south, east, north


class LatLon(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Seed(LatLon):
    source: str = "user"  # user | osm | registry | llm


class SearchRequest(BaseModel):
    seeds: list[Seed] = Field(min_length=1)
    year: int = Field(2024, ge=2017, le=2025)
    bbox: BBox | None = None  # None = whole indexed region
    k: int = Field(30, ge=1, le=1000, description="number of objects to return")


class SearchObject(LatLon):
    score: float
    area_ha: float
    cell_ids: list[int] = []


class SearchResponse(BaseModel):
    run_id: str
    objects: list[SearchObject]
    tiers: list[int]  # levels used, coarse to fine
    seconds: float


class KnnRequest(BaseModel):
    vector: list[float] = Field(min_length=64, max_length=64)
    year: int = Field(2024, ge=2017, le=2025)
    k: int = Field(1000, ge=1, le=1_000_000)
    level_m: int | None = None  # None = the configured ANN tier
    bbox: BBox | None = None


class KnnHit(BaseModel):
    cell_id: int
    score: float


class KnnResponse(BaseModel):
    hits: list[KnnHit]
    level_m: int
    exact: bool  # True for brute force, False for ANN


class Health(BaseModel):
    status: str
    component: str
    deps: dict[str, str] = {}


class YearRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: int = Field(alias="from", ge=2017, le=2025)
    end: int = Field(alias="to", ge=2017, le=2025)


class QueryPlan(BaseModel):
    """Planner output (docs/CONTEXT.md 5.8). The agents service validates every LLM reply against this model and
    rejects anything else, so malformed or extra fields never reach search. Draft: fields may change in MS3."""

    model_config = ConfigDict(extra="forbid")
    concept_name: str = Field(min_length=1)
    osm_tags: list[str] = []
    region: str | BBox  # admin name ("Texas") or WGS84 bbox
    years: YearRange | None = None
    filters: list[str] = []
    seeds: list[Seed] = []
