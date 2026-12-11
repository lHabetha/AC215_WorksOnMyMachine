"""The search tool (P36 initial half, refine hook): rounds, results, kept labels, G2/G4 refusals."""

from datetime import UTC, datetime
from typing import Any

from earthgrep.agent_schemas import (
    CheckLabel,
    EventType,
    Gate,
    Label,
    LabelSource,
    LrInfo,
    Place,
    Scope,
    Search,
    SearchType,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep.search_v2 import ScanRule, SearchV2Request, SearchV2Response
from earthgrep_agents.backends import SearchError
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import FakeSearch, ListSink, make_context
from earthgrep_agents.v2.schemas import SearchIn, SearchOut
from earthgrep_agents.v2.tools.search import RoundScan, SearchTool, change_rank, initial_scan, plan_fingerprint
from earthgrep_agents.v2.tools.testing import seed_search


def _out(res: object) -> SearchOut:
    out = res.output  # type: ignore[attr-defined]
    assert isinstance(out, SearchOut)
    return out


async def test_initial_round_saves_round_results_and_event() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = _out(res)
    assert out.status is ToolStatus.ok
    assert (out.round, out.type, out.results) == (1, SearchType.initial, 100)
    assert out.top[0].ref == "r1.1"
    assert len(out.top) == 10
    assert out.changed is None
    assert res.search_id == s.id
    req = ctx.search.calls[-1][1]  # type: ignore[attr-defined]
    assert isinstance(req, SearchV2Request)
    assert req.scan_rule is ScanRule.base
    assert req.return_cells
    assert req.layer == "l40-2025"
    (rnd,) = await ctx.store.list_rounds(s.id)
    assert rnd.fingerprint == await plan_fingerprint(ctx.store, s.id, SearchType.initial)
    assert len(rnd.direction) == 64
    assert len(rnd.example_ids) == 8
    assert len(await ctx.store.results_for_round(rnd.id)) == 100
    assert (await ctx.store.get_search(s.id)).rounds == 1  # type: ignore[union-attr]
    assert isinstance(ctx.events, ListSink)
    (ev,) = ctx.events.of(EventType.round)
    assert ev.n == 1  # type: ignore[attr-defined]
    assert len(ev.results) == 100  # type: ignore[attr-defined]


async def test_g2_needs_three_accepted_examples() -> None:
    ctx = await make_context()
    await seed_search(ctx, examples=2, rejected=3)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G2
    assert out.round is None


async def test_g4_refuses_an_identical_round_and_g1_without_scope() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    tool = SearchTool()
    await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G4
    assert "round 1" in out.warnings[0]
    await seed_search(ctx, possible=False)
    assert _out(await tool.run(ctx, SearchIn(search_id="s2", type=SearchType.initial))).gate is Gate.G1


async def _label_round(ctx: ToolContext, s: Search, n: int, label: CheckLabel) -> list[Place]:
    rnd = (await ctx.store.list_rounds(s.id))[n - 1]
    ids = [r.place_id for r in await ctx.store.results_for_round(rnd.id)][: n * 10]
    places = await ctx.store.get_places(s.id, ids)
    await ctx.store.add_labels([
        Label(
            id=new_id(), search_id=s.id, place_id=p.id, label=label, score=label.score, source=LabelSource.haiku,
            lon=p.lon, lat=p.lat, round_id=rnd.id, created_at=datetime.now(UTC),
        )
        for p in places
    ])  # fmt: skip
    return places


async def test_a_place_checked_before_keeps_its_id_and_label() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    tool = SearchTool()
    await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    labelled = await _label_round(ctx, s, 1, CheckLabel.likely_yes)
    await ctx.store.update_search(s.id, potential_results=120)  # the user asked for more: a new round
    out = _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok
    assert out.results == 120
    assert out.already_labelled == 10
    assert out.top[0].tier is Tier.likely_yes
    assert out.changed == "Changed since round 1: 120 potential results instead of 100"
    r2 = (await ctx.store.list_rounds(s.id))[1]
    ids = {r.place_id for r in await ctx.store.results_for_round(r2.id)}
    assert {p.id for p in labelled} <= ids
    assert len(await ctx.store.get_places(s.id)) == 9 + 120  # examples + places (round 2 reused round 1's)


async def _fake_refine(
    ctx: ToolContext, search: Search, scope: Scope, examples: list[Place], labels: list[Label]
) -> RoundScan:
    scan = await initial_scan(ctx, search, scope, examples, labels)
    lr = LrInfo(gamma=1.0, c=1.0, positives=8, negatives=0, background=2000, thin_negatives=True)
    return RoundScan([*scan.direction, -0.5], scan.sites[::-1], scan.stats, lr, len(labels), ["labels are thin"])


async def test_refine_hook_and_switches() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.error  # agent 4 registers refine
    tool = SearchTool({SearchType.refine: _fake_refine})
    await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.ok
    assert out.warnings == ["labels are thin"]
    assert out.changed == "Changed since round 1: LR on 9 labels (was initial)"
    assert ctx.refine_rounds == 1
    assert out.budget.refine_rounds_left == 2
    r2 = (await ctx.store.list_rounds(s.id))[1]
    assert len(r2.direction) == 65
    assert r2.lr is not None
    # same labels again: refused; one new label makes it a new round
    assert _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.refine))).gate is Gate.G4
    await _label_round(ctx, s, 2, CheckLabel.sure_no)
    assert _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.refine))).round == 3
    ctx.settings = AgentSettings(_env_file=None, AGENT_LR=False)  # type: ignore[call-arg]
    assert _out(await tool.run(ctx, SearchIn(search_id="s1", type=SearchType.refine))).status is ToolStatus.error


