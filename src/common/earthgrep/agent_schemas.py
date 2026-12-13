"""Search agent v2: shared enums, constants, records and app event payloads (contract P01, CONTRACTS.md).

One module every v2 part imports: the agent (src/agents/earthgrep_agents/v2), the chat store (earthgrep.chats), the
API (chat endpoints, events) and, through docs/ms2/api/openapi.yaml, the frontend. Change it only through a
`contract:` PR. Records mirror the Postgres tables of migrations 0004-0009; events are the `data` of job events
(`{seq, type, at, data}`, earthgrep.jobs) with `type` = an EventType value.

Ids: chats, messages, searches, scopes, rounds, places, labels and steps are uuids (Postgres `uuid`). user_id and
job_id stay text (uuid4 hex), as in migrations 0001-0003. The model never sees uuids, only handles "s1", "s2".
"""

from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---- constants (02-build-plan "Choices the contracts freeze"; numbers marked E1/E2 are replaced from experiments) ----

SCHEMA_VERSION = 1  # searches.schema_version: search attributes will change over time
YEAR = 2025  # the newest year: what a search runs on unless set_scope names another (kind older_year or change)
YEARS = tuple(range(2017, YEAR + 1))  # years the search service serves (AlphaEarth annual layers 2017-2025)
TimeKind = Literal["newest", "older_year", "change"]  # one year (2025 or older) or change between two years
Direction = Literal["gained", "lost"]  # change: became X between the years, or stopped being X
SAME_THING_COS = 0.90  # an example existed in an older year when its vectors then and in 2025 agree this well
CHANGE_LINE_PERCENTILE = 10  # change: "is X in year Y" = above this percentile of the examples' cell scores in Y
# How a change round decides that a place was not the thing in the other year (SearchIn.method; `auto` picks one):
# same_thing: each year's own "is X" line, from the examples that were the thing in both years;
# new_thing: the examples only have to be the thing in the year it must be there, and that year's line is used in
#   both years (a thing that hardly existed in the other year has no examples there);
# a_then_b: no test on the thing in the other year; a second concept (`was`) says what the place was instead.
ChangeMethod = Literal["same_thing", "new_thing", "a_then_b"]
NO_LINE = 1.0  # an "is X" line no cell reaches (scores are cosines below 1): that year's test on the thing is off
CHANGE_RESOLUTIONS = (40,)  # the change store is built from the 40 m layers (docs/multiyear-change-store.md)
EMBED_DIM = 64
DEFAULT_POTENTIAL = 100  # potential results per round (= places returned and checked)
MAX_POTENTIAL = 500  # only the user's words can raise potential results, up to this
MAX_SHOWN = 250  # places shown per round, enforced in `show` and in the UI
MESSAGE_WALL_S = 1200  # G7: a message stops at 20 min ...
WRAP_UP_S = 1080  # ... and wraps up (final message) from 18 min
MESSAGE_BUDGET_USD = 2.0  # G7: ... or at $2 of Anthropic spend
MAX_REFINE_ROUNDS_PER_MESSAGE = 3
MIN_EXAMPLES = 3  # G2: accepted examples for an initial search; G3: positives for a refine round
READY_EXAMPLES = 8  # find_examples status "ready": >= 8 accepted ...
READY_AREAS = 3  # ... from >= 3 areas
THIN_NEGATIVES = 5  # refine with fewer checked negatives (score <= -0.5) leans on background cells and warns
MIN_SCOPE_CELLS = 16  # fewer cells in scope: search not possible
G6_EXAMPLE_ROUNDS = 3  # G6 (warning only): after 3 example rounds ...
G6_SECONDS = 45  # ... or 45 s before the first search
EXAMPLES_PER_CALL = 15  # find_examples candidates per call (default) ...
MAX_EXAMPLES_PER_CALL = 30  # ... and at most

