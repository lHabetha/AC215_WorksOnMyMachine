"""The search tool (P36 initial half, refine hook): rounds, results, kept labels, G2/G4 refusals."""

from datetime import UTC, datetime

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
from earthgrep_agents.v2.tools.search import RoundScan, SearchTool, initial_scan, plan_fingerprint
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