class _Down(FakeSearch):
    async def search(self, req: SearchV2Request) -> SearchV2Response:
        raise SearchError("search service answered 501: not built", 501)


async def test_search_service_errors_and_missing_vectors() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    ctx.search = _Down()
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.error
    assert "501" in out.warnings[0]

    class _NoVectors(FakeSearch):
        async def vector_cells(self, req: object) -> dict:  # type: ignore[override]
            return {"items": [{"id": "x", "valid": False, "vector": None}]}

    ctx.search = _NoVectors()
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.error
    assert "vectors" in out.warnings[0]


# ---- older years and change (set_scope kind older_year / change) ----------------------------------------------------


async def test_older_year_round_reads_that_years_layer() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="older_year", year=2019)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok
    calls = ctx.search.calls  # type: ignore[attr-defined]
    assert {c[1].layer for c in calls if c[0] == "vectors"} == {"l40-2019", "l40-2025"}
    (req,) = [c[1] for c in calls if c[0] == "search"]
    assert req.layer == "l40-2019"
    (rnd,) = await ctx.store.list_rounds(s.id)
    assert (rnd.year, rnd.year_from, rnd.change) == (2019, None, None)
    assert isinstance(ctx.events, ListSink)
    assert ctx.events.of(EventType.round)[0].year == 2019  # type: ignore[attr-defined]
    # refine is not available on older years yet
    out = _out(
        await SearchTool({SearchType.refine: initial_scan}).run(ctx, SearchIn(search_id="s1", type=SearchType.refine))
    )
    assert out.status is ToolStatus.error


class ChangedLater(FakeSearch):
    """The first `n` examples (by place id order of the request) look different before 2025: built after then."""

    def __init__(self, new: set[str]) -> None:
        super().__init__()
        self.new = new

    async def vector_cells(self, req):  # type: ignore[no-untyped-def]
        out = await super().vector_cells(req)
        if req.layer != "l40-2025":
            for it in out["items"]:
                if str(it["id"]).split("#")[0] in self.new:
                    it["vector"] = [-x for x in it["vector"]]
        return out


