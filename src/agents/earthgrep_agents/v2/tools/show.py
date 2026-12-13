"""The `show` tool and the final message's facts (P37).

show sends one round's results to the app with a filter: `default` hides only sure_no, `all` shows every tier,
`sure` shows sure and probable matches (plus the unsure ones whose images were too coarse to be sure). At most
MAX_SHOWN places, picked by tier, then search score, then rank; the export always has every result.

`finalize()` gives the loop what the final message must state: the scope line, the "changed since" line, whether
this turn opened a new search; and it shows the default view of the latest round this turn made when the agent did
not call show after its last search.
"""

from collections import Counter
from dataclasses import dataclass
from uuid import UUID

from earthgrep.agent_schemas import (
    MAX_POTENTIAL,
    MAX_SHOWN,
    SHOW_TIERS,
    TIER_ORDER,
    CheckLabel,
    Diagnosis,
    EventType,
    Label,
    Place,
    Result,
    ResultItem,
    Round,
    RoundData,
    Scope,
    Search,
    Seen,
    ShowData,
    ShowFilter,
    Tier,
    ToolStatus,
)
from earthgrep.chats import ChatStore, latest_labels
from earthgrep.runlog import get_logger
from earthgrep.showing import shown_examples
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.energy import EnergyDbFactory, EnergyView, apply_energy, energy_db, fake_energy_db
from earthgrep_agents.v2.schemas import EnergyFilter, ShowIn, ShowOut
from earthgrep_agents.v2.tools.common import (
    ToolFail,
    changed_line,
    example_refs,
    fail_result,
    load_search,
    round_time,
    scope_line,
)
from earthgrep_agents.v2.tools.search import result_item

log = get_logger("agents")


def too_coarse(lab: Label | None, rnd: Round) -> bool:
    """An unsure label that only stays unsure because the image cannot show more (capped, or seen limited)."""
    if lab is None or lab.label is not CheckLabel.unsure:
        return False
    return lab.cap_reason is not None or lab.seen is Seen.limited or rnd.diagnosis is Diagnosis.imagery


def pick_shown(
    items: list[ResultItem], labels: dict[UUID, Label], rnd: Round, filter: ShowFilter
) -> tuple[list[ResultItem], str | None]:
    """The places to show, in display order, and the note that explains what is left out."""
    tiers = SHOW_TIERS[filter]
    coarse = [it for it in items if filter is ShowFilter.sure and too_coarse(labels.get(it.place_id), rnd)]
    coarse_ids = {it.place_id for it in coarse}
    keep = [it for it in items if it.tier in tiers or it.place_id in coarse_ids]
    keep.sort(key=lambda it: (TIER_ORDER.index(it.tier), -it.score, it.rank))
    notes = []
    if len(keep) > MAX_SHOWN:
        notes.append(f"{MAX_SHOWN} of {len(keep)} shown; the export has all {len(items)}")
    hidden = len(items) - len(keep)
    if hidden:
        notes.append(f"{hidden} hidden by the filter '{filter.value}'")
    if coarse:
        notes.append(f"{len(coarse)} unsure kept: the images are too coarse to be sure")
    return keep[:MAX_SHOWN], "; ".join(notes) or None


def example_items(
    examples: list[Place], labels: dict[UUID, Label], refs: dict[UUID, str], rnd: Round, first_rank: int, room: int
) -> list[ResultItem]:
    """Examples as result items after the round's own (ranks continue after its last), marked example=True + ref."""
    out = []
    for i, p in enumerate(examples[: max(0, room)]):
        r = Result(round_id=rnd.id, place_id=p.id, rank=min(first_rank + i, MAX_POTENTIAL), score=0.0)
        it = result_item(r, p, labels.get(p.id))
        out.append(ResultItem.model_validate(it.model_dump() | {"example": True, "ref": refs.get(p.id)}))
    return out


