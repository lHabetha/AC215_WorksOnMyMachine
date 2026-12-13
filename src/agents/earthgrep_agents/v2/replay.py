"""Show results again: a replay job puts an old agent message's results back on the map (Linus, 3 Nov 2026).

Redis keeps a job's events and the check images for 24 h; after that GET /jobs/{id} rebuilds only the answer text
and the scope from the chat (earthgrep_api.chats.job_from_history). Everything else the message showed is still in
Postgres: its `show` step (search, round, filter), the round's results and places, and the labels. POST
/jobs/{id}/replay queues a job with options.replay_of = the old job; the worker (here) sends that state again as
ordinary events, in the order the app needs them:

    status running · searches · scope · round · show · cost · final     (map and list complete, < 1 s)
    check_result per labelled shown place, best first, with a fresh image   (images fill in, ~10-20 s for 250)
    status done

Labels count as they were when the message finished (later messages may have checked again). The images are fetched
again with the same size and outline as the check (deterministic chip ids, so a chip still cached is reused); the
source can be newer imagery than the one Haiku saw. Nothing is written to Postgres and no model is called.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from redis.asyncio import Redis

from earthgrep import jobs
from earthgrep.agent_schemas import (
    YEAR,
    CheckResultData,
    CostData,
    EventData,
    EventType,
    FinalData,
    Label,
    Message,
    Round,
    ScopeData,
    Search,
    SearchesData,
    SearchSummary,
    ShowFilter,
    ToolStatus,
    search_line,
)
from earthgrep.chats import ChatStore, latest_labels, utcnow
from earthgrep.runlog import get_logger
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import CheckItem
from earthgrep_agents.v2.checker import ChipSource, chip_pixels, chip_width, outlined, taken
from earthgrep_agents.v2.energy import EnergyDbFactory, fake_energy_db
from earthgrep_agents.v2.schemas import EnergyFilter
from earthgrep_agents.v2.tools.checking import chip_url
from earthgrep_agents.v2.tools.common import scope_line
from earthgrep_agents.v2.tools.show import shown_round

log = get_logger("agents")
CHIP_TIMEOUT_S = 20.0  # one image; a slow source leaves that place without a picture, not the replay hanging
DEFAULT_CHIP_M = 600.0  # chip_width's fallback when the search has no concept card


@dataclass
class Snapshot:
    """What an old message showed, ready to send: events in order, then the labels whose images to fetch again."""

    events: list[tuple[EventType, EventData]] = field(default_factory=list)
    checks: list[tuple[Label, CheckItem]] = field(default_factory=list)  # display order
    search: Search | None = None
    round: Round | None = None


def _ok(status: Any) -> bool:
    return status is None or status == ToolStatus.ok or status == "ok"


async def _shown_round(
    store: ChatStore, agent: Message, cutoff: datetime
) -> tuple[Search, Round, ShowFilter, EnergyFilter | None] | None:
    """The message's last successful `show` (search, round, filter, energy filter); else its search's latest round
    then (default, no energy filter)."""
    shows = [s for s in await store.steps_for_message(agent.id) if s.name == "show" and _ok(s.status) and s.search_id]
    if shows:
        step = shows[-1]
        search = await store.get_search(step.search_id)  # ty: ignore[invalid-argument-type]
        n = (step.output or {}).get("round") or step.input.get("round")
        filt = ShowFilter(step.input.get("filter") or ShowFilter.default)
        energy = EnergyFilter.model_validate(step.input["energy"]) if step.input.get("energy") else None
    else:
        search = await store.get_search(agent.search_id) if agent.search_id else None
        n, filt, energy = None, ShowFilter.default, None
    if search is None:
        return None
    rounds = [r for r in await store.list_rounds(search.id) if r.created_at <= cutoff]
    rnd = next((r for r in rounds if r.n == n), None) if n else None
    rnd = rnd or (rounds[-1] if rounds else None)
    return (search, rnd, filt, energy) if rnd else None


async def snapshot(store: ChatStore, agent: Message, energy_factory: EnergyDbFactory | None = None) -> Snapshot:
    """Rebuild what the agent message `agent` showed, from the chat store (and, for a show with an energy filter, the
    energy tables again: `energy_factory`, default the OSM database)."""
    snap = Snapshot()
    cutoff = agent.finished_at or utcnow()
    searches = [s for s in await store.list_searches(agent.chat_id) if s.created_at <= cutoff]
    scopes = {s.id: await store.get_scope(s.scope_id) if s.scope_id else None for s in searches}
    summaries = [
        SearchSummary(id=s.id, handle=s.handle, title=s.title, line=search_line(s, sc.label if sc else None))
        for s in searches
        for sc in [scopes[s.id]]
    ]
    found = await _shown_round(store, agent, cutoff)
    active = found[0].id if found else agent.search_id
    snap.events.append((EventType.searches, SearchesData(active_search_id=active, searches=summaries)))
    line = None
    if found:
        search, rnd, filt, energy = found
        snap.search, snap.round = search, rnd
        scope = await store.get_scope(rnd.scope_id) or scopes.get(search.id)
        if scope is not None:
            line = scope_line(scope)
            snap.events.append((EventType.scope, ScopeData(search_id=search.id, scope=scope)))
            labels = latest_labels([lb for lb in await store.labels_for_search(search.id) if lb.created_at <= cutoff])
            view = await shown_round(store, search, scope, rnd, filt, labels, energy, energy_factory)
            snap.events += [(EventType.round, view.round_data), (EventType.show, view.show)]
            card = search.concept_card
            for it in view.shown:
                lab = labels.get(it.place_id)
                if lab is not None:
                    item = CheckItem(place_id=it.place_id, lon=it.lon, lat=it.lat, geometry=it.geometry)
                    item.size_m = chip_width(item, card) if card else DEFAULT_CHIP_M
                    snap.checks.append((lab, item))
    if agent.cost_usd is not None:
        snap.events.append((EventType.cost, CostData(message_usd=float(agent.cost_usd))))
    if agent.kind is not None:
        elapsed = (agent.finished_at - agent.created_at).total_seconds() if agent.finished_at else None
        final = FinalData(
            kind=agent.kind, text=agent.text, search_id=agent.search_id or (snap.search.id if snap.search else None),
            reason_code=agent.reason_code, scope_line=line,
            cost_usd=float(agent.cost_usd) if agent.cost_usd is not None else None, elapsed_s=elapsed,
        )  # fmt: skip
        snap.events.append((EventType.final, final))
    return snap


def check_event(lab: Label, chip: dict[str, Any] | None, before: dict[str, Any] | None = None) -> CheckResultData:
    """The label as the check sent it, with the image(s) fetched now (or none): a change pair's before image too."""
    c = chip or {}
    gsd = c.get("effective_gsd_m") or c.get("native_gsd_m") or c.get("gsd_m")
    chip_id = str(c["chip_id"]) if chip else None
    before_id = str(before["chip_id"]) if before else None
    return CheckResultData(
        search_id=lab.search_id, place_id=lab.place_id, round_id=lab.round_id, label=lab.label, score=lab.score,
        reason=lab.reason, chip_id=chip_id, chip_url=chip_url(chip_id), seen=lab.seen,
        capped=lab.cap_reason is not None, image_source=str(c.get("source") or "") or None,
        image_gsd_m=round(float(gsd), 2) if gsd else None, captured=taken(c.get("captured")),
        before_chip_id=before_id, before_chip_url=chip_url(before_id),
        before_captured=taken(before.get("captured")) if before else None,
    )  # fmt: skip


