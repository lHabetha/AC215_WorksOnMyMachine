"""Inputs and outputs of the v2 agent's tools (contract P02, docs/agent/CONTRACTS.md).

Nine Earthgrep tools: set_scope, set_polygon, find_examples, search, check, look, show, find_feedback, make_file.
Web search and web fetch are Anthropic server tools (`web_search`, `web_fetch`), used freely; they have no models
here, the Meter counts them. The JSON schema of each `*In` model is the tool's input_schema; its doc
(v2/docs/<tool>.md, DRAFT) is the description. Every output ends with `status`, `next` (one sentence computed from
the data) and `budget`.

The model refers to searches by handle (`s1`) and to places by ref: `e7` = example 7 of the search, `r2.15` = rank
15 of round 2. Code maps refs to uuids; the model never sees uuids, place names go to Haiku never.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from earthgrep.agent_schemas import (
    DEFAULT_POTENTIAL,
    EXAMPLES_PER_CALL,
    MAX_EXAMPLES_PER_CALL,
    MAX_POTENTIAL,
    MAX_SHOWN,
    Budget,
    CantAnswerReason,
    ChangeMethod,
    CheckBias,
    CheckLabel,
    Complaint,
    ConceptCard,
    Diagnosis,
    Direction,
    ExampleSource,
    FileFormat,
    Gate,
    LoopStep,
    Resolution,
    SearchType,
    ShowFilter,
    Tier,
    TimeKind,
    ToolStatus,
)

SearchHandle = str  # "s1"
HANDLE = r"^s[1-9][0-9]*$"
HANDLE_OR_NEW = r"^(new|s[1-9][0-9]*)$"
PLACE_REF = r"^(e[1-9][0-9]*|r[1-9][0-9]*\.[1-9][0-9]*)$"

SERVER_TOOLS = ("web_search", "web_fetch")  # Anthropic's; max_uses from settings
MAX_REGION_TERMS = 700  # no 60-region limit any more (01-final-proposal): the index has 581 regions


class ToolIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolOut(BaseModel):
    """What every tool result carries. A gate refusal is status=refused with `gate` set and nothing else filled."""

    model_config = ConfigDict(extra="forbid")
    status: ToolStatus
    next: str = Field(max_length=300)  # one sentence: what the data suggests doing now
    budget: Budget
    gate: Gate | None = None  # the gate that refused or warned
    warnings: list[str] = Field(default_factory=list)  # G6, thin negatives, coarse images, ...


# ---- set_scope -------------------------------------------------------------------------------------------------------


class SetScopeIn(ToolIn):
    """Opens a search (search_id="new") or changes one: where, at which resolution, which year or which change."""

    search_id: str = Field(pattern=HANDLE_OR_NEW)
    title: str = Field(min_length=1, max_length=80, description="What is searched, e.g. 'Golf courses'")
    user_words: str = Field(max_length=500, description="The user's phrase, verbatim")
    regions: list[str] = Field(
        min_length=1, max_length=MAX_REGION_TERMS,
        description="Region terms: names, ISO codes, groups ('Europe', 'US', 'everywhere'); groups expand in code",
    )  # fmt: skip
    resolution_m: Resolution
    concept_card: ConceptCard
    expected_results: int | None = Field(None, ge=0, le=MAX_POTENTIAL)
    expected_basis: str | None = Field(None, max_length=200)
    potential_results: int = Field(DEFAULT_POTENTIAL, ge=1, le=MAX_POTENTIAL, description="Only from the user's words")
    visible: bool = Field(description="Can the thing be seen in yearly 10 m embeddings at all?")
    visible_reason: str = Field(max_length=200)
    kind: TimeKind = Field(
        "newest", description="newest: 2025; older_year: one earlier year (`year`); change: what changed between "
        "`year_from` and `year` (`direction`)",
    )  # fmt: skip
    year: int | None = Field(None, description="older_year: the year; change: the later year (default 2025)")
    year_from: int | None = Field(None, description="change: the earlier year ('since 2018' = 2018)")
    direction: Direction = Field("gained", description="change: gained = became the thing; lost = stopped being it")


class Security(BaseModel):
    flags: list[str] = Field(default_factory=list)  # empty for now (private homes, military bases later)
    action: Literal["none"] = "none"


class SetScopeOut(ToolOut):
    search_id: SearchHandle
    search_possible: bool | None = None  # None while needs_polygon / unresolved / ambiguous
    reason_code: CantAnswerReason | None = None
    reason: str | None = None  # one sentence for the user
    scope_line: str | None = None  # "Massachusetts · 2025 · 40 m", "Maine · 2020 → 2025 · 40 m"
    kind: TimeKind = "newest"
    year: int | None = None  # the year searched (change: the later one)
    year_from: int | None = None  # change: the earlier year
    direction: Direction | None = None  # change
    regions: list[str] = Field(default_factory=list)  # index region ids resolved
    unresolved_terms: list[str] = Field(default_factory=list)  # need set_polygon
    candidates: list[str] = Field(default_factory=list)  # ambiguous_place: what the name could mean
    cells: int | None = None
    scan_cells: int | None = None
    coverage: float | None = None
    expected_results: int | None = None
    potential_results: int = DEFAULT_POTENTIAL
    security: Security = Security()


# ---- set_polygon -----------------------------------------------------------------------------------------------------

PolygonStrategy = Literal["admin", "theme", "wikidata", "padus", "web_list"]


class PolygonPart(ToolIn):
    strategy: PolygonStrategy
    query: str = Field(min_length=1, max_length=200, description="'Barnstable County', 'national parks', ...")
    country: str | None = Field(None, description="ISO code; required for theme recipes")
    theme: str | None = Field(None, description="national_parks | protected_areas | military | forests | ...")
    osm_relation: int | None = None
    url: str | None = Field(None, description="web_list: the page or file the list came from")
    names: list[str] = Field(default_factory=list, max_length=500, description="web_list: place names")


class SetPolygonIn(ToolIn):
    """Builds an area that is not a whole index region and makes it the search's mask."""

    search_id: str = Field(pattern=HANDLE)
    label: str = Field(min_length=1, max_length=120, description="Scope line, e.g. '63 US national parks'")
    parts: list[PolygonPart] = Field(min_length=1, max_length=20)
    combine: Literal["union", "intersect", "minus"] = "union"  # minus: first part minus the rest
    buffer_m: float | None = Field(None, gt=-50_000, le=50_000, description="Grow (or shrink) the result")