@dataclass
class ShownRound:
    """What `show` sends for one round: the round's items (+ the unsure examples shown with them), the shown places in
    display order, and the round and show events. Also what a replay of an old message sends (v2/replay.py)."""

    items: list[ResultItem]
    extra: list[ResultItem]
    shown: list[ResultItem]
    round_data: RoundData
    show: ShowData
    energy: EnergyView | None = None  # with an energy filter (US power plants)


async def shown_round(
    store: ChatStore, search: Search, scope: Scope, rnd: Round, filter: ShowFilter, labels: dict[UUID, Label],
    energy: EnergyFilter | None = None, energy_factory: EnergyDbFactory | None = None,
) -> ShownRound:  # fmt: skip
    """The round's results with `labels` (latest per place), picked for `filter`, plus the always-shown examples.
    With `energy`: every item gets its plant's capacity and year (one query), and only the ones that pass are shown."""
    rscope = await store.get_scope(rnd.scope_id) or scope
    results = await store.results_for_round(rnd.id)
    places = {p.id: p for p in await store.get_places(search.id, [r.place_id for r in results])}
    items = [result_item(r, places[r.place_id], labels.get(r.place_id)) for r in results]
    ev = None
    if energy is not None:
        ev = await apply_energy(items, places, rnd, energy, energy_factory or energy_db)
        items = ev.items
        shown, note = pick_shown(ev.kept, labels, rnd, filter)
        note = "; ".join(x for x in (ev.note, note) if x)
    else:
        shown, note = pick_shown(items, labels, rnd, filter)
    all_places = await store.get_places(search.id)
    always = shown_examples(all_places, labels, {it.place_id for it in items}, len(items))
    extra = example_items(always, labels, example_refs(all_places), rnd, len(items) + 1, len(always))
    if extra:
        shown = shown[: MAX_SHOWN - len(extra)] + extra
        ex_note = f"{len(extra)} unsure examples shown too"
        note = f"{note}; {ex_note}" if note else ex_note
    round_data = RoundData(
        search_id=search.id, round_id=rnd.id, n=rnd.n, type=rnd.type, resolution_m=rscope.resolution_m,
        **round_time(rnd), results=items + extra, tier_counts=dict(Counter(it.tier for it in items)),
    )  # fmt: skip
    show = ShowData(
        search_id=search.id, round_id=rnd.id, filter=filter, place_ids=[it.place_id for it in shown],
        total=len(items), note=note, scope_line=scope_line(rscope),
    )  # fmt: skip
    return ShownRound(items=items, extra=extra, shown=shown, round_data=round_data, show=show, energy=ev)