async def _emit(r: Redis, job_id: str, type: EventType, data: EventData) -> None:
    await jobs.append_event(r, job_id, type.value, data.model_dump(mode="json"))


async def run_replay(
    r: Redis, job_id: str, of_job: str, *, store: ChatStore, chips: ChipSource | None, settings: AgentSettings
) -> str:
    """The replay job `job_id` for the old job `of_job` (the API checked it is the caller's)."""
    await jobs.set_status(r, job_id, "running")
    await jobs.append_event(r, job_id, "status", {"phase": "running", "detail": "replay"})
    agent = await store.message_for_job(of_job)
    if agent is None:
        await jobs.append_event(r, job_id, "error", {"code": "not_found", "message": "This answer is not saved.",
                                                     "retry_after_s": None, "details": {}})  # fmt: skip
        await jobs.set_status(r, job_id, "failed")
        await jobs.append_event(r, job_id, "status", {"phase": "failed", "detail": "replay"})
        return "failed: no message"
    snap = await snapshot(store, agent, fake_energy_db if settings.fakes else None)
    for t, d in snap.events:
        await _emit(r, job_id, t, d)
    sem = asyncio.Semaphore(settings.vision_concurrency)
    fetched = 0

    async def fetch(item: CheckItem, year: int | None) -> dict[str, Any] | None:
        """The image of the year the label was checked in (the newest year: the newest image), or None."""
        nonlocal fetched
        if chips is None:
            return None
        size = item.size_m or DEFAULT_CHIP_M
        try:
            async with sem:
                chip = await asyncio.wait_for(
                    outlined(chips, item, size, chip_pixels(size, settings), None if year == YEAR else year),
                    CHIP_TIMEOUT_S,
                )
            if not chips.stores_chips:  # fakes: GET /api/v1/chips/{id} serves what Redis has
                await jobs.store_chip(r, str(chip["chip_id"]), chip["image_bytes"])
            fetched += 1
            return chip
        except Exception as e:  # no image (now), a rate limit or a timeout: the place keeps its label, no picture
            log.info("replay chip missing", extra={"job_id": job_id, "error": repr(e)[:200]})
            return None

    async def one(lab: Label, item: CheckItem) -> None:
        chip = await fetch(item, lab.year)
        before = await fetch(item, lab.year_from) if lab.year_from is not None else None
        await _emit(r, job_id, EventType.check_result, check_event(lab, chip, before))

    await asyncio.gather(*(one(lab, item) for lab, item in snap.checks))
    await jobs.set_status(r, job_id, "done")
    await jobs.append_event(r, job_id, "status", {"phase": "done", "detail": "replay"})
    log.info(
        "v2 replay done",
        extra={"job_id": job_id, "run_id": job_id, "of_job": of_job, "message_id": str(agent.id),
               "round": snap.round.n if snap.round else None, "checks": len(snap.checks), "chips": fetched},
    )  # fmt: skip
    return f"replayed {of_job}: {len(snap.checks)} checks, {fetched} images"


def replay_of(meta: dict[str, Any]) -> str | None:
    """The old job a queued job replays (POST /jobs/{id}/replay), or None for an ordinary message."""
    v = (meta.get("options") or {}).get("replay_of")
    return str(v) if v else None