class PartFound(BaseModel):
    query: str
    found: int  # features found
    area_km2: float
    note: str | None = None  # "OSM 0 / Wikidata 15"


class SetPolygonOut(ToolOut):
    search_id: SearchHandle
    search_possible: bool | None = None
    reason_code: CantAnswerReason | None = None
    reason: str | None = None
    scope_line: str | None = None
    parts: list[PartFound] = Field(default_factory=list)
    candidates: list[str] = Field(default_factory=list)
    area_km2: float | None = None
    cells: int | None = None
    scan_cells: int | None = None
    coverage: float | None = None
    expected_results: int | None = None


# ---- find_examples ---------------------------------------------------------------------------------------------------


class WebPlace(ToolIn):
    name: str = Field(min_length=1, max_length=200)
    near: str | None = Field(None, max_length=200, description="Town / region to geocode in")
    url: str | None = None


class FindExamplesIn(ToolIn):
    """Adds example places and checks them with Haiku in the same call. Examples may lie outside the scope."""

    search_id: str = Field(pattern=HANDLE)
    source: ExampleSource
    osm_tags: list[str] = Field(default_factory=list, max_length=10, description="osm: e.g. ['leisure=golf_course']")
    wikidata_class: str | None = Field(None, pattern=r"^Q[1-9][0-9]*$")
    places: list[WebPlace] = Field(default_factory=list, max_length=MAX_EXAMPLES_PER_CALL)
    region: str | None = Field(None, description="Where to look; default the search's scope")
    from_search: str | None = Field(
        None, pattern=HANDLE, description="results: the search whose checked yes results to take; default this one"
    )
    recheck: bool = Field(False, description="results: check them again against this search's description")
    limit: int = Field(EXAMPLES_PER_CALL, ge=1, le=MAX_EXAMPLES_PER_CALL)


class ExampleBrief(BaseModel):
    ref: str  # e7
    source: ExampleSource
    name: str | None = None
    region: str | None = None
    label: CheckLabel | None = None
    accepted: bool
    reason: str | None = None


class FindExamplesOut(ToolOut):
    search_id: SearchHandle
    added: int = 0
    accepted: int = 0  # of this call
    total_accepted: int = 0  # of the search
    areas: int = 0  # distinct areas among all accepted
    exists_in_scope: int | None = None  # how many the source knows in the scope
    expected_results: int | None = None  # updated
    examples: list[ExampleBrief] = Field(default_factory=list)
    # older years: accepted examples that already stood there in that year. Change: those that were the thing in
    # the year it must be in (gained: the later year), which methods new_thing and a_then_b can use ...
    existed: int | None = None
    existed_both: int | None = None  # ... change: and those that were the thing in both years (method same_thing)


