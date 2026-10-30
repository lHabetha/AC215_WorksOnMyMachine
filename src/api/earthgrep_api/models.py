"""Pydantic models of the public API v1. They mirror docs/ms2/api/openapi.yaml (the contract of record); CI compares
FastAPI's generated spec with that file (scripts/check_openapi.sh). Additive changes only.

Response models allow extra fields: the backend may add fields at any time (frontend contract 4.1), and validation
must never drop what the agent put into an event."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, RootModel, WithJsonSchema

from earthgrep.agent_schemas import (
    MAX_POTENTIAL,
    CheckResultData,
    CostData,
    ExamplesData,
    FinalData,
    Label,
    Message,
    Place,
    Result,
    Round,
    RoundData,
    Scope,
    ScopeData,
    Search,
    SearchesData,
    ShowData,
    Step,
    ThinkingDelta,
    Tier,
    ToolEnd,
    ToolStart,
)


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorBody(_Open):
    code: str = Field(
        description="unauthenticated | invalid_password | not_found | validation_error | rate_limited | "
        "search_unavailable | concept_unknown | region_unknown | llm_unavailable | internal. More may be added; "
        "show unknown codes with their message."
    )
    message: str
    retry_after_s: int | None = None
    details: dict[str, Any] = {}


class ErrorResponse(_Open):
    error: ErrorBody


class Health(_Open):
    status: Literal["ok", "degraded", "down"]
    search: Literal["up", "loading", "down"]
    layer: str | None = None
    build_id: str | None = None
    version: str | None = None


Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")]
NewPassword = Annotated[str, Field(min_length=4, max_length=200)]  # no other rules: kept easy on purpose
Role = Literal["admin", "member"]


class UserInfo(_Open):
    id: str
    email: str
    name: str
    role: Role
    status: Literal["active", "disabled"]
    created_at: datetime
    last_login_at: datetime | None = None


class SessionFeatures(_Open):
    """Feature flags of this deployment (the agent worker's env, read by the API): what the app shows."""

    harness: Literal["ms2", "v2"] = "ms2"  # AGENT_HARNESS: which agent answers jobs
    show_cost: bool = True  # AGENT_SHOW_COST: cost per message in the app
    process_detail: Literal["full", "summary"] = "full"  # AGENT_PROCESS_DETAIL: full tool output one click away
    thinking_display: Literal["summarized", "omitted"] = "summarized"  # AGENT_THINKING_DISPLAY
    polygons: bool = False  # AGENT_POLYGONS: polygon scopes (set_polygon) on
    lr: bool = True  # AGENT_LR: refine rounds (LR) on


class Session(_Open):
    authenticated: bool
    expires_at: datetime | None = None
    user: UserInfo | None = None
    setup_required: bool = False  # no accounts yet: POST /session/setup makes the first admin
    features: SessionFeatures | None = None  # 1.3.1: only when authenticated


class SessionCreate(_Closed):
    email: Email | None = None  # required since accounts (optional in the schema to stay additive)
    password: str = Field(min_length=1, max_length=200)


class SetupCreate(_Closed):
    setup_password: str = Field(min_length=1, max_length=200)  # the old shared password
    email: Email
    name: str = Field(min_length=1, max_length=100)
    password: NewPassword


class SignupCreate(_Closed):
    email: Email
    password: NewPassword


class PasswordForgot(_Closed):
    email: Email


class UserList(_Open):
    users: list[UserInfo]


class UserUpdate(_Closed):
    role: Role | None = None
    status: Literal["active", "disabled"] | None = None


class InviteCreate(_Closed):
    email: Email
    role: Role = "member"


class InviteInfo(_Open):
    kind: Literal["invite", "reset"]
    email: str
    expires_at: datetime


class InviteCreated(InviteInfo):
    path: str = Field(examples=["/invite/3q2-xY..."])  # the link is the app's origin + path


class InviteAccept(_Closed):
    name: str | None = Field(None, min_length=1, max_length=100)  # required for kind invite
    password: NewPassword


class Concept(_Open):
    id: str = Field(examples=["golf_course"])
    label: str = Field(examples=["Golf course"])
    description: str | None = None
    example_prompts: list[str]


class ConceptList(_Open):
    layer: str | None = None
    concepts: list[Concept]


class BBox(RootModel[list[float]]):
    root: list[float] = Field(min_length=4, max_length=4, description="[minLon, minLat, maxLon, maxLat], WGS84")


class Region(_Open):
    id: str = Field(examples=["US-MA"])
    name: str = Field(examples=["Massachusetts"])
    country: str = Field(examples=["US"])
    bbox: BBox


class RegionList(_Open):
    regions: list[Region]


class JobOptions(_Closed):
    regions: list[str] | None = Field(None, max_length=10)
    k: int | None = Field(None, ge=1, le=MAX_POTENTIAL)
    search_id: UUID | None = None  # v2: the search (or result's search) the user clicked before typing


class JobCreate(_Closed):
    text: str = Field(min_length=1, max_length=500)
    conversation_id: UUID
    client_msg_id: UUID
    # The contract writes options inline as `type: [object, "null"]`; the model validates the same thing.
    options: Annotated[
        JobOptions | None,
        WithJsonSchema(
            {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {
                    "regions": {"type": ["array", "null"], "maxItems": 10, "items": {"type": "string"}},
                    "k": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_POTENTIAL},
                    "search_id": {"type": ["string", "null"], "format": "uuid"},
                },
            }
        ),
    ] = None


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"  # v2: POST /jobs/{id}/cancel