# Scan rule (owned by the search service; neither the user nor the agent sets it).
SCAN_FRACTION = 0.006  # initial: max(0.6 % of the scope's cells, SCAN_N_CELLS)
SCAN_N_CELLS = 6_000_000  # n = what a 0.5 s query scans; until E1 measures it
LR_SCAN_FRACTION = 0.04  # refine: max(base, min(4 % of the scope's cells, LR_SCAN_CAP_CELLS))
LR_SCAN_CAP_CELLS = 200_000_000  # E1 on the search box: ~10 M cells/s, so 400 M (41 s) could not fit the 45 s limit
LR_DEADLINE_S = 40.0  # one POST /v1/lr on the search box, waiting for a slot included; the scan shrinks to fit
LR_CLIENT_TIMEOUT_S = 50.0  # the agent's HTTP timeout for POST /v1/lr: the server deadline plus transfer slack
LR_MAX_CONCURRENT_SCANS = 2  # LR scans at once on the search box

# LR training set (01-final-proposal "LR: the first version").
LR_EXAMPLE_CELLS = 20  # an example outline gives up to 20 of its cells closest to its own average
MAX_BEST_CELLS = 10  # a result place gives its best <= 10 cells
LR_BACKGROUND_CELLS = 20_000  # random scope cells, the same set every round, weak negatives
LR_BACKGROUND_EXCLUDE_M = 500  # background cells this close to a yes are dropped
LR_DIRECTION_DIM = EMBED_DIM + 1  # saved with a refine round: 64 effective weights (w + gamma*m), then the bias b

SEARCH_HANDLE_PREFIX = "s"  # the model sees searches as s1, s2, ...
MAX_FILE_BYTES = 5_000_000  # one file make_file writes (a 500-place PDF is ~100 kB)


def new_id() -> UUID:
    return uuid4()


def search_handle(n: int) -> str:
    """The n-th search of a chat (1-based) as the model sees it: s1, s2, ..."""
    return f"{SEARCH_HANDLE_PREFIX}{n}"


def layer_name(resolution_m: int, year: int = YEAR) -> str:
    """Search service layer of a resolution and year: l40-2025, l320-2025."""
    return f"l{int(resolution_m)}-{year}"


# ---- enums ---------------------------------------------------------------------------------------------------------


class Resolution(IntEnum):
    m40 = 40
    m320 = 320


class CheckLabel(StrEnum):
    """Haiku's (or the user's) verdict on one place. UI words live in the frontend's lib/words.ts."""

    sure_yes = "sure_yes"
    likely_yes = "likely_yes"
    unsure = "unsure"
    likely_no = "likely_no"
    sure_no = "sure_no"

    @property
    def score(self) -> float:
        return CHECK_SCORES[self]


CHECK_SCORES: dict[CheckLabel, float] = {
    CheckLabel.sure_yes: 1.0,
    CheckLabel.likely_yes: 0.5,
    CheckLabel.unsure: 0.0,
    CheckLabel.likely_no: -0.5,
    CheckLabel.sure_no: -1.0,
}


class Tier(StrEnum):
    """What the results sidebar groups by: a CheckLabel, or `unchecked` (no label: no image, refusal, Stop)."""

    sure_yes = "sure_yes"
    likely_yes = "likely_yes"
    unsure = "unsure"
    unchecked = "unchecked"
    likely_no = "likely_no"
    sure_no = "sure_no"


TIER_ORDER: tuple[Tier, ...] = tuple(Tier)  # display order, most to least sure; probably-not last before sure-no


def tier_of(label: CheckLabel | None) -> Tier:
    return Tier.unchecked if label is None else Tier(label.value)


class SearchType(StrEnum):
    """initial = mean of the accepted examples; refine = anchored LR. The direction always follows the type."""

    initial = "initial"
    refine = "refine"
    historic = "historic"  # reserved; change rounds are type initial on a change scope (Round.change says so)


class ShowFilter(StrEnum):
    default = "default"  # every tier but sure_no
    all = "all"  # every tier
    sure = "sure"  # sure_yes + likely_yes; unsure too where images are too coarse for sure (and the note says why)


SHOW_TIERS: dict[ShowFilter, frozenset[Tier]] = {
    ShowFilter.default: frozenset(Tier) - {Tier.sure_no},
    ShowFilter.all: frozenset(Tier),
    ShowFilter.sure: frozenset({Tier.sure_yes, Tier.likely_yes}),
}


class FinalKind(StrEnum):
    """How an agent turn ended (messages.kind, the `final` event)."""

    results = "results"  # a round was shown
    reply = "reply"  # a plain answer, no search changed ("What about 2019?")
    question = "question"  # asks the user (ambiguous place, which search, more detail)
    cant_answer = "cant_answer"  # with a CantAnswerReason
    error = "error"
    cancelled = "cancelled"


