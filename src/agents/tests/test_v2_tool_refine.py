"""search(type="refine"): the LR request built from examples and labels, the saved round, G3 and thin negatives."""

from datetime import UTC, datetime

import numpy as np

from earthgrep.agent_schemas import CheckLabel, Gate, Label, LabelSource, Search, SearchType, ToolStatus, new_id
from earthgrep.search_v2 import LrRequest, LrResponse
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import FakeSearch, make_context
from earthgrep_agents.v2.schemas import SearchIn, SearchOut
from earthgrep_agents.v2.tools.refine import refine_scan
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search

TOOL = SearchTool({SearchType.refine: refine_scan})


def _out(res: object) -> SearchOut:
    out = res.output  # type: ignore[attr-defined]
    assert isinstance(out, SearchOut)
    return out


def _lr_req(ctx: ToolContext) -> LrRequest:
    req = next(r for name, r in reversed(ctx.search.calls) if name == "lr")  # type: ignore[attr-defined]
    assert isinstance(req, LrRequest)
    return req


async def _label(
    ctx: ToolContext, s: Search, labels: list[CheckLabel], source: LabelSource = LabelSource.haiku
) -> None:
    """Labels the first results of the latest round, one label each."""
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    ids = [r.place_id for r in await ctx.store.results_for_round(rnd.id)][: len(labels)]
    places = await ctx.store.get_places(s.id, ids)
    await ctx.store.add_labels([
        Label(
            id=new_id(), search_id=s.id, place_id=p.id, label=lab, score=lab.score, source=source,
            lon=p.lon, lat=p.lat, round_id=rnd.id, created_at=datetime.now(UTC),
        )
        for p, lab in zip(places, labels, strict=True)
    ])  # fmt: skip


async def test_refine_builds_training_places_and_saves_the_round() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    labs = [CheckLabel.sure_yes] * 3 + [CheckLabel.likely_yes, CheckLabel.unsure]
    labs += [CheckLabel.likely_no] * 2 + [CheckLabel.sure_no] * 4
    await _label(ctx, s, labs)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.ok
    assert out.round == 2
    assert out.warnings == []  # 6 checked no places: not thin
    req = _lr_req(ctx)
    assert req.k_sites == 100
    assert req.regions == ["US-MA"]
    assert req.layer == "l40-2025"
    assert req.regularization.cv
    assert req.return_cells
    assert req.background.seed == s.id.int % 2**31  # the same background every round of this search
    accepted = {str(p.id) for p in await ctx.store.get_places(s.id) if p.accepted}
    assert len(accepted) == 8  # the rejected example is left out
    assert {p.place_id for p in req.places[:8]} == accepted
    assert all((p.y, p.weight, len(p.cell_ids)) == (1, 1.0, 1) for p in req.places[:8])  # points: their one cell
    checked = req.places[8:]
    assert sorted((p.y, p.weight) for p in checked) == sorted(
        [(1, 1.0)] * 3 + [(1, 0.5)] + [(-1, 0.5)] * 2 + [(-1, 1.0)] * 4
    )  # unsure left out
    assert all(1 <= len(p.cell_ids) <= 10 for p in checked)
    rnd = (await ctx.store.list_rounds(s.id))[1]
    assert len(rnd.direction) == 65
    assert rnd.lr is not None
    assert (rnd.lr.positives, rnd.lr.negatives, rnd.lr.forced, rnd.lr.thin_negatives) == (12, 6, False, False)
    assert rnd.label_count == 18
    assert rnd.lr.ms_fit == 300.0


async def test_refine_before_any_check_is_forced_and_thin() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.ok
    assert out.warnings
    assert "background" in out.warnings[0]
    (rnd,) = await ctx.store.list_rounds(s.id)
    assert rnd.lr is not None
    assert rnd.lr.forced
    assert rnd.lr.thin_negatives


async def test_user_marks_count_double_and_beat_haiku() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    await _label(ctx, s, [CheckLabel.sure_yes, CheckLabel.likely_no])
    await _label(ctx, s, [CheckLabel.sure_no, CheckLabel.likely_no], LabelSource.user)
    await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine))
    checked = _lr_req(ctx).places[8:]
    assert sorted((p.y, p.weight) for p in checked) == [(-1, 1.0), (-1, 2.0)]


