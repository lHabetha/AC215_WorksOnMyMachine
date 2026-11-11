"""show (P37): filters, the 250 cap, coarse-image unsure, events; finalize: scope, changed, new search, auto show."""

from datetime import UTC, datetime, timedelta

from earthgrep.agent_schemas import (
    MAX_SHOWN,
    CheckLabel,
    EventType,
    Label,
    LabelSource,
    Message,
    Search,
    SearchType,
    ShowFilter,
    Step,
    StepKind,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import ListSink, make_context
from earthgrep_agents.v2.schemas import SearchIn, ShowIn, ShowOut
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.show import ShowTool, finalize
from earthgrep_agents.v2.tools.testing import seed_search

CYCLE = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no, CheckLabel.sure_no]


async def _searched(potential: int = 100) -> tuple[ToolContext, Search]:
    ctx = await make_context()
    s = await seed_search(ctx)
    await ctx.store.update_search(s.id, potential_results=potential)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    return ctx, s


async def _label_all(ctx: ToolContext, s: Search, coarse_every: int = 0) -> None:
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    res = await ctx.store.results_for_round(rnd.id)
    labels = []
    for r in res:
        lab = CYCLE[(r.rank - 1) % 5]
        capped = bool(coarse_every) and lab is CheckLabel.unsure and r.rank % coarse_every == 0
        labels.append(
            Label(
                id=new_id(), search_id=s.id, place_id=r.place_id, label=lab, score=lab.score,
                source=LabelSource.haiku, cap_reason="10 m image" if capped else None, lon=0, lat=0,
                created_at=datetime.now(UTC),
            )
        )  # fmt: skip
    await ctx.store.add_labels(labels)


async def _show(ctx: ToolContext, f: ShowFilter = ShowFilter.default, rnd: int | None = None) -> ShowOut:
    out = (await ShowTool().run(ctx, ShowIn(search_id="s1", filter=f, round=rnd))).output
    assert isinstance(out, ShowOut)
    return out


async def test_default_hides_both_no_tiers_and_caps_at_250() -> None:
    ctx, s = await _searched(500)
    await _label_all(ctx, s)
    out = await _show(ctx)
    assert out.status is ToolStatus.ok
    assert (out.shown, out.total) == (MAX_SHOWN, 500)
    assert not {Tier.likely_no, Tier.sure_no} & set(out.by_tier)
    assert out.by_tier[Tier.sure_yes] == 100
    assert out.note == "250 of 300 shown; the export has all 500; 200 hidden by the filter 'default'"
    assert out.scope_line == "Massachusetts · 2025 · 40 m"
    assert isinstance(ctx.events, ListSink)
    (ev,) = ctx.events.of(EventType.show)
    assert len(ev.place_ids) == MAX_SHOWN  # type: ignore[attr-defined]
    assert (await ctx.store.get_search(s.id)).shown == MAX_SHOWN  # type: ignore[union-attr]


async def test_all_and_sure_filters() -> None:
    ctx, s = await _searched(100)
    await _label_all(ctx, s, coarse_every=2)  # unsure at ranks 3, 8, 13, ...: the even ones are capped
    out = await _show(ctx, ShowFilter.all)
    assert (out.shown, out.note) == (100, None)
    assert out.by_tier[Tier.sure_no] == 20
    out = await _show(ctx, ShowFilter.sure)
    assert out.by_tier == {Tier.sure_yes: 20, Tier.likely_yes: 20, Tier.unsure: 10}
    assert out.note == "50 hidden by the filter 'sure'; 10 unsure kept: the images are too coarse to be sure"


async def test_unchecked_warns_and_no_round_refuses() -> None:
    ctx, _ = await _searched()
    out = await _show(ctx)
    assert out.by_tier == {Tier.unchecked: 100}
    assert out.warnings == ["100 shown places are not checked"]
    assert (await _show(ctx, rnd=7)).status is ToolStatus.refused
    ctx2 = await make_context()
    await seed_search(ctx2)
    assert (await _show(ctx2)).warnings == ["no round yet"]


async def test_finalize_auto_shows_and_names_scope() -> None:
    ctx, s = await _searched()
    facts = await finalize(ctx)
    assert facts is not None
    assert facts.auto_shown
    assert facts.scope_line == "Massachusetts · 2025 · 40 m"
    assert facts.changed is None
    assert not facts.new_search  # no agent message stored: not known as new
    assert isinstance(ctx.events, ListSink)
    assert len(ctx.events.of(EventType.show)) == 1
    await ctx.store.add_step(
        Step(
            id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=s.id, seq=1,
            kind=StepKind.tool_call, name="show", output={"round": 1}, status=ToolStatus.ok,
            started_at=datetime.now(UTC),
        )
    )  # fmt: skip
    assert not (await finalize(ctx)).auto_shown  # type: ignore[union-attr]


def _step(ctx: ToolContext, s: Search, seq: int, name: str, output: dict[str, int]) -> Step:
    return Step(
        id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=s.id, seq=seq,
        kind=StepKind.tool_call, name=name, output=output, status=ToolStatus.ok, started_at=datetime.now(UTC),
    )  # fmt: skip


async def test_finalize_keeps_the_round_the_agent_chose() -> None:
    """A show of round 1 after the refine is the agent's choice; a show before the refine is not."""
    ctx, s = await _searched()
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))  # round 2, the latest
    assert isinstance(ctx.events, ListSink)
    await ctx.store.add_step(_step(ctx, s, 1, "search", {"round": 1}))
    await ctx.store.add_step(_step(ctx, s, 2, "show", {"round": 1}))
    await ctx.store.add_step(_step(ctx, s, 3, "search", {"round": 2}))
    assert (await finalize(ctx)).auto_shown  # type: ignore[union-attr]  # shown before round 2: code shows round 2
    assert len(ctx.events.of(EventType.show)) == 1
    await ctx.store.add_step(_step(ctx, s, 4, "show", {"round": 1}))
    assert not (await finalize(ctx)).auto_shown  # type: ignore[union-attr]  # round 1 again after it: kept
    assert len(ctx.events.of(EventType.show)) == 1


async def test_finalize_changed_line_and_new_search_note() -> None:
    ctx, s = await _searched()
    ctx.message_id = new_id()  # the next agent message
    await ctx.store.add_message(
        Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", created_at=datetime.now(UTC) - timedelta(1))
    )
    await ctx.store.update_search(s.id, potential_results=150)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    facts = await finalize(ctx)
    assert facts is not None
    assert facts.changed == "Changed since round 1: 150 potential results instead of 100"
    assert facts.new_search  # the search was opened after this message started
    assert facts.new_search_note is None  # the only search of the chat
    await seed_search(ctx)
    facts = await finalize(ctx)
    assert facts is not None
    assert facts.new_search_note == "Opened a new search s2 (Golf courses)."
    ctx.search_id = None
    assert await finalize(ctx) is None