class CantAnswerReason(StrEnum):
    outside_coverage = "outside_coverage"  # outside our 49 countries / index regions
    too_few_cells = "too_few_cells"  # scope < MIN_SCOPE_CELLS
    not_visible = "not_visible"  # cannot be seen in yearly 10 m embeddings
    change_over_time = "change_over_time"  # no longer answered (change scopes exist); kept for old rows
    year_not_served = "year_not_served"  # a year outside YEARS, or a change between years in the wrong order
    sensitive = "sensitive"  # security slot, reserved (empty for now)
    nothing_reliable = "nothing_reliable"  # searched, every place failed the check
    budget = "budget"  # G7 stop before anything could be shown


class ToolStatus(StrEnum):
    """`status` of a tool result. Each tool doc (v2/docs/<tool>.md) lists the values it uses."""

    ok = "ok"
    refused = "refused"  # a gate (G1-G5) refused the call; `next` says what to do instead
    error = "error"  # the tool failed; the model may retry or change course
    # set_scope / set_polygon
    not_possible = "not_possible"  # search_possible = false, reason_code set: answer the user now
    needs_polygon = "needs_polygon"  # not a whole index region: call set_polygon
    unresolved = "unresolved"  # another region strategy is left; next names it
    ambiguous_place = "ambiguous_place"  # ask the user ("Georgia, the US state or the country?")
    not_supported = "not_supported"  # polygon scopes while the flag is off
    # find_examples
    ready = "ready"  # >= READY_EXAMPLES accepted from >= READY_AREAS areas
    can_search = "can_search"  # MIN_EXAMPLES..READY_EXAMPLES-1 accepted
    cannot = "cannot"  # < MIN_EXAMPLES accepted


class Diagnosis(StrEnum):
    """check's verdict on a round (found vs expected), with a suggested next step."""

    on_target = "on_target"
    ranking = "ranking"
    look_alike = "look_alike"
    wrong_examples = "wrong_examples"
    more_than_expected = "more_than_expected"
    imagery = "imagery"


class CheckBias(StrEnum):
    none = "none"
    strict = "strict"
    lenient = "lenient"
    exclude = "exclude"  # named look-alikes


class Complaint(StrEnum):
    """find_feedback's diagnosis form: what the user complains about."""

    wrong_things = "wrong_things"
    missing_things = "missing_things"
    too_few = "too_few"
    too_many = "too_many"
    wrong_area = "wrong_area"
    wrong_detail = "wrong_detail"
    show_differently = "show_differently"
    try_again = "try_again"
    new_constraint = "new_constraint"
    question_only = "question_only"
    unclear = "unclear"


class LoopStep(StrEnum):
    """A step of the one loop (find_feedback: which step caused the complaint; redo starts there)."""

    scope = "scope"
    examples = "examples"
    search = "search"
    check = "check"
    show = "show"


class ExampleSource(StrEnum):
    osm = "osm"
    wikidata = "wikidata"
    places = "places"  # named places found on the web, geocoded
    results = "results"  # checked yes results of a search in the same chat; their labels come along (migration 0010)


class LabelSource(StrEnum):
    haiku = "haiku"
    user = "user"
    agent = "agent"  # the v2 agent's own label after it looked at the place's image (tool `look`)


class PlaceOrigin(StrEnum):
    example = "example"
    result = "result"


class Seen(StrEnum):
    """How well Haiku could see the thing at this image's sharpness."""

    clear = "clear"
    limited = "limited"
    not_visible = "not_visible"


class Gate(StrEnum):
    """Hard rules in code (03-long-version "Six hard gates and one warning"). G6 only warns."""

    G1 = "G1"  # nothing but set_scope before a scope exists; nothing after search_possible = false
    G2 = "G2"  # initial search needs >= MIN_EXAMPLES accepted examples
    G3 = "G3"  # refine needs >= MIN_EXAMPLES positives (thin negatives: runs on background, warns)
    G4 = "G4"  # a round identical to an earlier one (same fingerprint) is refused
    G5 = "G5"  # a follow-up on an earlier search runs find_feedback (record, then diagnosis) first
    G6 = "G6"  # warning: many example rounds / long time before the first search
    G7 = "G7"  # per message: wrap up at WRAP_UP_S, stop at MESSAGE_WALL_S or MESSAGE_BUDGET_USD