async def test_change_round_keeps_examples_that_existed_and_calls_the_change_store() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    places = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    new = {str(places[0].id), str(places[1].id)}
    ctx.search = ChangedLater(new)  # type: ignore[assignment]
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok, out.warnings
    assert any("2 of 8 examples" in w for w in out.warnings)
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"]
    assert (req.layer_from, req.layer_to, req.direction) == ("l40-2018", "l40-2025", "gained")
    assert -1 <= req.line_from <= 1
    assert -1 <= req.line_to <= 1
    assert not req.conditions
    assert req.rank == "thing"  # AGENT_CHANGE_RANK "auto": gained places by their later-year score
    (rnd,) = await ctx.store.list_rounds(s.id)
    assert (rnd.year_from, rnd.year) == (2018, 2025)
    assert rnd.change is not None
    assert rnd.change.direction == "gained"
    assert rnd.change.examples_dropped == 2
    assert len(rnd.example_ids) == 6
    results = await ctx.store.results_for_round(rnd.id)
    assert results[0].score == 0.5  # the change, not a similarity
    ev = ctx.events.of(EventType.round)[0]  # type: ignore[union-attr]
    assert (ev.year_from, ev.year, ev.direction) == (2018, 2025, "gained")  # type: ignore[attr-defined]


async def test_change_round_needs_three_examples_that_existed() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, examples=4, time_kind="change", year_from=2018, year=2025, direction="lost")
    ctx.search = ChangedLater({str(p.id) for p in await ctx.store.get_places(s.id)})  # type: ignore[assignment]
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G2


async def test_change_round_with_a_was_concept() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Farmland")  # s1: the earlier concept
    await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2018, year=2024, direction="gained")
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was="s1")))
    assert out.status is ToolStatus.ok, out.warnings
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    (cond,) = req.conditions
    assert cond.layer == "from"
    assert cond.min is not None
    # a was concept on a one-year search is an error, so is naming itself
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial, was="s2")))
    assert bad.status is ToolStatus.error
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was="s2")))
    assert bad.status is ToolStatus.error


async def test_polygon_change_scope_sends_the_mask() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2019, year=2025, direction="gained")
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    west = {"type": "Polygon", "coordinates": [[[-74, 41], [-71.8, 41], [-71.8, 43], [-74, 43], [-74, 41]]]}
    poly = scope.model_copy(update={"id": new_id(), "kind": "polygon", "polygon": west})  # type: ignore[union-attr]
    await ctx.store.add_scope(poly)
    await ctx.store.update_search(s.id, scope_id=poly.id)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    assert req.scope_id is not None
    assert req.k_sites == 100


async def test_find_examples_counts_examples_that_existed() -> None:
    from earthgrep_agents.v2.tools.find_examples import FindExamplesTool

    ctx = await make_context()
    s = await seed_search(ctx, time_kind="older_year", year=2019)
    accepted = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    ctx.search = ChangedLater({str(accepted[0].id)})  # type: ignore[assignment]
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    warnings: list[str] = []
    kept, both = await FindExamplesTool()._existed(ctx, scope, accepted, warnings)  # type: ignore[arg-type]
    assert kept is not None
    assert both is None  # one year: nothing to count over two
    assert len(kept) == len(accepted) - 1
    assert any("already existed in 2019" in w for w in warnings)
    newest = scope.model_copy(update={"time_kind": "newest", "year": 2025})  # type: ignore[union-attr]
    assert await FindExamplesTool()._existed(ctx, newest, accepted, []) == (None, None)


async def test_find_examples_counts_a_change_search_by_the_year_the_thing_must_be_in() -> None:
    """A thing that hardly existed in the earlier year still has usable examples: the search can run new_thing."""
    from earthgrep_agents.v2.tools.find_examples import FindExamplesTool

    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2017, year=2025, direction="gained")
    accepted = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    ctx.search = ChangedLater({str(p.id) for p in accepted[:7]})  # type: ignore[assignment]  # 7 of 8 built later
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    warnings: list[str] = []
    usable, both = await FindExamplesTool()._existed(ctx, scope, accepted, warnings)  # type: ignore[arg-type]
    assert usable is not None
    assert (len(usable), both) == (8, 1)
    assert any("1 were the thing in 2017, 8 in 2025 and 1 in both" in w for w in warnings)
    lost = scope.model_copy(update={"direction": "lost"})  # type: ignore[union-attr]
    usable, both = await FindExamplesTool()._existed(ctx, lost, accepted, [])
    assert usable is not None
    assert (len(usable), both) == (1, 1)  # a lost thing must be there in the earlier year


