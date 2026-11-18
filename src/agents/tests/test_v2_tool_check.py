"""check (P33) on fakes: targets, kept labels, recheck and bias, diagnosis rules, round event, examples."""

from datetime import UTC, datetime

import pytest

from earthgrep.agent_schemas import (
    CheckBias,
    CheckLabel,
    Diagnosis,
    EventType,
    Label,
    LabelSource,
    SearchType,
    Seen,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import CheckIn, SearchIn
from earthgrep_agents.v2.tools.check import CheckTool, bands, diagnose
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search


async def _searched():
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    return ctx, s


async def test_checks_every_result_and_reports():
    ctx, s = await _searched()
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1"))).output
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    results = await ctx.store.results_for_round(rnd.id)
    assert out.status is ToolStatus.ok
    assert out.round == 1
    assert out.checked == len(results) == 100
    assert out.kept_labels == 0
    assert sum(out.tier_counts.values()) == 100
    assert out.found == out.tier_counts.get(Tier.sure_yes, 0) + out.tier_counts.get(Tier.likely_yes, 0)
    assert out.expected == 50
    assert out.diagnosis is not None
    assert out.bands[0].ranks == "1-10"
    assert "refine" in out.next
    assert (await ctx.store.list_rounds(s.id))[-1].diagnosis is out.diagnosis
    assert len(ctx.events.of(EventType.check_result)) == 100
    rd = ctx.events.of(EventType.round)[-1]
    assert sum(rd.tier_counts.values()) == 100
    labs = latest_labels(await ctx.store.labels_for_search(s.id))
    assert all(labs[r.place_id].round_id == rnd.id for r in results)


async def test_labels_are_kept_unless_recheck_or_new_bias():
    ctx, _ = await _searched()
    tool = CheckTool()
    await tool.run(ctx, CheckIn(search_id="s1"))
    again = (await tool.run(ctx, CheckIn(search_id="s1"))).output
    assert (again.checked, again.kept_labels) == (0, 100)
    strict = (await tool.run(ctx, CheckIn(search_id="s1", bias=CheckBias.strict))).output
    assert strict.checked == 100
    assert ctx.checker.requests[-1].bias is CheckBias.strict
    assert all(it.result for it in ctx.checker.requests[-1].items)  # Haiku is told the box is a search result
    same = (await tool.run(ctx, CheckIn(search_id="s1", bias=CheckBias.strict))).output
    assert same.checked == 0
    forced = (await tool.run(ctx, CheckIn(search_id="s1", recheck=True, features=["flags on greens"]))).output
    assert forced.checked == 100
    assert ctx.checker.requests[-1].card.features == ["flags on greens"]


async def test_places_and_examples_targets():
    ctx, s = await _searched()
    tool = CheckTool()
    out = (await tool.run(ctx, CheckIn(search_id="s1", target="places", places=["r1.3", "e2"], recheck=True))).output
    assert out.checked == 2
    assert out.round is None
    bad = (await tool.run(ctx, CheckIn(search_id="s1", target="places", places=["r9.1"]))).output
    assert bad.status is ToolStatus.error
    ex = (await tool.run(ctx, CheckIn(search_id="s1", target="examples", recheck=True))).output
    assert ex.checked == 9
    labs = latest_labels(await ctx.store.labels_for_search(s.id))
    for p in await ctx.store.get_places(s.id):
        if p.origin.value == "example":
            assert p.accepted == (labs[p.id].label in (CheckLabel.sure_yes, CheckLabel.likely_yes))
    assert "initial" in ex.next


async def test_refusals_and_errors():
    ctx = await make_context()
    await seed_search(ctx)
    tool = CheckTool()
    assert (await tool.run(ctx, CheckIn(search_id="s1"))).output.status is ToolStatus.refused  # no round yet
    out = (await tool.run(ctx, CheckIn(search_id="s1", bias=CheckBias.exclude))).output
    assert out.status is ToolStatus.error
    assert out.budget is not None


def _lab(label, instead=None, capped=False, seen=Seen.clear):
    return Label(
        id=new_id(), search_id=new_id(), place_id=new_id(), label=label, score=label.score,
        cap_reason="coarse" if capped else None, source=LabelSource.haiku, instead=instead, seen=seen,
        lon=0.0, lat=0.0, created_at=datetime.now(UTC),
    )  # fmt: skip


Y, L, U, N, NN = (CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no,
                  CheckLabel.sure_no)  # fmt: skip


def _ranked(labels):
    return [(i, lab) for i, lab in enumerate(labels, 1)]


@pytest.mark.parametrize(
    ("labels", "expected", "want"),
    [
        ([_lab(Y)] * 40 + [_lab(U)] * 60, 40, Diagnosis.on_target),
        ([_lab(Y)] * 10 + [_lab(U)] * 90, 50, Diagnosis.ranking),
        ([_lab(N)] * 18 + [_lab(Y)] * 2 + [_lab(U)] * 80, 10, Diagnosis.wrong_examples),
        ([_lab(Y)] * 10 + [_lab(NN, "cemetery")] * 8 + [_lab(N, "park")] * 2 + [_lab(U)] * 80, 50,
         Diagnosis.look_alike),
        ([_lab(Y)] * 60 + [_lab(U)] * 40, 20, Diagnosis.more_than_expected),
        ([_lab(L, capped=True)] * 50 + [_lab(U, seen=Seen.not_visible)] * 50, 30, Diagnosis.imagery),
        ([_lab(Y)] * 8 + [None] * 2 + [_lab(U)] * 10, None, Diagnosis.on_target),
    ],
)  # fmt: skip
def test_diagnose(labels, expected, want):
    got, instead = diagnose(_ranked(labels), expected)
    assert got is want
    if want is Diagnosis.look_alike:
        assert instead[0].what == "cemetery"
        assert instead[0].count == 8


def test_bands():
    b = bands(_ranked([_lab(Y)] * 10 + [_lab(N)] * 10 + [None] * 5))
    assert [(x.ranks, x.checked, x.yes_rate) for x in b] == [("1-10", 10, 1.0), ("11-20", 10, 0.0)]


async def test_coarse_images_are_named_in_warnings_and_events():
    from earthgrep_agents.v2.api import CheckVerdict

    class S2Checker:
        async def check(self, call, req, on_verdict=None):
            out = []
            for it in req.items:
                v = CheckVerdict(place_id=it.place_id, label=CheckLabel.unsure, raw_label=CheckLabel.unsure,
                                 image_source="sentinel2", image_gsd_m=10.0, chip_id="c")  # fmt: skip
                if on_verdict:
                    await on_verdict(v)
                out.append(v)
            return out

    ctx, _ = await _searched()
    ctx.checker = S2Checker()
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1"))).output
    assert any("100 of 100 images were Sentinel-2" in w for w in out.warnings)
    ev = ctx.events.of(EventType.check_result)[0]
    assert ev.image_source == "sentinel2"
    assert ev.image_gsd_m == 10.0


async def test_top_checks_only_the_first_places_of_a_round():
    """A cheap look at a round (comparing two ways of a change search): the rest stays unchecked, the round event
    still lists every place, and a full check later only adds the ones left out."""
    ctx, s = await _searched()
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1", top=20))).output
    assert (out.status, out.checked) == (ToolStatus.ok, 20)
    assert out.tier_counts[Tier.unchecked] == 80
    assert "80 places not checked yet" in out.next
    rd = ctx.events.of(EventType.round)[-1]
    assert len(rd.results) == 100
    ranks = {r.place_id: r.rank for r in await ctx.store.results_for_round((await ctx.store.list_rounds(s.id))[-1].id)}
    assert {ranks[lab.place_id] for lab in await ctx.store.labels_for_search(s.id) if lab.place_id in ranks} == set(
        range(1, 21)
    )
    full = (await CheckTool().run(ctx, CheckIn(search_id="s1"))).output
    assert (full.checked, full.kept_labels) == (80, 20)


async def test_a_poor_change_round_is_told_about_the_other_ways(monkeypatch: pytest.MonkeyPatch):
    from earthgrep_agents.v2.tools import check as check_module

    monkeypatch.setattr(check_module, "diagnose", lambda ranked, expected: (Diagnosis.wrong_examples, []))
    ctx = await make_context()
    await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = (await CheckTool().run(ctx, CheckIn(search_id="s1"))).output
    assert out.diagnosis is Diagnosis.wrong_examples
    assert "another method" in out.next
    ctx, _ = await _searched()  # a one-year round has no other method to offer
    assert "another method" not in (await CheckTool().run(ctx, CheckIn(search_id="s1"))).output.next