class StepKind(StrEnum):
    model_call = "model_call"
    tool_call = "tool_call"
    server_tool = "server_tool"  # Anthropic web_search / web_fetch
    gate = "gate"  # a refusal or warning


class LlmPurpose(StrEnum):
    agent = "agent"
    check = "check"
    find_feedback = "find_feedback"
    title = "title"
    other = "other"


class MessageStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


class FileFormat(StrEnum):
    """What make_file writes: a PDF report, or every result as CSV or GeoJSON."""

    pdf = "pdf"
    csv = "csv"
    geojson = "geojson"


FILE_MEDIA_TYPES: dict[FileFormat, str] = {
    FileFormat.pdf: "application/pdf",
    FileFormat.csv: "text/csv; charset=utf-8",
    FileFormat.geojson: "application/geo+json",
}


# ---- records (rows of migrations 0004-0009) --------------------------------------------------------------------------


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Budget(Record):
    """What is left of the current message's budget; ends every tool result."""

    usd_left: float
    s_left: float
    refine_rounds_left: int = Field(ge=0, le=MAX_REFINE_ROUNDS_PER_MESSAGE)


class ConceptCard(Record):
    """What Haiku judges against; fixed across a search's rounds."""

    label: str = Field(min_length=1, max_length=120)
    features: list[str] = Field(min_length=1, max_length=6)  # 2-4 defining features
    look_alikes: list[str] = Field(default_factory=list, max_length=8)
    typical_size_m: float | None = Field(None, ge=0)  # ge, not gt: the API contract tool reads OAS 3.0 bounds
    min_feature_m: float | None = Field(None, ge=0)
    volatile: bool = False  # changes fast (solar farms, construction): old images cannot give sure_no


class AgentName(StrEnum):
    """Which agent a chat talks to (fixed per chat; the first message sets it). `default`: Earthgrep over the whole
    index. Chats stored with an agent that no longer exists (the removed `massachusetts`) read as `default`."""

    default = "default"


class Chat(Record):
    id: UUID
    user_id: str
    title: str = ""
    agent: AgentName = AgentName.default
    active_search_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None  # soft delete; content purged after 30 days, ledger rows stay

    @field_validator("agent", mode="before")
    @classmethod
    def _known_agent(cls, v: object) -> object:
        """A stored agent that no longer exists (the removed `massachusetts`) reads as the default agent."""
        try:
            return AgentName(v)
        except ValueError:
            return AgentName.default


class Message(Record):
    id: UUID
    chat_id: UUID
    role: Literal["user", "agent"]
    text: str = ""
    job_id: str | None = None  # the agent turn's job (agent messages; the user message names it too)
    search_id: UUID | None = None  # the search this turn worked on
    status: MessageStatus = MessageStatus.done
    kind: FinalKind | None = None  # agent messages, once finished
    reason_code: CantAnswerReason | None = None
    cost_usd: float | None = None  # from the ledger
    created_at: datetime
    finished_at: datetime | None = None


class Search(Record):
    id: UUID
    chat_id: UUID
    handle: str = Field(pattern=r"^s[1-9][0-9]*$")  # s1, s2, ... unique per chat
    title: str
    concept_card: ConceptCard | None = None
    scope_id: UUID | None = None  # the current scope
    resolution_m: Resolution | None = None
    year: int = YEAR  # the year searched; for a change the later year
    time_kind: TimeKind = "newest"
    year_from: int | None = None  # change: the earlier year
    direction: Direction | None = None  # change: gained or lost
    potential_results: int = Field(DEFAULT_POTENTIAL, ge=1, le=MAX_POTENTIAL)
    expected_results: int | None = Field(None, ge=0)
    search_possible: bool | None = None  # None until set_scope ran
    reason_code: CantAnswerReason | None = None
    rounds: int = 0  # rounds run so far
    shown: int = 0  # places shown of the latest shown round
    schema_version: int = SCHEMA_VERSION
    created_at: datetime
    updated_at: datetime