async def test_g3_refine_needs_three_yes_places() -> None:
    ctx = await make_context()
    await seed_search(ctx, examples=3)
    real = ctx.search.vector_cells

    async def two_valid(req):
        resp = await real(req)
        if req.return_cells:
            resp["items"] = resp["items"][:2]
        return resp

    setattr(ctx.search, "vector_cells", two_valid)  # noqa: B010
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G3


async def _label_at(ctx: ToolContext, s: Search, labels: list[CheckLabel], year: int, year_from: int | None) -> None:
    """Labels the first results of the latest round as checked on a before/after pair (or one year)."""
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    ids = [r.place_id for r in await ctx.store.results_for_round(rnd.id)][: len(labels)]
    places = await ctx.store.get_places(s.id, ids)
    await ctx.store.add_labels([
        Label(
            id=new_id(), search_id=s.id, place_id=p.id, label=lab, score=lab.score, source=LabelSource.haiku,
            lon=p.lon, lat=p.lat, round_id=rnd.id, created_at=datetime.now(UTC), year=year, year_from=year_from,
            direction="gained" if year_from else None,
        )
        for p, lab in zip(places, labels, strict=True)
    ])  # fmt: skip


TILTED = [1.0] + [0.0] * 63


class _Tilted(FakeSearch):
    """LR that answers with a fixed direction w + gamma*m (TILTED), then b."""

    async def lr(self, req: LrRequest) -> LrResponse:
        resp = await super().lr(req)
        return resp.model_copy(update={"direction": [*TILTED, -0.5]})


async def test_a_change_refine_fits_in_the_anchor_year_and_queries_the_change_store_with_it() -> None:
    """Linus, 6 Nov 2026: change rounds refine on their checked results (look-alikes such as fallow farmland)."""
    ctx = await make_context()
    ctx.search = _Tilted()  # type: ignore[assignment]
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    assert _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))).status is ToolStatus.ok
    (first,) = [r for name, r in ctx.search.calls if name == "change"]  # type: ignore[attr-defined]
    assert first.return_cells  # results keep best cells: refine trains on them
    r1 = (await ctx.store.list_rounds(s.id))[0]
    places = {p.id: p for p in await ctx.store.get_places(s.id)}
    assert all(places[r.place_id].best_cells for r in await ctx.store.results_for_round(r1.id))
    await _label_at(ctx, s, [CheckLabel.sure_yes] * 3 + [CheckLabel.sure_no] * 5, 2025, 2018)
    await _label_at(ctx, s, [CheckLabel.sure_no] * 10, 2025, None)  # checked on 2025 photos alone: not counted
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.ok, out.warnings
    assert out.round == 2
    req = _lr_req(ctx)
    assert (req.layer, req.scan, req.return_cells) == ("l40-2025", False, False)
    assert req.background.n == 20_000  # the newest year is on local disk
    checked = [p for p in req.places if p.place_id not in {str(i) for i in r1.example_ids}]
    assert sorted(p.y for p in checked) == [-1] * 5 + [1] * 3
    second = [r for name, r in ctx.search.calls if name == "change"][-1]  # type: ignore[attr-defined]
    assert second.vector == [round(v, 6) for v in (np.asarray(TILTED) / np.linalg.norm(TILTED)).tolist()]
    assert second.vector != first.vector
    rnd = (await ctx.store.list_rounds(s.id))[1]
    assert rnd.type is SearchType.refine
    assert rnd.change is not None
    assert rnd.lr is not None
    assert rnd.lr.negatives == 5
    assert len(rnd.direction) == 64
    assert ctx.refine_rounds == 1


async def test_a_lost_change_refine_fits_on_the_older_year_with_a_small_background() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="lost")
    await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.ok, out.warnings
    req = _lr_req(ctx)
    assert req.layer == "l40-2018"
    assert req.background.n == 2_000
    rnd = (await ctx.store.list_rounds(s.id))[1]
    assert rnd.lr is not None
    assert rnd.lr.forced  # no checked results yet


async def test_refine_on_an_older_year_is_refused() -> None:
    ctx = await make_context()
    await seed_search(ctx, time_kind="older_year", year=2019)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s1", type=SearchType.refine)))
    assert out.status is ToolStatus.error
    assert any("older years" in w for w in out.warnings)