# ---- change methods (SearchIn.method, rank) -------------------------------------------------------------------------


async def _change_search(new: int, **time: Any) -> tuple[ToolContext, Search]:
    """A gained change search 2017 -> 2025 with 8 accepted examples, the first `new` of them built after 2017."""
    ctx = await make_context()
    years = {"time_kind": "change", "year_from": 2017, "year": 2025, "direction": "gained"} | time
    s = await seed_search(ctx, **years)
    places = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    ctx.search = ChangedLater({str(p.id) for p in places[:new]})  # type: ignore[assignment]
    return ctx, s


def _change_req(ctx: ToolContext) -> Any:
    return [c[1] for c in ctx.search.calls if c[0] == "change"][-1]  # type: ignore[attr-defined]


async def test_auto_runs_new_thing_when_too_few_examples_stood_in_both_years() -> None:
    """The floating-solar case: the thing hardly existed in the earlier year. No refusal: the later year's examples
    and line are used, and the output says so."""
    ctx, s = await _change_search(new=7)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok, out.warnings
    assert (out.method, out.examples_used, out.examples_both_years) == ("new_thing", 8, 1)
    assert any("ran method new_thing on the 8" in w for w in out.warnings)
    req = _change_req(ctx)
    assert req.line_from == req.line_to  # the 2025 line in both years
    (rnd,) = await ctx.store.list_rounds(s.id)
    assert rnd.change is not None
    assert (rnd.change.method, rnd.change.examples_both, rnd.change.examples_dropped) == ("new_thing", 1, 0)
    assert len(rnd.example_ids) == 8


async def test_auto_keeps_same_thing_when_three_examples_stood_in_both_years() -> None:
    ctx, _ = await _change_search(new=5)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert (out.status, out.method, out.examples_used) == (ToolStatus.ok, "same_thing", 3)
    assert any("method new_thing would use 8" in w for w in out.warnings)
    # the agent may name the other method: a new round on all eight examples
    named = SearchIn(search_id="s1", type=SearchType.initial, method="new_thing")
    out = _out(await SearchTool().run(ctx, named))
    assert (out.status, out.method, out.examples_used, out.round) == (ToolStatus.ok, "new_thing", 8, 2)
    assert _out(await SearchTool().run(ctx, named)).gate is Gate.G4  # the same method again is the same round


async def test_a_named_method_is_never_swapped() -> None:
    ctx, _ = await _change_search(new=7)
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial, method="same_thing")))
    assert (out.status, out.gate) == (ToolStatus.refused, Gate.G2)
    assert "new_thing" in out.next
    # a lost thing must be there in the earlier year: no method runs on examples that all came later
    ctx, _ = await _change_search(new=8, direction="lost")
    for method in ("auto", "new_thing"):
        out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial, method=method)))
        assert (out.status, out.gate) == (ToolStatus.refused, Gate.G2), method


async def test_a_then_b_tests_the_thing_in_one_year_and_was_in_the_other() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Lakes")  # s1: what the places were
    s = await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2017, year=2025, direction="gained")
    places = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    ctx.search = ChangedLater({str(p.id) for p in places})  # type: ignore[assignment]  # none stood there in 2017
    out = _out(
        await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, method="a_then_b", was="s1"))
    )
    assert out.status is ToolStatus.ok, out.warnings
    assert (out.method, out.examples_used) == ("a_then_b", 8)
    req = _change_req(ctx)
    assert req.line_from == 1.0  # no test on the thing in 2017 ...
    assert req.line_to < 1.0
    (cond,) = req.conditions  # ... only "was a lake then"
    assert (cond.layer, cond.max) == ("from", None)
    assert cond.min is not None
    # without `was`, or with `was` in the thing's own year, there is no A
    for bad in (
        SearchIn(search_id="s2", type=SearchType.initial, method="a_then_b"),
        SearchIn(search_id="s2", type=SearchType.initial, method="a_then_b", was="s1", was_year="later"),
    ):
        out = _out(await SearchTool().run(ctx, bad))
        assert out.status is ToolStatus.error
        assert "was" in out.next