def search_line(s: Search, scope_label: str | None = None) -> str:
    """The one line per search the model sees: "s1 Golf courses in MA · round 2 · 94 shown · 40 m · 2025"."""
    parts = [f"{s.handle} {s.title}" + (f" in {scope_label}" if scope_label else "")]
    parts += [f"round {s.rounds}", f"{s.shown} shown"]
    if s.resolution_m:
        parts.append(f"{int(s.resolution_m)} m")
    parts.append(years_text(s.year, s.year_from, s.direction))
    return " · ".join(parts)


def years_text(year: int, year_from: int | None = None, direction: str | None = None) -> str:
    """'2025', '2019', or for a change '2018 → 2025' ('2018 → 2025, lost' when it stopped being the thing)."""
    if year_from is None:
        return str(year)
    return f"{year_from} → {year}" + (", lost" if direction == "lost" else "")


class Scope(Record):
    """Where a search looks. kind=regions: whole index regions (no polygon). kind=polygon: a GeoJSON (Multi)Polygon
    stored as a mask in the search service (`search_scope_id`)."""

    id: UUID
    search_id: UUID
    kind: Literal["regions", "polygon"]
    label: str  # the scope line the final message repeats: "63 US national parks"
    regions: list[str] = Field(default_factory=list)  # index region ids (US-MA, US, ...); for polygons: those touched
    polygon: dict[str, Any] | None = (
        None  # GeoJSON (Multi)Polygon, WGS84; kind=regions: a display outline, never a mask
    )
    recipe: dict[str, Any] = Field(default_factory=dict)  # how set_polygon built it (strategy, sources, ops)
    search_scope_id: str | None = None  # POST /v1/scopes id on the search service
    resolution_m: Resolution
    year: int = YEAR  # the year searched; for a change the later year
    time_kind: TimeKind = "newest"
    year_from: int | None = None  # change: the earlier year
    direction: Direction | None = None  # change: gained or lost
    cells: int = Field(ge=0)  # cells in scope at this resolution
    scan_cells: int | None = Field(None, ge=0)  # cells the first search will scan (scan rule)
    coverage: float = Field(ge=0, le=1)  # share of the scope our index covers
    area_km2: float | None = Field(None, ge=0)
    expected_results: int | None = Field(None, ge=0)
    potential_results: int = Field(DEFAULT_POTENTIAL, ge=1, le=MAX_POTENTIAL)
    search_possible: bool
    reason_code: CantAnswerReason | None = None
    reason: str | None = None  # one sentence for the user when not possible
    created_at: datetime


class BestCell(Record):
    cell_id: int  # earthgrep.grid id (fits int64)
    score: float
    lon: float
    lat: float


class Place(Record):
    """A place of a search: an example (from OSM / Wikidata / the web) or a search result. Results of later rounds that
    are the same place (overlapping cells) reuse its id, so a place checked once keeps its label."""

    id: UUID
    search_id: UUID
    origin: PlaceOrigin
    source: ExampleSource | Literal["search"]
    name: str | None = None  # never shown to Haiku
    ref: str | None = None  # osm "way/123", wikidata "Q42", or a web URL
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    geometry: dict[str, Any] | None = None  # GeoJSON outline, if any
    area_m2: float | None = None
    region: str | None = None
    best_cells: list[BestCell] = Field(default_factory=list, max_length=LR_EXAMPLE_CELLS)
    accepted: bool | None = None  # examples: kept for the direction / LR
    created_at: datetime


class LrInfo(Record):
    """What is kept of a refine round's model after it is deleted (so find_feedback can explain and repeat it)."""

    gamma: float
    c: float  # regularization strength on w (1 / lambda)
    positives: int
    negatives: int
    background: int
    thin_negatives: bool
    forced: bool = False  # the user asked for LR before any check
    cv_auc: float | None = None
    ms_fit: float | None = None
    ms_scan: float | None = None