class JobCreated(_Open):
    job_id: str
    status: JobStatus
    conversation_id: UUID
    client_msg_id: UUID
    created_at: datetime


class StatusData(_Open):
    phase: str = Field(description="queued | parsing | searching | verifying | done | failed (more may be added)")
    detail: str | None = None


class PlanData(_Open):
    concept: str
    concept_label: str | None = None
    regions: list[str]
    k: int | None = None
    layer: str | None = None


class MessageData(_Open):
    role: Literal["agent", "system"]
    text: str
    format: Literal["plain", "markdown"] = "plain"


# The agent's own events (docs/ms2/agent-contracts.md "Events"; emitted by earthgrep_agents.harness).
class ToolData(_Open):
    """One step of the agent, as a progress line ("Found 37 golf courses in OSM")."""

    name: str
    summary: str
    ms: int | None = None


class Seed(_Open):
    id: str
    name: str | None = None
    lon: float
    lat: float
    source: str = Field(description="osm | wikidata | web | ... (more may be added)")
    kept: bool
    reason: str | None = None
    chip_id: str | None = None


class SeedsData(_Open):
    """The example places the agent picked (kept) or rejected, with why."""

    seeds: list[Seed]


class CheckData(_Open):
    """The agent's verdict on one result after looking at its aerial image."""

    site_id: str
    status: str = Field(description="confirmed | rejected | uncertain (more may be added)")
    confidence: float | None = Field(None, ge=0, le=1)
    reason: str | None = None
    chip_id: str | None = None


class PointGeometry(_Open):
    type: Literal["Point"]
    coordinates: list[float] = Field(min_length=2, max_length=2, description="[lon, lat], WGS84")


class PolygonGeometry(_Open):
    type: Literal["Polygon"]
    coordinates: list[list[Annotated[list[float], Field(min_length=2, max_length=2)]]]


class Verification(_Open):
    status: str = Field(description="unverified | confirmed | rejected | uncertain (more may be added)")
    confidence: float | None = Field(None, ge=0, le=1)
    reason: str | None = None
    tier: Tier | None = None  # v2: the check tier (unchecked when no label)
    score: float | None = Field(None, ge=-1, le=1)  # v2: the check score


class SiteProperties(_Open):
    site_id: str
    rank: int = Field(ge=1)
    similarity: float = Field(ge=-1, le=1, description="Cosine similarity to the concept vector. Not a probability.")
    region: str
    cell_count: int = Field(ge=1)
    area_m2: float
    outline: PolygonGeometry | None = None
    verification: Verification
    links: dict[str, str] = {}
    details: dict[str, Any] = {}