async def test_a_then_b_on_a_lost_search_keeps_the_earlier_line() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Housing")  # s1: what the places became
    await seed_search(ctx, title="Forest", time_kind="change", year_from=2018, year=2024, direction="lost")
    inp = SearchIn(search_id="s2", type=SearchType.initial, method="a_then_b", was="s1", was_year="later")
    out = _out(await SearchTool().run(ctx, inp))
    assert out.status is ToolStatus.ok, out.warnings
    req = _change_req(ctx)
    assert (req.direction, req.line_to) == ("lost", 1.0)
    assert req.line_from < 1.0
    assert req.conditions[0].layer == "to"


async def test_rank_is_the_agents_choice_and_makes_a_new_round() -> None:
    from earthgrep_agents.v2.gates import G4

    ctx, s = await _change_search(new=0)
    assert _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))).rank == "thing"
    by_change = SearchIn(search_id="s1", type=SearchType.initial, rank="change")
    assert await G4()(ctx, "search", by_change) is None
    out = _out(await SearchTool().run(ctx, by_change))
    assert (out.status, out.rank, out.round) == (ToolStatus.ok, "change", 2)
    assert _change_req(ctx).rank == "change"
    assert await G4()(ctx, "search", by_change) is not None
    rounds = await ctx.store.list_rounds(s.id)
    assert [r.change.rank for r in rounds if r.change] == ["thing", "change"]


async def test_method_and_rank_are_for_change_searches() -> None:
    ctx = await make_context()
    await seed_search(ctx)
    for inp in (
        SearchIn(search_id="s1", type=SearchType.initial, method="new_thing"),
        SearchIn(search_id="s1", type=SearchType.initial, rank="change"),
    ):
        assert _out(await SearchTool().run(ctx, inp)).status is ToolStatus.error


async def test_a_change_round_with_few_places_names_the_other_ways() -> None:
    ctx, _ = await _change_search(new=0)
    real = ctx.search.change  # type: ignore[attr-defined]

    async def few(req: Any) -> Any:
        resp = await real(req)
        return resp.model_copy(update={"sites": resp.sites[:4]})

    ctx.search.change = few  # type: ignore[method-assign]  # ty: ignore[invalid-assignment]
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.results == 4
    assert "another method" in out.next


async def test_g4_sees_a_new_was_concept() -> None:
    from earthgrep_agents.v2.gates import G4

    ctx = await make_context()
    await seed_search(ctx, title="Farmland", time_kind="change", year_from=2018, year=2024, direction="gained")
    await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2018, year=2024, direction="gained")
    tool = SearchTool()
    assert _out(await tool.run(ctx, SearchIn(search_id="s2", type=SearchType.initial))).status is ToolStatus.ok
    with_was = SearchIn(search_id="s2", type=SearchType.initial, was="s1")
    assert await G4()(ctx, "search", with_was) is None  # a new concept is a new round
    assert _out(await tool.run(ctx, with_was)).status is ToolStatus.ok
    assert await G4()(ctx, "search", with_was) is not None  # the same again is refused
    later = SearchIn(search_id="s2", type=SearchType.initial, was="s1", was_year="later")
    assert await G4()(ctx, "search", later) is None
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"][-1:]  # type: ignore[attr-defined]
    assert req.conditions[0].layer == "from"
    assert _out(await tool.run(ctx, later)).status is ToolStatus.ok
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"][-1:]  # type: ignore[attr-defined]
    assert req.conditions[0].layer == "to"