class ChangeInfo(Record):
    """What a change round ran with (Round.change): POST /v1/change between year_from and the round's year."""

    direction: Direction
    method: ChangeMethod | None = None  # how the other year was tested; None = a round from before methods (same_thing)
    rank: Literal["change", "thing"] | None = None  # the order of the places (POST /v1/change rank)
    # what the call asked for ("auto" or a name), so that a refine round can keep the way of the round it refines
    method_asked: str | None = None
    rank_asked: str | None = None
    line_from: float  # "is X" in year_from: CHANGE_LINE_PERCENTILE of the examples' cell scores then
    line_to: float  # ... and in the later year (new_thing: one year's line in both; a_then_b: NO_LINE in the other)
    examples_both: int | None = None  # accepted examples that were the thing in both years (same_thing uses these)
    exact: bool | None = None  # the change store read every cluster that could beat the k-th best cell
    mode: str | None = None  # store | exact | clusters (the service's stats.mode)
    examples_dropped: int = 0  # examples left out: not the thing in the years the method needs (SAME_THING_COS)
    was: str | None = None  # the handle of the search whose examples the earlier year had to be ("was farmland")
    was_min: float | None = None  # ... its line in the earlier year
    was_year: Literal["earlier", "later"] | None = None  # ... or the later year (SearchIn.was_year)
    was_not: list[str] = Field(default_factory=list)  # searches the earlier year must NOT have been (SearchIn.was_not)
    was_not_max: list[float] = Field(default_factory=list)  # ... their lines (a place stays below each)
    was_not_dropped: bool = False  # the was_not conditions left too few places, so the round ran without them


class Round(Record):
    id: UUID
    search_id: UUID
    n: int = Field(ge=1)  # 1, 2, ... per search
    type: SearchType
    message_id: UUID | None = None
    scope_id: UUID
    resolution_m: Resolution
    year: int = YEAR  # the year searched; for a change the later year
    year_from: int | None = None  # change: the earlier year
    change: ChangeInfo | None = None  # a change round (score = the change of the thing's score between the years)
    potential_results: int = Field(ge=1, le=MAX_POTENTIAL)
    direction: list[float] = Field(min_length=EMBED_DIM, max_length=LR_DIRECTION_DIM)  # 64 initial, 65 refine
    fingerprint: str  # hash of examples, labels, check bias, scope, resolution, type (G4)
    example_ids: list[UUID] = Field(default_factory=list)
    label_count: int = 0  # labels the fit saw (refine)
    check_bias: CheckBias = CheckBias.none
    lr: LrInfo | None = None
    cells_in_scope: int | None = None
    cells_scanned: int | None = None
    ms_search: float | None = None
    diagnosis: Diagnosis | None = None  # set by check
    created_at: datetime


class Result(Record):
    """One place in one round (rank 1 = best)."""

    round_id: UUID
    place_id: UUID
    rank: int = Field(ge=1, le=MAX_POTENTIAL)
    score: float  # search score (cosine for initial, LR score for refine); not a probability


class Label(Record):
    """A check verdict. Belongs to exactly one search (no label crosses searches). The latest label of a place wins;
    a user's mark beats the agent's own look, which beats Haiku's."""

    id: UUID
    search_id: UUID
    place_id: UUID
    label: CheckLabel
    score: float  # CHECK_SCORES[label]
    raw_label: CheckLabel | None = None  # before the sureness cap
    cap_reason: str | None = None
    source: LabelSource
    reason: str | None = Field(None, max_length=300)
    instead: str | None = None  # for a no: what it is instead
    seen: Seen | None = None
    bias: CheckBias = CheckBias.none
    prompt_version: str | None = None
    chip_id: str | None = None
    round_id: UUID | None = None
    message_id: UUID | None = None
    lon: float
    lat: float
    year: int = YEAR  # the time checked: year (a change pair: the after year), year_from and direction
    year_from: int | None = None
    direction: Direction | None = None
    before_chip_id: str | None = None  # a change pair: the before image (chip_id is the after image)
    created_at: datetime


class Step(Record):
    """One model call or tool call of an agent turn (agent_steps). What find_feedback reads."""

    id: UUID
    job_id: str
    user_id: str
    chat_id: UUID | None = None
    message_id: UUID | None = None
    search_id: UUID | None = None
    seq: int = Field(ge=1)
    kind: StepKind
    name: str  # tool name, model name or gate
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] | None = None  # the full output ("full process detail")
    summary: str = ""  # one line
    status: ToolStatus | None = None
    started_at: datetime
    ms: int | None = None


class ChatFile(Record):
    """A file make_file wrote for a chat (chat_files, 0009): its metadata; the bytes stay in the store."""

    id: UUID
    chat_id: UUID
    message_id: UUID
    search_id: UUID | None = None
    job_id: str
    user_id: str
    format: FileFormat
    name: str  # "golf-courses-in-massachusetts-round-2.pdf"
    media_type: str
    size: int = Field(ge=0, le=MAX_FILE_BYTES)
    round: int | None = None  # the round it reports
    places: int = 0  # result rows in it
    created_at: datetime