# ---- search ----------------------------------------------------------------------------------------------------------


MAX_WAS_NOT = 3  # POST /v1/change takes at most 4 conditions: `was` and 3 of these


class SearchIn(ToolIn):
    """Runs one round. initial = mean of the accepted examples; refine = anchored LR on this search's labels."""

    search_id: str = Field(pattern=HANDLE)
    type: SearchType
    was: str | None = Field(
        None, pattern=HANDLE, description="change searches only: another search of this chat whose examples the "
        "places must have been in the earlier year (a second concept, e.g. what stood there before)",
    )  # fmt: skip
    was_year: Literal["earlier", "later"] = Field(
        "earlier", description="the year the `was` concept must hold in: earlier (what stood there before) or later "
        "(what it became, for a lost change)",
    )  # fmt: skip
    was_not: list[str] = Field(
        default_factory=list, max_length=MAX_WAS_NOT, description="change searches only: other searches of this chat "
        "whose examples the places must NOT have been in the earlier year (a look-alike of the earlier thing)",
    )  # fmt: skip
    method: Literal["auto", "same_thing", "new_thing", "a_then_b"] = Field(
        "auto", description="change searches only: how code decides that a place was not the thing in the other "
        "year. same_thing: examples that were the thing in both years; new_thing: examples from the year the thing "
        "must be in, for a thing that hardly existed in the other year; a_then_b: only `was` describes the other "
        "year. auto: same_thing when enough examples stood in both years, else new_thing",
    )  # fmt: skip
    rank: Literal["auto", "change", "thing"] = Field(
        "auto", description="change searches only: the order of the places. thing: most like the thing in the year "
        "it must be there; change: the largest change of the thing's score. auto: thing for gained, change for lost",
    )  # fmt: skip


class TopResult(BaseModel):
    ref: str  # r2.1
    score: float
    region: str | None = None
    tier: Tier = Tier.unchecked  # a place this search checked before keeps its label


class SearchOut(ToolOut):
    search_id: SearchHandle
    round: int | None = None
    type: SearchType | None = None
    results: int = 0
    already_labelled: int = 0
    cells_in_scope: int | None = None
    cells_scanned: int | None = None
    seconds: float | None = None
    slow_storage_mb: float | None = None  # read from S3 for a scope outside the default area (hot/cold tiers)
    changed: str | None = None  # "Changed since round 1: LR on 100 labels"
    method: ChangeMethod | None = None  # a change round: the method that ran (SearchIn.method, `auto` resolved)
    rank: Literal["change", "thing"] | None = None  # a change round: the order of the places
    examples_used: int | None = None  # a change round: the examples the method ran on ...
    examples_both_years: int | None = None  # ... and how many accepted examples were the thing in both years
    top: list[TopResult] = Field(default_factory=list, max_length=10)


# ---- check -----------------------------------------------------------------------------------------------------------


class CheckIn(ToolIn):
    """Haiku scores places from -1 to +1. results = every potential result of the round (default: the latest)."""

    search_id: str = Field(pattern=HANDLE)
    target: Literal["examples", "results", "places"] = "results"
    round: int | None = Field(None, ge=1)
    top: int | None = Field(
        None, ge=1, le=MAX_POTENTIAL, description="target=results: check only the first `top` places of the round "
        "(a cheap look at a round, e.g. to compare two rounds before checking one in full). Default: every place",
    )  # fmt: skip
    places: list[str] = Field(default_factory=list, max_length=MAX_POTENTIAL, description="target=places: refs")
    bias: CheckBias = CheckBias.none
    exclude: list[str] = Field(default_factory=list, max_length=8, description="bias=exclude: look-alikes")
    features: list[str] | None = Field(None, max_length=6, description="Rewritten defining features")
    recheck: bool = Field(False, description="Check again places that already have a label (new bias)")


class RankBand(BaseModel):
    ranks: str  # "1-10"
    checked: int
    yes_rate: float


class Instead(BaseModel):
    what: str
    count: int


class CheckOut(ToolOut):
    search_id: SearchHandle
    round: int | None = None
    checked: int = 0
    kept_labels: int = 0  # already checked in this search
    tier_counts: dict[Tier, int] = Field(default_factory=dict)
    found: int = 0  # sure_yes + likely_yes
    expected: int | None = None
    diagnosis: Diagnosis | None = None
    bands: list[RankBand] = Field(default_factory=list)
    instead: list[Instead] = Field(default_factory=list, max_length=5)
    capped: int = 0  # labels capped by image sharpness
    thin_negatives: bool = False