async def test_a_change_refine_keeps_the_method_and_rank_it_is_given() -> None:
    """The agent's way of asking (SearchIn.method, rank) holds for a refine round too: a_then_b fits on the examples
    of the later year and still sends no line for the earlier one."""
    ctx = await make_context()
    await seed_search(ctx, title="Lakes")  # s1: what the places were
    s = await seed_search(ctx, title="Solar", time_kind="change", year_from=2018, year=2025, direction="gained")
    how = {"method": "a_then_b", "rank": "change", "was": "s1"}
    assert _out(await TOOL.run(ctx, SearchIn(search_id="s2", type=SearchType.initial, **how))).status is ToolStatus.ok
    await _label_at(ctx, s, [CheckLabel.sure_yes] * 3 + [CheckLabel.sure_no] * 5, 2025, 2018)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s2", type=SearchType.refine, **how)))
    assert out.status is ToolStatus.ok, out.warnings
    assert (out.method, out.rank) == ("a_then_b", "change")
    req = [r for name, r in ctx.search.calls if name == "change"][-1]  # type: ignore[attr-defined]
    assert (req.line_from, req.rank, len(req.conditions)) == (1.0, "change", 1)
    assert len(_lr_req(ctx).places) >= 8 + 8  # every example of 2025 and the checked results


async def test_a_plain_change_refine_keeps_the_way_of_the_round_before() -> None:
    """Dev, 18 Nov 2026 ("forest turned into housing"): the agent refined with a bare search(type="refine") and the
    round lost `was`, so the forest condition was gone while the answer still named it. A refine call that names no
    `was`, `method` or `rank` keeps those of the latest change round and says so."""
    ctx = await make_context()
    await seed_search(ctx, title="Forest")  # s1: what the places were
    s = await seed_search(ctx, title="Housing", time_kind="change", year_from=2018, year=2025, direction="gained")
    how = {"method": "a_then_b", "rank": "change", "was": "s1"}
    assert _out(await TOOL.run(ctx, SearchIn(search_id="s2", type=SearchType.initial, **how))).status is ToolStatus.ok
    await _label_at(ctx, s, [CheckLabel.sure_yes] * 3 + [CheckLabel.sure_no] * 5, 2025, 2018)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s2", type=SearchType.refine)))
    assert out.status is ToolStatus.ok, out.warnings
    assert (out.method, out.rank) == ("a_then_b", "change")
    assert any("kept round 1's way" in w and "was=s1" in w for w in out.warnings)
    req = [r for name, r in ctx.search.calls if name == "change"][-1]  # type: ignore[attr-defined]
    assert (req.line_from, req.rank, len(req.conditions)) == (1.0, "change", 1)
    rnd = (await ctx.store.list_rounds(s.id))[1]
    assert rnd.change is not None
    assert (rnd.change.was, rnd.change.was_year, rnd.change.method_asked) == ("s1", "earlier", "a_then_b")


async def test_a_change_refine_that_names_its_way_is_run_as_written() -> None:
    """Only a bare refine inherits: naming a method (or rank, `was`) is the agent's choice and drops the rest."""
    ctx = await make_context()
    await seed_search(ctx, title="Forest")
    s = await seed_search(ctx, title="Housing", time_kind="change", year_from=2018, year=2025, direction="gained")
    first = SearchIn(search_id="s2", type=SearchType.initial, method="a_then_b", was="s1")
    assert _out(await TOOL.run(ctx, first)).status is ToolStatus.ok
    await _label_at(ctx, s, [CheckLabel.sure_yes] * 3 + [CheckLabel.sure_no] * 5, 2025, 2018)
    out = _out(await TOOL.run(ctx, SearchIn(search_id="s2", type=SearchType.refine, method="new_thing")))
    assert out.status is ToolStatus.ok, out.warnings
    assert out.method == "new_thing"
    assert not any("way of asking" in w for w in out.warnings)
    assert any("round 1 tested that the places were s1 before; this round does not" in w for w in out.warnings)
    req = [r for name, r in ctx.search.calls if name == "change"][-1]  # type: ignore[attr-defined]
    assert len(req.conditions) == 0
