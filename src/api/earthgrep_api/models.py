"""Pydantic models of the public API v1. They mirror docs/ms2/api/openapi.yaml (the contract of record); CI compares
FastAPI's generated spec with that file (scripts/check_openapi.sh). Additive changes only.

Response models allow extra fields: the backend may add fields at any time (frontend contract 4.1), and validation
must never drop what the agent put into an event."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, RootModel, WithJsonSchema

from earthgrep.agent_schemas import (
    MAX_POTENTIAL,
    CheckResultData,
    CostData,
    ExamplesData,
    FileData,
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


class ApiAgent(StrEnum):
    """Which agent answers: `default` is the only one the API accepts."""

    default = "default"


def _known_agent(v: Any) -> Any:
    """Old chats may still name a removed agent (e.g. "massachusetts" in the DB): they read as `default`."""
    return v if v in (None, *ApiAgent) else ApiAgent.default


ReadAgent = Annotated[ApiAgent, BeforeValidator(_known_agent)]  # for responses: never fails on an old row


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorBody(_Open):
    code: str = Field(
        description="unauthenticated | invalid_password | email_unverified | not_found | validation_error | "
        "rate_limited | "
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
    email_verified: bool = True  # 1.3.11: false = signed up, verify link not opened yet (the app is locked)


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


class EmailVerify(_Closed):
    token: str = Field(min_length=1, max_length=500)  # from the mailed link /verify/{token}


class UserList(_Open):
    users: list[UserInfo]


class UserUpdate(_Closed):
    role: Role | None = None
    status: Literal["active", "disabled"] | None = None
    email_verified: bool | None = None  # 1.3.11: an admin marks an email verified (or not) by hand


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
    # Which agent: fixed per chat, set by its first message (default when left out). Only `default` is accepted.
    agent: ApiAgent | None = None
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
    file, final). Clients must ignore unknown types."""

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
        | FileData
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
    agent: ReadAgent = ApiAgent.default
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


class SearchDetail(_Open):
    """One search of a chat with its current scope, its latest round and that round's results and labels."""

    search: Search
    scope: Scope | None = None
    latest_round: Round | None = None
    results: list[Result] = Field(default_factory=list, max_length=MAX_POTENTIAL)
    places: list[Place] = Field(default_factory=list, description="Examples and the latest round's places")
    labels: list[Label] = Field(default_factory=list, description="This search's labels only")
    shown: ShowData | None = None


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


# ---- API keys and the agent API (1.3.12, earthgrep_api.apikeys, docs/api-keys.md) ---------------------------------


class ApiKeyInfo(_Open):
    """The account's API key, without the key itself (only its first characters)."""

    exists: bool = Field(description="False before the first key and after a delete")
    prefix: str | None = Field(None, examples=["eg_3q2xY7a"], description="The key's first characters")
    created_at: datetime | None = None
    last_used_at: datetime | None = None
    limit_usd: float = Field(description="Hard cap on what all API messages of the account cost together")
    spent_usd: float = Field(description="What the account's API messages cost so far (all its keys)")
    left_usd: float


class ApiKeyCreated(ApiKeyInfo):
    key: str = Field(description="The full key. Shown once: only its hash is stored.")


class AgentMessageCreate(_Closed):
    agent: ApiAgent = Field(
        description=(
            "Which agent answers. Required; `default` (the search agent) is the only one. A follow-up (chat_id) must"
            " name the chat's agent (409 agent_mismatch)."
        )
    )
    text: str = Field(min_length=1, max_length=500, examples=["solar farms in Arizona"])
    chat_id: UUID | None = Field(None, description="Continue this chat (a follow-up). Omitted: a new chat.")
    wait_s: int = Field(
        30, ge=0, le=60, description="Wait up to this long for the answer; 202 with status running if it takes longer"
    )
    results: Literal["shown", "all"] = Field(
        "shown",
        description="shown: the places the agent showed (as on the map), yes first; all: every result in rank order",
    )


class AgentResultRow(_Open):
    """One result of the shown round, as in the JSON export (earthgrep.results_export)."""

    search: str = Field(examples=["s1"])
    round: int
    type: str
    rank: int
    ref: str = Field(examples=["r1.1"])
    tier: str = Field(
        description="sure_yes | likely_yes | unsure | unchecked | likely_no | sure_no (more may be added)"
    )
    check_score: float | None = None
    search_score: float
    reason: str | None = None
    instead: str | None = None
    lon: float
    lat: float
    region: str | None = None
    area_m2: float | None = None
    resolution_m: int
    year: int | None = None
    scope: str | None = None
    example: bool = Field(
        False,
        description="An example place (ref e1, e2, ...) that the map shows with the round: its check was unsure",
    )
    # Only when the round's last show had an energy filter (US power plants, docs/ms5/energy-capacity.md).
    capacity_mw: float | None = Field(None, description="MW AC of the plant the place shows (estimate: central value)")
    capacity_low_mw: float | None = Field(None, description="Estimate only: 80 % range, low")
    capacity_high_mw: float | None = Field(None, description="Estimate only: 80 % range, high")
    storage_mwh: float | None = None
    first_year: int | None = Field(None, description="Year the plant's first generator came online (registry)")
    built_from: int | None = Field(None, description="No registry year, change search: built between these years")
    built_to: int | None = None
    capacity_estimate: bool | None = Field(None, description="True: estimated from the place's footprint")
    capacity_source: str | None = Field(None, examples=["EIA-860M Oct 2026"])
    plant_name: str | None = None
    energy_shown: bool | None = Field(None, description="The place passed the show's energy filter")


class AgentResults(_Open):
    attribution: str
    selection: Literal["shown", "all"] = Field(
        "all", description="shown: the places the agent showed, sure_yes first; all: every result in rank order"
    )
    count: int = Field(description="Rows in `results`")
    total: int | None = Field(None, description="All results of the round (the `all` view has this many)")
    results: list[AgentResultRow]


class AgentKeySpend(_Open):
    spent_usd: float
    limit_usd: float
    left_usd: float


class AgentReply(_Open):
    message_id: str = Field(description="Poll GET /agent/messages/{message_id} while status is queued or running")
    chat_id: UUID
    agent: ReadAgent
    status: JobStatus
    text: str | None = Field(None, description="The agent's final answer, once done")
    kind: str | None = Field(None, description="results | reply | question | cant_answer | error | cancelled")
    reason_code: str | None = None
    cost_usd: float | None = Field(None, description="What this message cost, once done")
    search_id: UUID | None = None
    results: AgentResults | None = Field(None, description="The results of the search the answer is about")
    app_url: str = Field(description="The chat in the Earthgrep app (map, images, follow-ups)")
    created_at: datetime
    key: AgentKeySpend