async def test_refused_years_are_not_saved() -> None:
    from earthgrep.agent_schemas import ConceptCard, Resolution
    from earthgrep_agents.v2.schemas import SetScopeIn
    from earthgrep_agents.v2.tools.set_scope import SetScopeTool

    ctx = await make_context()
    card = ConceptCard(label="Golf course", features=["fairways", "greens"], look_alikes=["park"])
    inp = SetScopeIn(
        search_id="new", title="Golf", user_words="golf in 2014", regions=["Massachusetts"],
        resolution_m=Resolution.m40, concept_card=card, visible=True, visible_reason="big",
        kind="older_year", year=2014,
    )  # fmt: skip
    res = await SetScopeTool().run(ctx, inp)
    s = await ctx.store.get_search(res.search_id)  # type: ignore[arg-type]
    assert (s.time_kind, s.year) == ("newest", 2025)  # type: ignore[union-attr]


async def test_a_label_of_another_year_is_checked_again() -> None:
    """A place labelled on 2025 photos has no label in a 2019 round: check checks it again, on 2019 photos."""
    from earthgrep.agent_schemas import CheckLabel, Label, LabelSource
    from earthgrep_agents.v2.schemas import CheckIn
    from earthgrep_agents.v2.tools.check import CheckTool

    ctx = await make_context()
    s = await seed_search(ctx, time_kind="older_year", year=2019)
    assert _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))).status is ToolStatus.ok
    (rnd,) = await ctx.store.list_rounds(s.id)
    first = min(await ctx.store.results_for_round(rnd.id), key=lambda r: r.rank)
    p = next(x for x in await ctx.store.get_places(s.id) if x.id == first.place_id)
    old = Label(
        id=new_id(), search_id=s.id, place_id=p.id, label=CheckLabel.sure_yes, score=1.0, source=LabelSource.haiku,
        lon=p.lon, lat=p.lat, year=2025, created_at=datetime.now(UTC),
    )  # fmt: skip
    await ctx.store.add_labels([old])
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1", target="results"))).output
    assert out.kept_labels == 0  # type: ignore[union-attr]
    years = {lab.year for lab in await ctx.store.labels_for_search(s.id) if lab.place_id == p.id}
    assert years == {2025, 2019}
    again = (await CheckTool().run(ctx, CheckIn(search_id="s1", target="results"))).output
    assert again.checked == 0  # type: ignore[union-attr]  # the 2019 labels now count


async def test_a_polygon_change_scope_over_many_regions_sends_one() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2019, year=2025, direction="gained")
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    box = {"type": "Polygon", "coordinates": [[[-74, 41], [-71.8, 41], [-71.8, 43], [-74, 43], [-74, 41]]]}
    many = [f"US-X{i}" for i in range(80)]
    poly = scope.model_copy(update={"id": new_id(), "kind": "polygon", "polygon": box, "regions": many})  # type: ignore[union-attr]
    await ctx.store.add_scope(poly)
    await ctx.store.update_search(s.id, scope_id=poly.id)
    _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    reqs = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    assert reqs
    assert reqs[0].scope_id is not None
    assert len(reqs[0].regions) == 1


async def test_a_change_round_to_the_newest_year_counts_its_own_labels() -> None:
    """Regression (dev, 5 Nov): labels of a 2018 -> 2025 round were stored with year 2025 and looked up as the newest
    year (None): check reported found 0 and the round's tiers stayed unchecked."""
    from earthgrep_agents.v2.schemas import CheckIn
    from earthgrep_agents.v2.tools.check import CheckTool

    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    assert _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))).status is ToolStatus.ok
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1", target="results"))).output
    assert out.checked > 0  # type: ignore[union-attr]
    assert out.found > 0  # type: ignore[union-attr]
    assert sum(out.tier_counts.values()) == out.checked  # type: ignore[union-attr]
    assert "unchecked" not in {t.value for t in out.tier_counts}  # type: ignore[union-attr]
    again = (await CheckTool().run(ctx, CheckIn(search_id="s1", target="results"))).output
    assert again.checked == 0  # type: ignore[union-attr]
    assert again.kept_labels == out.checked  # type: ignore[union-attr]
    del s


