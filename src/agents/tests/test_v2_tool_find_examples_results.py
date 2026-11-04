"""find_examples(source="results"): earlier checked yes results become examples, labels copied (or rechecked)."""

from datetime import UTC, datetime

from earthgrep.agent_schemas import (
    BestCell,
    CheckLabel,
    EventType,
    ExampleSource,
    Label,
    LabelSource,
    Place,
    PlaceOrigin,
    SearchType,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep.search_v2 import VectorsCellsRequest
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import FindExamplesIn, SearchIn
from earthgrep_agents.v2.tools.find_examples import Earlier, FindExamplesTool, spread
from earthgrep_agents.v2.tools.refine import checked_places
from earthgrep_agents.v2.tools.search import RESULT_REF, SearchTool, copied_from, example_items
from earthgrep_agents.v2.tools.testing import seed_search

LABELS = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.sure_no]


async def _searched(n_labelled: int = 40):
    """s1 with one initial round; its first `n_labelled` results labelled in turn sure_yes, likely_yes, unsure,
    sure_no (so a quarter each)."""
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    (rnd,) = await ctx.store.list_rounds(s.id)
    results = await ctx.store.results_for_round(rnd.id)
    places = {p.id: p for p in await ctx.store.get_places(s.id)}
    now = datetime.now(UTC)
    labels = []
    for i, r in enumerate(results[:n_labelled]):
        lab = LABELS[i % 4]
        p = places[r.place_id]
        labels.append(
            Label(
                id=new_id(), search_id=s.id, place_id=p.id, label=lab, score=lab.score, source=LabelSource.haiku,
                reason=f"looks {lab.value}", chip_id=f"chip{i}", round_id=rnd.id, lon=p.lon, lat=p.lat,
                created_at=now,
            )
        )  # fmt: skip
    await ctx.store.add_labels(labels)
    return ctx, s, rnd