class Site(_Open):
    type: Literal["Feature"]
    id: str
    geometry: PointGeometry
    properties: SiteProperties


class SiteCollection(_Open):
    type: Literal["FeatureCollection"]
    features: list[Site]


class ResultStats(_Open):
    layer: str | None = None
    build_id: str | None = None
    mode: str | None = Field(None, description="exact | clusters")
    regions: list[str] = []
    cells_scanned: int | None = None
    bytes_read: int | None = None
    ms_total: int | None = None
    ms_search: int | None = None


class ResultsData(_Open):
    result_id: str
    replaces: str | None = None
    sites: SiteCollection
    bbox: BBox | None = None
    truncated: bool = False
    stats: ResultStats = ResultStats()


class Event(_Open):
    """Append-only job event. Known types: status, plan, message, results, error (plus tool, seeds, check from the
    agent contract; v2: thinking, tool_start, tool_end, searches, scope, examples, check_result, round, show, cost,
    final). Clients must ignore unknown types."""

    seq: int = Field(ge=1)
    type: str
    at: datetime
    data: (
        StatusData
        | PlanData
        | MessageData
        | ResultsData
        | ErrorBody
        | ToolData
        | SeedsData
        | CheckData
        | ThinkingDelta
        | ToolStart
        | ToolEnd
        | SearchesData
        | ScopeData
        | ExamplesData
        | CheckResultData
        | RoundData
        | ShowData
        | CostData
        | FinalData
        | dict[str, Any]
    )


class Job(_Open):
    job_id: str
    conversation_id: UUID
    client_msg_id: UUID
    text: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    last_seq: int = Field(ge=0)
    events: list[Event]
    cost_usd: float | None = None  # v2: Anthropic cost of this job so far (from the ledger)


# ---- v2 chats (docs/agent/CONTRACTS.md; records from earthgrep.agent_schemas) ---------------------------------------


class ChatSummary(_Open):
    id: UUID
    title: str
    active_search_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ChatList(_Open):
    chats: list[ChatSummary]
    next_before: datetime | None = Field(None, description="Pass as ?before= for the next (older) page")


class UsageQuery(_Open):
    query: str | None = Field(description="What was asked, one line; null once its chat is deleted")
    created_at: datetime
    cost_usd: float


class UsagePage(_Open):
    total_usd: float
    last_7_days_usd: float
    queries: list[UsageQuery] = Field(description="Newest first")
    next_before: datetime | None = Field(None, description="Pass as ?before= for the next (older) page")


class ChatRename(_Closed):
    title: str = Field(min_length=1, max_length=200)


class PlaceMarkIn(_Closed):
    mark: Literal["yes", "no", "clear"]  # yes = sure_yes (+1), no = sure_no (-1), clear = remove the user's mark


class PlaceMark(_Open):
    """One place of a search: Haiku's check, the user's mark and the tier that counts (the user's mark wins)."""

    search_id: UUID
    place_id: UUID
    mark: Literal["yes", "no"] | None = None
    haiku_tier: Tier = Field(description="unchecked when Haiku has not checked it")
    haiku_score: float | None = None
    tier: Tier
    score: float | None = None


class SearchDetail(_Open):
    """One search of a chat with its current scope, its latest round and that round's results and labels."""

    search: Search
    scope: Scope | None = None
    latest_round: Round | None = None
    results: list[Result] = Field(default_factory=list, max_length=MAX_POTENTIAL)
    places: list[Place] = Field(default_factory=list, description="Examples and the latest round's places")
    labels: list[Label] = Field(default_factory=list, description="This search's labels only")
    shown: ShowData | None = None
    marks: list[PlaceMark] = Field(default_factory=list, description="Places the user marked yes or no (1.3.2)")


class ChatDetail(_Open):
    chat: ChatSummary
    messages: list[Message]
    searches: list[SearchDetail]


class JobCancelled(_Open):
    job_id: str
    status: JobStatus  # cancelled, or the terminal status it already had


class StepDetail(_Open):
    """A process-panel item's full tool input and output."""

    step: Step