async def test_change_round_sends_the_configured_ranking() -> None:
    ctx = await make_context(settings=AgentSettings(_env_file=None, AGENT_CHANGE_RANK="thing"))
    await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial)))
    assert out.status is ToolStatus.ok, out.warnings
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"]
    assert req.rank == "thing"


def test_change_rank_auto_ranks_gained_by_the_thing_and_lost_by_the_change() -> None:
    assert change_rank("auto", "gained") == "thing"
    assert change_rank("auto", "lost") == "change"
    assert change_rank("change", "gained") == "change"
    assert change_rank("thing", "lost") == "thing"


async def test_change_round_with_was_not_sends_a_max_condition() -> None:
    from earthgrep_agents.v2.gates import G4

    ctx = await make_context()
    await seed_search(ctx, title="Farmland")  # s1: was
    await seed_search(ctx, title="Forest")  # s2: was_not
    await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2018, year=2024, direction="gained")
    inp = SearchIn(search_id="s3", type=SearchType.initial, was="s1", was_not=["s2"])
    assert await G4()(ctx, "search", inp) is None
    out = _out(await SearchTool().run(ctx, inp))
    assert out.status is ToolStatus.ok, out.warnings
    (req,) = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    was, not_ = req.conditions
    assert (was.layer, not_.layer) == ("from", "from")
    assert was.min is not None
    assert not_.max is not None
    assert not_.min is None
    (rnd,) = await ctx.store.list_rounds((await ctx.store.list_searches(ctx.chat_id))[2].id)
    assert rnd.change is not None
    assert rnd.change.was_not == ["s2"]
    assert len(rnd.change.was_not_max) == 1
    assert not rnd.change.was_not_dropped
    assert await G4()(ctx, "search", inp) is not None  # the same again is refused
    # without was_not it is a different round
    assert await G4()(ctx, "search", SearchIn(search_id="s3", type=SearchType.initial, was="s1")) is None


async def test_was_not_is_dropped_when_it_empties_the_map() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Forest")  # s1: was_not
    await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2018, year=2024, direction="gained")
    real = ctx.search.change  # type: ignore[attr-defined]

    async def few_with_conditions(req: Any) -> Any:
        resp = await real(req)
        return resp.model_copy(update={"sites": resp.sites[:10]}) if req.conditions else resp

    ctx.search.change = few_with_conditions  # type: ignore[method-assign]  # ty: ignore[invalid-assignment]
    out = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was_not=["s1"])))
    assert out.status is ToolStatus.ok
    assert out.results > 10
    assert any("ran without it" in w for w in out.warnings)
    (rnd,) = await ctx.store.list_rounds((await ctx.store.list_searches(ctx.chat_id))[1].id)
    assert rnd.change is not None
    assert rnd.change.was_not_dropped


async def test_was_not_refusals() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Forest")  # s1, a one-year search
    await seed_search(ctx, title="Solar farms", time_kind="change", year_from=2018, year=2024, direction="gained")
    await seed_search(ctx, title="Few", examples=2)  # s3: too few examples
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial, was_not=["s2"])))
    assert bad.status is ToolStatus.error  # not a change search
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was_not=["s2"])))
    assert bad.status is ToolStatus.error  # itself
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was="s1", was_not=["s1"])))
    assert bad.status is ToolStatus.error  # the same as was
    bad = _out(await SearchTool().run(ctx, SearchIn(search_id="s2", type=SearchType.initial, was_not=["s3"])))
    assert bad.status is ToolStatus.refused


