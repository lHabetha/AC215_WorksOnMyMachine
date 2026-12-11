"""Interfaces of the v2 agent (contract P08, docs/agent/CONTRACTS.md): what a tool gets (ToolContext), what it
returns (ToolResult), and the parts it talks to: Gate, Checker (Haiku), Meter (the only Anthropic client), EventSink,
the search service (earthgrep.search_v2.SearchV2), the chat store (earthgrep.chats.ChatStore) and PlaceImages (what
the tool `look` shows the agent).
Fakes for each: earthgrep_agents.v2.fakes.

Owners: the loop, gates, meter, step recorder (agent 2); checker (agent 6); tools (agents 5, 6, 7).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from earthgrep.agent_schemas import (
    MAX_REFINE_ROUNDS_PER_MESSAGE,
    AgentName,
    Budget,
    CheckBias,
    CheckLabel,
    ConceptCard,
    Direction,
    EventData,
    EventType,
    Gate,
    LlmCall,
    LlmPurpose,
    Seen,
)
from earthgrep.chats import ChatStore
from earthgrep.search_v2 import SearchV2
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.schemas import ToolIn, ToolOut

# ---- events --------------------------------------------------------------------------------------------------------


class EventSink(Protocol):
    """Appends one job event ({seq, type, at, data}); returns its seq. Production: earthgrep.jobs.append_event."""

    async def emit(self, type: EventType, data: EventData) -> int: ...


# ---- metering (the only Anthropic client) --------------------------------------------------------------------------


@dataclass(frozen=True)
class CallContext:
    """Who an Anthropic call is booked to: every ledger row carries these (no call is booked to the wrong user)."""

    user_id: str
    purpose: LlmPurpose
    job_id: str | None = None
    chat_id: UUID | None = None
    message_id: UUID | None = None
    search_id: UUID | None = None
    step_id: UUID | None = None


class Reservation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    usd: float  # the estimate held on the shared counter until settle()


class BudgetExceeded(Exception):
    """reserve() would take the message past its $ budget (G7). The loop wraps up instead."""


class Meter(Protocol):
    """Wraps the Anthropic client. Every call: reserve an estimate (Redis, atomic), call, settle the real cost and
    write one llm_calls row keyed on the response id (spooled if Postgres is down). Nothing else calls Anthropic."""

    async def reserve(self, call: CallContext, estimate_usd: float) -> Reservation: ...
    async def settle(self, res: Reservation, call: CallContext, response: Any, ms: int) -> LlmCall: ...
    async def create(self, call: CallContext, **params: Any) -> Any: ...  # reserve + messages.create + settle
    def stream(self, call: CallContext, **params: Any) -> AbstractAsyncContextManager[Any]: ...  # SDK stream; settles
    async def message_usd(self, message_id: UUID) -> float: ...  # spent so far by one agent message


# ---- checker (Haiku) -----------------------------------------------------------------------------------------------


class CheckItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place_id: UUID
    lon: float
    lat: float
    geometry: dict[str, Any] | None = None  # outlined in yellow on the chip
    size_m: float | None = None
    result: bool = False  # the geometry is a search result's box (a patch of the thing), not the thing's outline


class CheckVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    place_id: UUID
    label: CheckLabel | None  # None: no image, refusal or error (shown as unchecked)
    raw_label: CheckLabel | None = None  # before the sureness cap
    cap_reason: str | None = None
    reason: str | None = Field(None, max_length=300)
    instead: str | None = None
    seen: Seen | None = None
    chip_id: str | None = None  # a change check: the after image (or the one image that came)
    before_chip_id: str | None = None  # a change check: the before image
    captured: str | None = None  # "2023-07": when chip_id's photo was taken (None: unknown)
    before_captured: str | None = None  # the same for the before image
    image_source: str | None = None  # the imagery the check saw: naip, sentinel2, an orthophoto source, ...
    image_gsd_m: float | None = None  # its effective sharpness (metres per pixel the image really shows)
    error: str | None = None
    ms: int | None = None


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card: ConceptCard  # Haiku sees the card and the image only: no name, coordinates, tags or expected count
    items: list[CheckItem]
    bias: CheckBias = CheckBias.none
    exclude: list[str] = Field(default_factory=list)
    prompt_version: str | None = None
    # The time checked. year: an image taken within a year of it (None: the newest image, today's behaviour). With
    # year_from and direction it is a change check: a before (year_from) and an after (year) image, and the question
    # is whether the place became the thing (gained) or stopped being it (lost) between them.
    year: int | None = None
    year_from: int | None = None
    direction: Direction | None = None

    @property
    def change(self) -> bool:
        return self.year is not None and self.year_from is not None and self.direction is not None


OnVerdict = Callable[[CheckVerdict], Awaitable[None]]


class PlaceImages(Protocol):
    """One place's outlined image for the agent's own look (tool `look`), from the same imagery router and rate-limit
    cooldown as the checks (sharpest source first). Implemented by the checkers (HaikuChecker, FakeChecker)."""

    async def chip(self, item: CheckItem, size_m: float, px: int, year: int | None = None) -> dict[str, Any]:
        """chip_id, image_bytes, source, native_gsd_m, effective_gsd_m, captured, coverage; with `year`, an image
        taken within a year of it. Raises ChipUnavailable (no imagery) or ToolError."""
        ...


class Checker(Protocol):
    """Checks every item (settings.haiku_concurrency at once), calling on_verdict as each answer arrives (the app's
    check_result events). Always finishes a started check, also past G7 and after cancel."""

    async def check(
        self, call: CallContext, req: CheckRequest, on_verdict: OnVerdict | None = None
    ) -> list[CheckVerdict]: ...


# ---- gates ---------------------------------------------------------------------------------------------------------


class GateVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gate: Gate
    refuse: bool  # False = a warning (G6, thin negatives): the call runs and the message joins `warnings`
    message: str  # short reason
    next: str  # what to do instead


class GateCheck(Protocol):
    """One hard rule. Runs before a tool; None = passes."""

    gate: Gate

    async def __call__(self, ctx: ToolContext, tool: str, inp: ToolIn) -> GateVerdict | None: ...


# ---- tools ---------------------------------------------------------------------------------------------------------


@dataclass
class ToolResult:
    output: ToolOut  # what the model reads (JSON), ends with status, next, budget
    summary: str  # one line for the process panel and agent_steps.summary
    full: dict[str, Any] | None = None  # the full output for agent_steps.output ("one click away"); default output
    reply_now: bool = False  # the next model call gets no tools (not_possible, a question to the user)
    search_id: UUID | None = None  # the search this call opened or worked on (becomes the active one)
    blocks: list[dict[str, Any]] = field(default_factory=list)  # tool_result content after the output (look's images)


class Tool(Protocol):
    name: str
    input_model: type[ToolIn]
    output_model: type[ToolOut]

    async def run(self, ctx: ToolContext, inp: Any) -> ToolResult: ...


@dataclass(frozen=True)
class Sight:
    """A place the agent saw with `look` in this message: a relabel must point at one."""

    chip_id: str | None
    source: str | None
    m_per_px: float | None
    # The time the image was looked at in (checking.check_time; a pair: the after image's year), so a relabel's
    # label holds the time it rests on.
    year: int | None = None
    year_from: int | None = None
    direction: Direction | None = None


@dataclass
class ToolContext:
    """Everything a tool may use for one agent message. Tools never call Anthropic or Postgres directly."""

    job_id: str
    user_id: str
    chat_id: UUID
    message_id: UUID
    store: ChatStore
    search: SearchV2
    checker: Checker
    meter: Meter
    events: EventSink
    settings: AgentSettings
    run_id: str = ""
    search_id: UUID | None = None  # the active search (set by set_scope(new), routing or the UI)
    step_id: UUID | None = None  # the agent_steps row of the running tool call
    cancel: asyncio.Event = field(default_factory=asyncio.Event)  # Stop pressed: finish the step, then end
    started: float = field(default_factory=time.monotonic)
    refine_rounds: int = 0  # refine rounds run in this message
    handles: dict[str, UUID] = field(default_factory=dict)  # "s1" -> search id, filled from the store
    images: PlaceImages | None = None  # the tool `look` answers "not available" without
    seen: dict[UUID, Sight] = field(default_factory=dict)  # places `look` showed the agent in this message
    look_images: int = 0  # images `look` sent the agent in this message
    agent: AgentName = AgentName.default  # the chat's agent (v2/agents.py): its prompt and tools
    # POST /v1/vectors answers of this message, by request (AGENT_REUSE_VECTORS; v2.tools.common.vectors)
    vectors: dict[str, dict[str, Any]] = field(default_factory=dict)

    def call(self, purpose: LlmPurpose) -> CallContext:
        return CallContext(
            user_id=self.user_id, purpose=purpose, job_id=self.job_id, chat_id=self.chat_id,
            message_id=self.message_id, search_id=self.search_id, step_id=self.step_id,
        )  # fmt: skip

    def elapsed_s(self) -> float:
        return time.monotonic() - self.started

    async def budget(self) -> Budget:
        s = self.settings
        return Budget(
            usd_left=round(max(0.0, s.message_budget_usd - await self.meter.message_usd(self.message_id)), 4),
            s_left=round(max(0.0, s.message_wall_s - self.elapsed_s()), 1),
            refine_rounds_left=max(0, MAX_REFINE_ROUNDS_PER_MESSAGE - self.refine_rounds),
        )

    def resolve(self, handle: str) -> UUID:
        """s1 -> the search's uuid (KeyError for an unknown handle; tools answer status=error)."""
        return self.handles[handle]