async def test_same_search_takes_only_yes_results_and_copies_their_labels():
    ctx, s, rnd = await _searched()
    before = len(ctx.checker.requests)
    out = (await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results", limit=30))).output
    assert out.status is ToolStatus.ready
    assert out.added == 20  # 10 sure + 10 likely yes of 40 labelled
    assert out.accepted == 20
    assert out.total_accepted == 28  # + the 8 OSM examples
    assert len(ctx.checker.requests) == before  # nothing checked again, nothing paid
    new = [p for p in await ctx.store.get_places(s.id) if p.source is ExampleSource.results]
    assert len(new) == 20
    assert all(p.origin is PlaceOrigin.example and p.accepted for p in new)
    assert all(p.ref.startswith(RESULT_REF) and copied_from(p) is not None for p in new)
    assert all(p.best_cells for p in new)
    assert all(b.name.startswith("s1 r1.") for b in out.examples)
    labels = latest_labels(await ctx.store.labels_for_search(s.id))
    assert {labels[p.id].label for p in new} == {CheckLabel.sure_yes, CheckLabel.likely_yes}
    assert all(labels[p.id].reason.startswith("checked in s1 (r1.") for p in new)
    assert len(ctx.events.of(EventType.check_result)) == 20
    # a second call adds nothing new
    again = (await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results", limit=30))).output
    assert again.added == 0


async def test_limit_and_left_note():
    ctx, _, _ = await _searched()
    out = (await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results", limit=5))).output
    assert out.added == 5
    assert any("15 more checked yes results of s1 left" in w for w in out.warnings)


async def test_other_search_gets_copies_in_its_own_search():
    ctx, s1, _ = await _searched()
    n_s1 = len(await ctx.store.labels_for_search(s1.id))
    s2 = await seed_search(ctx, examples=0, rejected=0)
    out = (
        await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s2", source="results", from_search="s1"))
    ).output
    assert out.added == 15  # the default limit
    s2_labels = await ctx.store.labels_for_search(s2.id)
    assert len(s2_labels) == 15
    s2_places = {p.id for p in await ctx.store.get_places(s2.id)}
    assert all(lab.place_id in s2_places and lab.search_id == s2.id for lab in s2_labels)
    assert all(lab.round_id is None for lab in s2_labels)
    assert len(await ctx.store.labels_for_search(s1.id)) == n_s1  # the source search is unchanged
    assert out.status in (ToolStatus.ready, ToolStatus.can_search)


async def test_recheck_checks_against_this_search():
    ctx, _, _ = await _searched()
    await seed_search(ctx, examples=0, rejected=0)
    before = len(ctx.checker.requests)
    out = (
        await FindExamplesTool().run(
            ctx, FindExamplesIn(search_id="s2", source="results", from_search="s1", recheck=True, limit=10)
        )
    ).output
    assert len(ctx.checker.requests) == before + 1
    assert len(ctx.checker.requests[-1].items) == 10
    assert out.added == 10
    assert out.accepted == sum(b.accepted for b in out.examples)


async def test_no_results_yet_is_an_error():
    ctx = await make_context()
    await seed_search(ctx)
    out = (await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results"))).output
    assert out.status is ToolStatus.error
    assert any("no results yet" in w for w in out.warnings)
    unknown = (await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results", from_search="s7")))
    assert unknown.output.status is ToolStatus.error


async def test_initial_round_seeds_with_result_examples_best_cells():
    ctx, s, _ = await _searched()
    await FindExamplesTool().run(ctx, FindExamplesIn(search_id="s1", source="results", limit=30))
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert res.output.status is ToolStatus.ok  # new examples: not the same round again
    req = next(r for kind, r in reversed(ctx.search.calls) if kind == "vectors")
    assert isinstance(req, VectorsCellsRequest)
    cell_points = [p for p in req.points if "#" in p["id"]]
    assert cell_points  # result examples give their best cells as points, not their bounding box
    assert not any(p["id"].split("#")[0] == poly["id"] for p in cell_points for poly in req.polygons)
    (_, rnd2) = await ctx.store.list_rounds(s.id)
    assert len(rnd2.example_ids) == 28


def _place(source: ExampleSource | str, n_cells: int, origin: PlaceOrigin = PlaceOrigin.example, ref=None) -> Place:
    return Place(
        id=new_id(), search_id=new_id(), origin=origin, source=source, ref=ref, lon=-71.0, lat=42.0,
        geometry={"type": "Polygon", "coordinates": [[[-71, 42], [-70.99, 42], [-70.99, 42.01], [-71, 42]]]},
        best_cells=[BestCell(cell_id=i + 1, score=1 - i / 100, lon=-71.0, lat=42.0) for i in range(n_cells)],
        created_at=datetime.now(UTC),
    )  # fmt: skip


def test_example_items_stay_within_the_point_limit():
    osm = [_place(ExampleSource.osm, 0) for _ in range(3)]
    res = [_place(ExampleSource.results, 10) for _ in range(100)]
    points, polygons = example_items(osm + res)
    assert len(polygons) == 3  # OSM outlines stay outlines
    assert len(points) == 500
    assert {p["id"].split("#")[0] for p in points} == {str(p.id) for p in res}  # every result example has a cell


def test_checked_places_count_a_copied_result_once():
    result = _place("search", 3, PlaceOrigin.result)
    copy = _place(ExampleSource.results, 3, ref=f"{RESULT_REF}{result.id}")
    other = _place("search", 3, PlaceOrigin.result)
    now = datetime.now(UTC)
    labels = [
        Label(id=new_id(), search_id=result.search_id, place_id=p.id, label=CheckLabel.sure_yes, score=1.0,
              source=LabelSource.haiku, lon=p.lon, lat=p.lat, created_at=now)
        for p in (result, other)
    ]  # fmt: skip
    out = checked_places([result, copy, other], labels)
    assert [lp.place_id for lp in out] == [str(other.id)]


def test_spread_takes_areas_in_turn():
    def e(region: str, i: int) -> Earlier:
        p = _place("search", 1, PlaceOrigin.result)
        p.region = region
        lab = Label(id=new_id(), search_id=p.search_id, place_id=p.id, label=CheckLabel.sure_yes, score=1.0,
                    source=LabelSource.haiku, lon=p.lon, lat=p.lat, created_at=datetime.now(UTC))  # fmt: skip
        return Earlier(p, lab, f"r1.{i}", (-1.0, -1, i))

    items = [e("US-MA", i) for i in range(5)] + [e("US-RI", 10 + i) for i in range(2)]
    assert [x.place.region for x in spread(items, 4)] == ["US-MA", "US-RI", "US-MA", "US-RI"]