async def test_a_round_over_slower_storage_says_how_much_it_read() -> None:
    """Hot/cold tiers: the search box's s3_bytes (an extra stats field) shows in the output and the summary."""

    class ColdSearch(FakeSearch):
        async def search(self, req: SearchV2Request) -> SearchV2Response:
            resp = await super().search(req)
            return SearchV2Response(sites=resp.sites, stats=resp.stats.model_copy(update={"s3_bytes": 447_414_272}))

    ctx = await make_context()
    ctx.search = ColdSearch()
    await seed_search(ctx)
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert _out(res).slow_storage_mb == 447.4
    assert res.summary.endswith("(447 MB from slower storage)")

    ctx = await make_context()  # the default area: nothing read from S3, nothing said
    await seed_search(ctx)
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert _out(res).slow_storage_mb is None
    assert "slower storage" not in res.summary


# ---- AGENT_REUSE_VECTORS: the examples' vectors read once per message --------------------------------------------


async def _examples_then_two_rounds(reuse: bool) -> tuple[list[Any], list[Any]]:
    """find_examples' existed test, then two change rounds (the second by rank, so G4 lets it run), as in one message.
    Returns the /v1/vectors requests sent and the change requests."""
    from earthgrep_agents.v2.tools.find_examples import FindExamplesTool

    ctx = await make_context(settings=AgentSettings(_env_file=None, reuse_vectors=reuse))
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    accepted = [p for p in await ctx.store.get_places(s.id) if p.accepted]
    ctx.search = ChangedLater({str(accepted[0].id), str(accepted[1].id)})  # type: ignore[assignment]
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    await FindExamplesTool()._existed(ctx, scope, accepted, [])  # type: ignore[arg-type]
    for inp in (SearchIn(search_id="s1", type=SearchType.initial), SearchIn(search_id="s1", type=SearchType.initial,
                                                                            rank="change")):  # fmt: skip
        out = _out(await SearchTool().run(ctx, inp))
        assert out.status is ToolStatus.ok, out.warnings
    calls = ctx.search.calls  # type: ignore[attr-defined]
    return [c[1] for c in calls if c[0] == "vectors"], [c[1] for c in calls if c[0] == "change"]


async def test_reuse_vectors_reads_each_example_request_once_per_message() -> None:
    off_vectors, off_change = await _examples_then_two_rounds(reuse=False)
    on_vectors, on_change = await _examples_then_two_rounds(reuse=True)
    # off: find_examples 2 (means 2018, 2025), then per round existed_in 2 (the same) + change_lines 2 (cells)
    assert len(off_vectors) == 2 + 2 * (2 + 2)
    # on: the means once (find_examples), the cells once (round 1); round 2 sends nothing to /v1/vectors
    assert len(on_vectors) == 4
    assert {(r.layer, r.cell_vectors) for r in on_vectors} == {(f"l40-{y}", c) for y in (2018, 2025) for c in (0, 1)}
    # round 2 (from kept answers when on) asks the change store exactly what round 1 asked, except the rank
    for change in (off_change, on_change):
        assert [(r.vector, r.line_from, r.line_to) for r in change[1:]] == [
            (change[0].vector, change[0].line_from, change[0].line_to)
        ]
        assert [r.rank for r in change] == ["thing", "change"]


async def test_vectors_key_ignores_order_and_the_cache_is_per_message() -> None:
    from earthgrep.search_v2 import VectorsCellsRequest
    from earthgrep_agents.v2.tools.common import vectors, vectors_key

    a, b = {"id": "a", "lon": -71.0, "lat": 42.0}, {"id": "b", "lon": -71.1, "lat": 42.1}
    req = VectorsCellsRequest(points=[a, b], layer="l40-2018", return_cells=False)
    assert vectors_key(req) == vectors_key(req.model_copy(update={"points": [b, a]}))
    assert vectors_key(req) != vectors_key(req.model_copy(update={"layer": "l40-2025"}))
    assert vectors_key(req) != vectors_key(req.model_copy(update={"cell_vectors": True}))
    settings = AgentSettings(_env_file=None, reuse_vectors=True)
    one, two = await make_context(settings=settings), await make_context(settings=settings)
    for ctx in (one, one, two):
        await vectors(ctx, req)
    assert [len(c.search.calls) for c in (one, two)] == [1, 1]  # type: ignore[attr-defined]