class ShowTool:
    name = "show"
    input_model = ShowIn
    output_model = ShowOut

    def __init__(self, energy_factory: EnergyDbFactory | None = None) -> None:
        self.energy_factory = energy_factory  # None: fake_energy_db with EARTHGREP_FAKES, else energy_db

    async def run(self, ctx: ToolContext, inp: ShowIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, ShowOut, f, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: ShowIn) -> ToolResult:
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None
        rounds = await ctx.store.list_rounds(search.id)
        rnd = next((r for r in rounds if r.n == inp.round), None) if inp.round else (rounds[-1] if rounds else None)
        if rnd is None:
            what = f"no round {inp.round}" if inp.round else "no round yet"
            raise ToolFail(ToolStatus.refused, what, f"Run search on {search.handle} first.")
        labels = latest_labels(await ctx.store.labels_for_search(search.id))
        factory = self.energy_factory or (fake_energy_db if ctx.settings.fakes else energy_db)
        view = await shown_round(ctx.store, search, scope, rnd, inp.filter, labels, inp.energy, factory)
        if view.extra or view.energy is not None:  # the app lists the round's items: send them again (examples, energy)
            await ctx.events.emit(EventType.round, view.round_data)
        await ctx.events.emit(EventType.show, view.show)
        shown, items, note, line = view.shown, view.items, view.show.note, view.show.scope_line
        await ctx.store.update_search(search.id, shown=len(shown))
        by_tier: dict[Tier, int] = {}
        for it in shown:
            by_tier[it.tier] = by_tier.get(it.tier, 0) + 1
        warnings = []
        if view.energy is not None and view.energy.warning:
            warnings.append(view.energy.warning)
        if by_tier.get(Tier.unchecked):
            warnings.append(f"{by_tier[Tier.unchecked]} shown places are not checked")
        if shown:
            nxt = f"Write the final message: name the scope ({line}) and, for a follow-up, say what changed."
        elif view.energy is not None:
            nxt = "No result fits the energy filter: say so with the counts, or show without it if the user agrees."
        else:
            nxt = "Nothing to show with this filter: refine, change the filter if the user asked, or say why."
        out = ShowOut(
            status=ToolStatus.ok, next=nxt, budget=await ctx.budget(), warnings=warnings, search_id=search.handle,
            round=rnd.n, shown=len(shown), total=len(items), by_tier=by_tier, note=note, scope_line=line,
            energy=view.energy.counts if view.energy is not None else None,
        )  # fmt: skip
        log.info(
            "v2 show",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "round": rnd.n,
                   "filter": inp.filter.value, "shown": len(shown), "total": len(items),
                   "energy": view.energy.counts if view.energy is not None else None},
        )  # fmt: skip
        summary = f"{search.handle} round {rnd.n}: {len(shown)} of {len(items)} shown ({inp.filter.value})"
        full = None
        if view.energy is not None:  # stored with the step only (earthgrep.showing.energy_of_show), not for the model
            full = out.model_dump(mode="json") | {
                "energy_place_ids": [str(it.place_id) for it in shown],
                "energy_facts": {str(it.place_id): it.energy.model_dump(mode="json", exclude_none=True)
                                 for it in view.energy.items if it.energy is not None},
            }  # fmt: skip
            summary += f"; energy {view.energy.counts['kept']} kept"
        return ToolResult(output=out, summary=summary, search_id=search.id, full=full)


@dataclass
class FinalFacts:
    """What the final message states, built from the data (FinalData.scope_line / changed / new_search)."""

    search_id: UUID
    handle: str
    scope_line: str | None
    changed: str | None  # "Changed since round 1: ..." when this turn ran a round on a search that had one before
    new_search: bool  # this turn opened the search ...
    new_search_note: str | None  # ... and the chat had others: "Opened a new search s2 (Driving ranges)."
    auto_shown: bool  # code showed the default view because the agent did not call show


async def finalize(ctx: ToolContext, search_id: UUID | None = None) -> FinalFacts | None:
    """Called by the loop before the final message. None when the turn worked on no search."""
    sid = search_id or ctx.search_id
    search = await ctx.store.get_search(sid) if sid else None
    if search is None:
        return None
    scope = await ctx.store.get_scope(search.scope_id) if search.scope_id else None
    rounds = await ctx.store.list_rounds(search.id)
    mine = [r for r in rounds if r.message_id == ctx.message_id]
    before = [r for r in rounds if r.message_id != ctx.message_id]
    changed = changed_line(before[-1], mine[-1]) if mine and before else None
    auto = False
    if mine:
        steps = await ctx.store.steps_for_message(ctx.message_id)
        ok = [s for s in steps if s.search_id == search.id and s.status is ToolStatus.ok]
        last_search = max((s.seq for s in ok if s.name == "search"), default=0)
        # A show after the last search is the agent's choice of round (it may keep an earlier round over a refine
        # that came out worse): code does not show another round on top of it.
        if not any(s.name == "show" and s.seq > last_search for s in ok):
            res = await ShowTool().run(ctx, ShowIn(search_id=search.handle, round=mine[-1].n))
            auto = res.output.status is ToolStatus.ok
    msg = next((m for m in await ctx.store.list_messages(search.chat_id) if m.id == ctx.message_id), None)
    new = msg is not None and search.created_at >= msg.created_at
    others = new and len(await ctx.store.list_searches(search.chat_id)) > 1
    return FinalFacts(
        search_id=search.id, handle=search.handle, scope_line=scope_line(scope) if scope else None, changed=changed,
        new_search=new, new_search_note=f"Opened a new search {search.handle} ({search.title})." if others else None,
        auto_shown=auto,
    )  # fmt: skip