# ---- look ------------------------------------------------------------------------------------------------------------

LOOK_PER_CALL = 4  # images per look call (about 1,400 tokens each at 1024 px)


class LookLabel(ToolIn):
    ref: str = Field(pattern=PLACE_REF)
    label: CheckLabel
    reason: str = Field(min_length=1, max_length=200, description="What you saw, e.g. 'rows of solar panels'")


class LookIn(ToolIn):
    """Shows you places' images (the sharpest source there is); `relabel` sets your own label on places you looked at
    in this message, over Haiku's."""

    search_id: str = Field(pattern=HANDLE)
    places: list[str] = Field(default_factory=list, max_length=LOOK_PER_CALL, description="Refs to look at: e7, r4.78")
    size_m: int | None = Field(None, ge=200, le=2000, description="Image width in metres; default: the place's size")
    year: int | None = Field(
        None, ge=2017, le=2025, description="Photos taken within a year of this year; default: the year the search "
        "looks at (a change round: a before and an after photo)",
    )  # fmt: skip
    relabel: list[LookLabel] = Field(
        default_factory=list, max_length=20, description="Your own label for places you looked at in this message"
    )


class Looked(BaseModel):
    ref: str
    image: int | None = None  # the image's number in this result (Image 1, Image 2, ...); None: no image
    lon: float
    lat: float
    source: str | None = None  # naip, an orthophoto source, esri, sentinel2
    m_per_px: float | None = None  # the smallest detail the image shows
    size_m: float | None = None
    captured: str | None = None  # "2023-06" (None: unknown, e.g. Esri)
    year: int | None = None  # the year asked for (None: the newest image)
    side: Literal["before", "after"] | None = None  # a change round's pair
    tier: Tier = Tier.unchecked  # the label that counts now
    label_by: str | None = None  # haiku | agent | user
    reason: str | None = None  # that label's reason
    error: str | None = None  # why there is no image


class Relabelled(BaseModel):
    ref: str
    was: Tier
    now: CheckLabel
    was_by: str | None = None  # whose label it overrides


class LookOut(ToolOut):
    search_id: SearchHandle
    looked: list[Looked] = Field(default_factory=list)
    relabelled: list[Relabelled] = Field(default_factory=list)
    images_left: int = 0  # look images this message may still send


# ---- show ------------------------------------------------------------------------------------------------------------


class ShowIn(ToolIn):
    search_id: str = Field(pattern=HANDLE)
    round: int | None = Field(None, ge=1, description="Default: the latest round")
    filter: ShowFilter = Field(ShowFilter.default, description="Change only when the user asked")


class ShowOut(ToolOut):
    search_id: SearchHandle
    round: int | None = None
    shown: int = Field(0, le=MAX_SHOWN)
    total: int = 0
    by_tier: dict[Tier, int] = Field(default_factory=dict)  # shown per tier
    note: str | None = None
    scope_line: str | None = None


# ---- find_feedback ---------------------------------------------------------------------------------------------------


class FeedbackDiagnosis(ToolIn):
    """The forced analysis before a follow-up may change the search."""

    wants: str = Field(min_length=1, max_length=300, description="What the user wants, one sentence")
    complaint: Complaint
    caused_by: LoopStep | None = Field(None, description="The step that caused it; None for show/question only")
    evidence: str = Field(min_length=1, max_length=600, description="From the record")
    change: str = Field(max_length=400, description="What to change; empty for question_only")
    keep: str = Field("", max_length=400)
    question: str | None = Field(None, max_length=300, description="Ask the user instead, if unclear")


class FindFeedbackIn(ToolIn):
    """Without diagnosis: returns the search's record (paged). With diagnosis: validates it and unlocks changes."""

    search_id: str = Field(pattern=HANDLE)
    page: int = Field(1, ge=1)
    diagnosis: FeedbackDiagnosis | None = None


class FindFeedbackOut(ToolOut):
    search_id: SearchHandle
    page: int = 1
    pages: int = 1
    record: str = ""  # markdown: messages, scope, rounds, labels by tier, every result in short form, what was shown
    untried: list[str] = Field(default_factory=list)  # changes not made yet
    diagnosis_accepted: bool = False
    redo_from: LoopStep | None = None


# ---- make_file -------------------------------------------------------------------------------------------------------