def file_url(f: ChatFile) -> str:
    return f"/api/v1/chats/{f.chat_id}/files/{f.id}"


class LlmCall(Record):
    """One Anthropic API response (llm_calls ledger; never deleted; no foreign keys). Written by the Meter only."""

    anthropic_id: str  # the response's message id: a retry never books twice
    job_id: str | None = None
    user_id: str
    chat_id: UUID | None = None
    message_id: UUID | None = None
    search_id: UUID | None = None
    step_id: UUID | None = None
    purpose: LlmPurpose
    model: str
    input_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    web_search_requests: int = 0
    web_fetch_requests: int = 0
    price_version: str
    usd: float
    ms: int | None = None
    fallback: bool = False  # answered by a fallback model / key
    created_at: datetime


# ---- app events (job events with these `type`s; mirrored in openapi.yaml 1.3.0) -------------------------------------


class EventType(StrEnum):
    status = "status"  # existing StatusData {phase, detail}
    error = "error"  # existing ErrorBody
    thinking = "thinking"
    tool_start = "tool_start"
    tool_end = "tool_end"
    searches = "searches"
    scope = "scope"
    examples = "examples"
    check_result = "check_result"
    round = "round"
    show = "show"
    cost = "cost"
    file = "file"
    final = "final"


class EventData(BaseModel):
    model_config = ConfigDict(extra="allow")  # clients ignore unknown fields; the backend may add some


class ThinkingDelta(EventData):
    """A piece of the model's summarized thinking, streamed word by word. `block` numbers the thinking blocks."""

    block: int = Field(ge=0)
    delta: str


class ToolStart(EventData):
    call_id: str  # the model's tool_use id
    step_id: UUID
    tool: str
    input: dict[str, Any] = Field(default_factory=dict)
    search_id: UUID | None = None


class ToolEnd(EventData):
    call_id: str
    step_id: UUID  # the full output: GET /api/v1/steps/{step_id}
    tool: str
    status: ToolStatus
    summary: str  # one line
    next: str | None = None
    ms: int | None = None


class SearchSummary(EventData):
    id: UUID
    handle: str
    title: str
    line: str  # search_line(): what the model sees


class SearchesData(EventData):
    active_search_id: UUID | None
    searches: list[SearchSummary]
    opened: UUID | None = None  # this turn opened a new search


class ScopeData(EventData):
    search_id: UUID
    scope: Scope


class ExamplesData(EventData):
    search_id: UUID
    examples: list[Place]
    accepted: int
    areas: int


class CheckResultData(EventData):
    """One checked place, streamed as Haiku answers."""

    search_id: UUID
    place_id: UUID
    round_id: UUID | None = None  # None for examples
    label: CheckLabel
    score: float
    reason: str | None = None
    chip_id: str | None = None
    chip_url: str | None = None  # /api/v1/chips/{chip_id}
    seen: Seen | None = None
    capped: bool = False
    # Older years and change: when the photo was taken ("2019-04"), and for a change pair the before photo too
    # (chip_id / chip_url are then the after photo).
    captured: str | None = None
    before_chip_id: str | None = None
    before_chip_url: str | None = None
    before_captured: str | None = None


class EnergyCategory(StrEnum):
    """Energy asset categories of the US energy tables (infra/aws/osm/energy.sql, docs/ms5/energy-capacity.md)."""

    solar_pv = "solar_pv"
    solar_thermal = "solar_thermal"
    wind_onshore = "wind_onshore"
    wind_offshore = "wind_offshore"
    battery = "battery"
    storage_other = "storage_other"
    pumped_storage = "pumped_storage"
    hydro = "hydro"
    nuclear = "nuclear"
    coal = "coal"
    gas_combined_cycle = "gas_combined_cycle"
    gas_turbine = "gas_turbine"
    gas_engine = "gas_engine"
    gas_steam = "gas_steam"
    gas_other = "gas_other"
    petroleum = "petroleum"
    geothermal = "geothermal"
    biomass = "biomass"
    waste_to_energy = "waste_to_energy"
    landfill_gas = "landfill_gas"
    other = "other"


