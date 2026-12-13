"""show's energy filter (US power plants, docs/ms5/energy-capacity.md): the filter rules, show with and without it,
a database that is down, the stored selection, the export, make_file and replay."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from earthgrep.agent_schemas import (
    ChangeInfo,
    CheckLabel,
    EnergyCategory,
    EnergyFacts,
    EventType,
    FinalKind,
    Label,
    LabelSource,
    Message,
    MessageStatus,
    Search,
    SearchType,
    Step,
    StepKind,
    ToolStatus,
    new_id,
)
from earthgrep.results_export import export_rows, to_csv
from earthgrep.showing import ENERGY_COLUMNS, energy_of_show
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.energy import KIND_CATEGORIES, built_years, categories, passes
from earthgrep_agents.v2.fakes import ListSink, make_context
from earthgrep_agents.v2.replay import snapshot
from earthgrep_agents.v2.schemas import EnergyFilter, MakeFileIn, MakeFileOut, SearchIn, ShowIn, ShowOut
from earthgrep_agents.v2.tools.make_file import MakeFileTool
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.show import ShowTool
from earthgrep_agents.v2.tools.testing import seed_search
from earthgrep_tools.energy import EnergyDb, EnergyUnavailable, FakeEnergyDb

SOLAR = EnergyCategory.solar_pv


def facts(mw: float | None, year: int | None = None, estimate: bool = False, **kw: object) -> EnergyFacts:
    return EnergyFacts.model_validate(
        {"category": SOLAR, "capacity_mw": mw, "first_year": year, "estimate": estimate, "source": "EIA"} | kw
    )


def flt(**kw: object) -> EnergyFilter:
    return EnergyFilter.model_validate({"kinds": ["solar"]} | kw)


def test_passes_capacity_and_year() -> None:
    big_new, small_old = facts(120, 2022), facts(5, 2015)
    f = flt(min_mw=50, built_after=2020)
    assert passes(big_new, f) == (True, None)
    assert passes(small_old, f) == (False, "outside")
    assert passes(facts(120, 2020), f) == (False, "outside")  # "after 2020" is strict for a registry year
    assert passes(None, f) == (False, "unknown_capacity")
    assert passes(facts(120, None), f) == (False, "unknown_year")
    assert passes(small_old, flt(max_mw=10, built_before=2016)) == (True, None)
    assert passes(None, flt()) == (True, None)  # no bounds: capacities only, nothing hidden


def test_passes_estimates_and_change_years() -> None:
    est = facts(80, estimate=True, built_from=2020, built_to=2025)
    assert passes(est, flt(min_mw=50, built_after=2020)) == (True, None)  # changed since 2020 counts as after 2020
    assert passes(est, flt(min_mw=50, include_estimates=False)) == (False, "unknown_capacity")
    assert passes(est, flt(built_before=2024)) == (False, "outside")


def test_kinds_map_to_table_categories() -> None:
    assert categories(flt(kinds=["gas"]))[0] is EnergyCategory.gas_combined_cycle
    assert len(categories(flt(kinds=["gas"]))) == 5
    assert categories(flt(kinds=["battery", "solar"]))[:2] == [EnergyCategory.battery, EnergyCategory.storage_other]
    assert {c for cs in KIND_CATEGORIES.values() for c in cs} == set(EnergyCategory) - {EnergyCategory.other}


def factory(known: dict[str, EnergyFacts]):
    @asynccontextmanager
    async def make() -> AsyncGenerator[EnergyDb]:
        yield FakeEnergyDb(known)

    return make


@asynccontextmanager
async def down() -> AsyncGenerator[EnergyDb]:
    raise EnergyUnavailable("OSM database unreachable: test")
    yield FakeEnergyDb()  # pragma: no cover


async def _searched() -> tuple[ToolContext, Search, list]:
    ctx = await make_context()
    s = await seed_search(ctx, title="Solar farms")
    await ctx.store.update_search(s.id, potential_results=20)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    results = await ctx.store.results_for_round(rnd.id)
    now = datetime.now(UTC)
    await ctx.store.add_labels([
        Label(id=new_id(), search_id=s.id, place_id=r.place_id, label=CheckLabel.sure_yes, score=1.0,
              source=LabelSource.haiku, lon=0, lat=0, created_at=now)
        for r in results
    ])  # fmt: skip
    ctx.events = ListSink()
    return ctx, s, results


async def _show(ctx: ToolContext, tool: ShowTool, energy: EnergyFilter | None) -> tuple[ShowOut, ToolResult]:
    res = await tool.run(ctx, ShowIn(search_id="s1", energy=energy))
    assert isinstance(res.output, ShowOut)
    return res.output, res


async def test_show_without_energy_is_unchanged() -> None:
    ctx, _, results = await _searched()
    out, res = await _show(ctx, ShowTool(factory({})), None)
    assert (out.shown, out.energy, res.full) == (len(results), None, None)
    assert isinstance(ctx.events, ListSink)
    assert ctx.events.of(EventType.round) == []  # no extra round event without examples or energy
    assert "energy" not in (out.note or "")


async def test_show_filters_by_capacity_and_year() -> None:
    ctx, _, results = await _searched()
    big = {str(results[0].place_id): facts(150, 2023, name="Big Sun"), str(results[1].place_id): facts(30, 2022),
           str(results[2].place_id): facts(200, 2012)}  # fmt: skip
    out, res = await _show(ctx, ShowTool(factory(big)), flt(min_mw=100, built_after=2020))
    assert out.status is ToolStatus.ok
    assert out.shown == 1
    assert out.energy is not None
    assert out.energy["registry"] == 3
    assert out.energy["kept"] == 1
    assert out.energy["estimated"] + out.energy["unknown"] == len(results) - 3
    assert "energy (> 100 MW, built after 2020): 1 of" in (out.note or "")
    assert isinstance(ctx.events, ListSink)
    (rnd_ev,) = ctx.events.of(EventType.round)  # sent again with the facts
    with_energy = {it.place_id: it.energy for it in rnd_ev.results}  # type: ignore[attr-defined]
    assert with_energy[results[0].place_id].name == "Big Sun"  # type: ignore[union-attr]
    (show_ev,) = ctx.events.of(EventType.show)
    assert show_ev.place_ids == [results[0].place_id]  # type: ignore[attr-defined]
    assert res.full is not None
    assert res.full["energy_place_ids"] == [str(results[0].place_id)]
    assert res.full["energy_facts"][str(results[0].place_id)]["capacity_mw"] == 150
    assert "energy_place_ids" not in out.model_dump()  # the model never sees the ids


async def test_unregistered_solar_gets_an_estimate() -> None:
    ctx, _, results = await _searched()
    out, _ = await _show(ctx, ShowTool(factory({})), flt())
    assert out.energy is not None
    assert out.energy["estimated"] == len(results)  # fake places are 8,000 m2 or more, in Massachusetts
    assert out.shown == len(results)  # no bounds: nothing hidden
    out, _ = await _show(ctx, ShowTool(factory({})), flt(min_mw=0.1, include_estimates=False))
    assert out.shown == 0
    assert out.next.startswith("No result fits the energy filter")


async def test_database_down_shows_everything_with_a_warning() -> None:
    ctx, _, results = await _searched()
    out, _ = await _show(ctx, ShowTool(down), flt(min_mw=100))
    assert out.status is ToolStatus.ok
    assert out.shown == len(results)
    assert any("capacity data unavailable" in w for w in out.warnings)


def test_built_years_only_for_gained_change_rounds() -> None:
    from types import SimpleNamespace

    def rnd(year_from: int | None, direction: str | None) -> object:
        change = ChangeInfo.model_construct(direction=direction) if direction else None
        return SimpleNamespace(year=2025, year_from=year_from, change=change)

    assert built_years(rnd(2020, "gained")) == (2020, 2025)  # type: ignore[arg-type]
    assert built_years(rnd(2020, "lost")) is None  # type: ignore[arg-type]
    assert built_years(rnd(None, None)) is None  # type: ignore[arg-type]


async def _stored(ctx: ToolContext, s: Search, res: ToolResult, energy: EnergyFilter) -> None:
    """What the steps machinery writes for a tool call (agent_steps: input, full output)."""
    await ctx.store.add_step(
        Step(id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=s.id, seq=1,
             kind=StepKind.tool_call, name="show",
             input=ShowIn(search_id="s1", energy=energy).model_dump(mode="json", exclude_none=True),
             output=res.full, status=ToolStatus.ok, started_at=datetime.now(UTC))
    )  # fmt: skip


async def test_export_make_file_and_replay_follow_the_stored_selection() -> None:
    ctx, s, results = await _searched()
    known = {str(results[0].place_id): facts(150, 2023), str(results[1].place_id): facts(30, 2022)}
    energy = flt(min_mw=100)
    tool = ShowTool(factory(known))
    _, res = await _show(ctx, tool, energy)
    await _stored(ctx, s, res, energy)

    sel = energy_of_show(await ctx.store.steps_for_search(s.id), 1)
    assert sel is not None
    assert sel[0] == [results[0].place_id]

    rows = await export_rows(ctx.store, s.id)
    by_rank = {r["rank"]: r for r in rows}
    assert by_rank[results[0].rank]["capacity_mw"] == 150
    assert by_rank[results[0].rank]["energy_shown"] is True
    assert by_rank[results[1].rank]["energy_shown"] is False
    header = to_csv(rows).splitlines()[0].split(",")
    assert header[-len(ENERGY_COLUMNS) :] == list(ENERGY_COLUMNS)

    made = (await MakeFileTool().run(ctx, MakeFileIn(search_id="s1", formats=["csv"]))).output  # type: ignore[list-item]
    assert isinstance(made, MakeFileOut)
    assert made.files[0].places == 1

    now = datetime.now(UTC)
    agent = Message(id=ctx.message_id, chat_id=ctx.chat_id, role="agent", text="Found it.", job_id=ctx.job_id,
                    search_id=s.id, status=MessageStatus.done, kind=FinalKind.results,
                    created_at=now - timedelta(seconds=30), finished_at=now + timedelta(seconds=1))  # fmt: skip
    await ctx.store.add_message(agent)
    snap = await snapshot(ctx.store, agent, factory(known))
    show = dict(snap.events)[EventType.show]
    assert show.place_ids == [results[0].place_id]  # type: ignore[attr-defined]


def test_scripted_energy_route() -> None:
    from earthgrep_agents.v2 import scripted

    name, steps = scripted.pick("solar farms over 50 MW built after 2020 in Texas")
    assert name == "energy"
    assert steps[4].input is not None
    show_args = steps[4].input(type("S", (), {"handle": "s1"})())  # type: ignore[arg-type]
    assert show_args["energy"] == {"kinds": ["solar"], "min_mw": 50, "built_after": 2020}
    assert scripted.pick("new solar farms in Rhode Island since 2018")[0] == "since_year"  # unchanged


async def test_energy_job_end_to_end_on_the_worker_path() -> None:
    """The worker's v2 path on fakes (scripted model, fake search, fake energy data): a change search since 2020 in
    Texas, checked, then show with an energy filter; the step stores the selection the API reads."""
    import functools
    from typing import Any

    import fakeredis

    from earthgrep import jobs
    from earthgrep.chats import InMemoryChatStore, utcnow
    from earthgrep_agents.settings import AgentSettings
    from earthgrep_agents.v2 import job as v2job
    from earthgrep_agents.v2.loop import run_message
    from earthgrep_agents.v2.meter import Ledger
    from earthgrep_agents.v2.registry import default_registry

    r, store = fakeredis.FakeAsyncRedis(), InMemoryChatStore()
    s = AgentSettings(_env_file=None, fakes=True, AGENT_HARNESS="v2")
    ctx: dict[str, Any] = {"redis": r, "ledger": Ledger(None)}
    await v2job.startup_v2(ctx, s)
    ctx["chats"] = store
    text = "solar farms over 5 MW built after 2020 in Texas"
    await jobs.create_job(r, job_id="j1", session_id="s", conversation_id="c", client_msg_id="m", text=text,
                          user_id="u1")  # fmt: skip
    chat = await store.create_chat("u1")
    now = utcnow()
    await store.add_message(Message(id=new_id(), chat_id=chat.id, role="user", text=text, job_id="j1",
                                    created_at=now - timedelta(seconds=1)))  # fmt: skip
    await store.add_message(Message(id=new_id(), chat_id=chat.id, role="agent", job_id="j1",
                                    status=MessageStatus.queued, created_at=now))  # fmt: skip
    ctx["v2_loop"] = functools.partial(run_message, registry=default_registry())
    out = await v2job.run_job_v2(ctx, "j1", await jobs.get_meta(r, "j1"), s)
    assert out.startswith("done")
    msg = await store.message_for_job("j1")
    assert msg is not None
    assert msg.kind is FinalKind.results, msg.text
    steps = [x for x in await store.steps_for_message(msg.id) if x.kind is StepKind.tool_call]
    assert [x.name for x in steps] == ["set_scope", "find_examples", "search", "check", "show"]
    show = steps[-1]
    assert show.input["energy"] == {"kinds": ["solar"], "min_mw": 5.0, "built_after": 2020, "include_estimates": True}
    assert show.output is not None
    assert "energy_place_ids" in show.output  # stored for the API, exports and replay
    assert show.output["energy"]["estimated"] > 0  # fake data: footprint estimates; the change round gives the years
    assert show.output["shown"] == len(show.output["energy_place_ids"])
    assert "matched a plant in the EIA registry" in (msg.text or "")
    types = [e["type"] for e in await jobs.get_events(r, "j1")]
    for t in ("round", "show", "final"):
        assert t in types