class MakeFileIn(ToolIn):
    """Writes files of one round's results; the app shows each as a download card under the answer."""

    search_id: str = Field(pattern=HANDLE)
    round: int | None = Field(None, ge=1, description="Default: the latest round")
    formats: list[FileFormat] = Field(
        default_factory=lambda: [FileFormat.pdf], min_length=1, max_length=3,
        description="pdf: a report (summary, counts by tier, table of places with coordinates and map links); csv and "
        "geojson: the same places as data",
    )  # fmt: skip
    filter: ShowFilter = Field(ShowFilter.default, description="Which places go in; counts by tier always cover all")
    title: str | None = Field(None, max_length=80, description="Default: the search's title")
    summary: str = Field("", max_length=2000, description="The PDF's summary in your words: plain text, no markdown")


class MadeFile(BaseModel):
    name: str  # "earthgrep-golf-courses-round-2.pdf"
    format: FileFormat
    size: int  # bytes
    places: int


class MakeFileOut(ToolOut):
    search_id: SearchHandle
    round: int | None = None
    files: list[MadeFile] = Field(default_factory=list)


# ---- Massachusetts agent (v2/agents.py): massgis_look, parcel_info ---------------------------------------------------

MASSGIS_PER_CALL = 8  # images per massgis_look call (points x years)


class MassPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=-74, le=-69.5)
    lat: float = Field(ge=41, le=43.1)
    label: str | None = Field(None, max_length=60, description="Your name for the point in captions, e.g. r2.14")


class MassgisLookIn(ToolIn):
    """Shows you MassGIS's aerial photos of points in Massachusetts for the years you pick, one image per point and
    year."""

    points: list[MassPoint] = Field(min_length=1, max_length=4)
    years: list[int] = Field(
        default_factory=lambda: [2025, 2023], min_length=1, max_length=4,
        description="Flight years: 2025, 2023, 2021, 2019, 2013 (2013/14), 2008 (2008/09), 2005, 2001, 1990 (1990s); "
        "another year gets the nearest flight",
    )  # fmt: skip
    size_m: int = Field(120, ge=20, le=1500, description="Image width in metres (120: a house lot and its neighbours)")


class MassgisImage(BaseModel):
    image: int | None = None  # Image n in this result; None: no image
    label: str
    lon: float
    lat: float
    year: int  # the flight's year (2013 = the 2013/14 flight)
    flight: str  # "2013/14", "Mar-Apr 2025"
    m_per_px: float | None = None
    size_m: float
    source: str | None = None  # "original": MassGIS's own file on the search box; "web": MassGIS's web tiles
    error: str | None = None


class MassgisLookOut(ToolOut):
    images: list[MassgisImage] = Field(default_factory=list)
    images_left: int = 0


class MassAddress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    street: str = Field(min_length=3, max_length=80, description="House number and street, e.g. 740 Main St")
    town: str = Field(min_length=2, max_length=40, description="The town or city, e.g. Harwich")
    label: str | None = Field(None, max_length=60, description="Your name for it in the answer")


class ParcelInfoIn(ToolIn):
    """The property tax parcel(s) at points or street addresses in Massachusetts and their assessor values (never
    owner names)."""

    points: list[MassPoint] = Field(default_factory=list, max_length=10)
    addresses: list[MassAddress] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _one_or_more(self) -> ParcelInfoIn:
        if not self.points and not self.addresses:
            raise ValueError("give points or addresses")
        return self


class ParcelAt(BaseModel):
    label: str
    lon: float | None = None  # an address: the parcel's centroid, once found
    lat: float | None = None
    address: str | None = None  # the address asked for, as SITE_ADDR writes it
    parcels: list[dict[str, str | int | float | None]] = Field(default_factory=list)
    error: str | None = None


class ParcelInfoOut(ToolOut):
    found: list[ParcelAt] = Field(default_factory=list)


TOOLS: dict[str, tuple[type[ToolIn], type[ToolOut]]] = {
    "set_scope": (SetScopeIn, SetScopeOut),
    "set_polygon": (SetPolygonIn, SetPolygonOut),
    "find_examples": (FindExamplesIn, FindExamplesOut),
    "search": (SearchIn, SearchOut),
    "check": (CheckIn, CheckOut),
    "look": (LookIn, LookOut),
    "show": (ShowIn, ShowOut),
    "find_feedback": (FindFeedbackIn, FindFeedbackOut),
    "make_file": (MakeFileIn, MakeFileOut),
    "massgis_look": (MassgisLookIn, MassgisLookOut),
    "parcel_info": (ParcelInfoIn, ParcelInfoOut),
}