class EnergyFacts(EventData):
    """Capacity and build year of the energy asset a result shows (show with an energy filter, US only).

    From the registry (EIA-860M, matched by footprint or within 1 km), from OSM, or estimated from the result's own
    footprint (solar only; `estimate` true, 80 % range in low/high). Shown in the app and the export."""

    category: EnergyCategory
    capacity_mw: float | None = None  # MW AC nameplate (estimate: central value)
    capacity_low_mw: float | None = None  # estimate: 80 % range
    capacity_high_mw: float | None = None
    storage_mwh: float | None = None  # batteries
    first_year: int | None = None  # year the first generator of this category came online
    built_from: int | None = None  # no registry year, change round: built between these years
    built_to: int | None = None
    estimate: bool = False
    source: str  # "EIA-860M Oct 2026", "OSM plant:output:electricity", "estimate from the footprint"
    name: str | None = None  # plant name (registry / OSM); never sent to Haiku
    asset_id: str | None = None  # "eia:63352:solar_pv", "osm:W123"


class ResultItem(EventData):
    """A round's result as the app lists it."""

    place_id: UUID
    rank: int = Field(ge=1, le=MAX_POTENTIAL)
    score: float
    tier: Tier
    check_score: float | None = None
    reason: str | None = None
    lon: float
    lat: float
    geometry: dict[str, Any] | None = None
    area_m2: float | None = None
    region: str | None = None
    chip_id: str | None = None
    energy: EnergyFacts | None = None  # only when `show` ran with an energy filter (US power plants)


class RoundData(EventData):
    """A round's results (up to MAX_POTENTIAL), sent after the search and again with tiers after the check."""

    search_id: UUID
    round_id: UUID
    n: int
    type: SearchType
    resolution_m: Resolution
    year: int = YEAR
    year_from: int | None = None  # change round: the earlier year
    direction: Direction | None = None  # change round: gained or lost
    results: list[ResultItem] = Field(max_length=MAX_POTENTIAL)
    tier_counts: dict[Tier, int] = Field(default_factory=dict)
    changed: str | None = None  # "Changed since round 1: examples from Wikidata"


class ShowData(EventData):
    search_id: UUID
    round_id: UUID
    filter: ShowFilter
    place_ids: list[UUID] = Field(max_length=MAX_SHOWN)  # in display order
    total: int  # results in the round
    note: str | None = None  # "250 of 412 shown; the export has all"
    scope_line: str  # "63 US national parks · 2025 · 40 m"


class CostData(EventData):
    message_usd: float
    budget_usd: float = MESSAGE_BUDGET_USD
    search_usd: float | None = None


class FileData(EventData):
    """A file make_file wrote: the app shows a download card under the answer."""

    file_id: UUID
    search_id: UUID | None = None
    round: int | None = None
    format: FileFormat
    name: str
    media_type: str
    size: int
    places: int
    url: str  # /api/v1/chats/{chat_id}/files/{file_id}, the signed-in user's chats only

    @classmethod
    def of(cls, f: ChatFile) -> FileData:
        return cls(
            file_id=f.id, search_id=f.search_id, round=f.round, format=f.format, name=f.name, media_type=f.media_type,
            size=f.size, places=f.places, url=file_url(f),
        )  # fmt: skip


class FinalData(EventData):
    kind: FinalKind
    text: str  # markdown
    search_id: UUID | None = None
    reason_code: CantAnswerReason | None = None
    scope_line: str | None = None
    changed: str | None = None
    new_search: bool = False
    cost_usd: float | None = None
    elapsed_s: float | None = None
    easter_egg: str | None = None  # "waldo": the frontend plays that egg (agents v2/easter_eggs.py); else None


EVENT_DATA: dict[EventType, type[EventData]] = {
    EventType.thinking: ThinkingDelta,
    EventType.tool_start: ToolStart,
    EventType.tool_end: ToolEnd,
    EventType.searches: SearchesData,
    EventType.scope: ScopeData,
    EventType.examples: ExamplesData,
    EventType.check_result: CheckResultData,
    EventType.round: RoundData,
    EventType.show: ShowData,
    EventType.cost: CostData,
    EventType.file: FileData,
    EventType.final: FinalData,
}
