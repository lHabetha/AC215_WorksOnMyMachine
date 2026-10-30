"""search(type="refine"): the LR request built from examples and labels, the saved round, G3 and thin negatives."""

from datetime import UTC, datetime

from earthgrep.agent_schemas import CheckLabel, Gate, Label, LabelSource, Search, SearchType, ToolStatus, new_id
from earthgrep.search_v2 import LrRequest
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import make_context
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
