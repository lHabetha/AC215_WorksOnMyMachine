"""find_examples (P34) on fakes: sources, inline check, labels and events, dedupe, status, expected count, refs."""

from datetime import UTC, datetime
from typing import ClassVar

import pytest

from earthgrep.agent_schemas import (
    CheckLabel,
    EventType,
    ExampleSource,
    Gate,
    PlaceOrigin,
    Scope,
    ToolStatus,
    new_id,
)
from earthgrep.chats import latest_labels
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import FindExamplesIn, WebPlace
from earthgrep_agents.v2.tools.fake_examples import FAKE_TOTAL, FakeExampleSources
from earthgrep_agents.v2.tools.find_examples import FindExamplesTool, _next, areas, examples_status
from earthgrep_agents.v2.tools.testing import seed_search

OSM = {"search_id": "s1", "source": "osm", "osm_tags": ["leisure=golf_course"]}


async def _ctx(potential: int = 100):
    ctx = await make_context()
    s = await seed_search(ctx, examples=0, rejected=0)
    await ctx.store.update_search(s.id, expected_results=None, potential_results=potential)
    return ctx, s


async def test_osm_examples_are_added_checked_and_labelled():
    ctx, s = await _ctx()
    res = await FindExamplesTool(FakeExampleSources()).run(ctx, FindExamplesIn(**OSM, limit=15))
    out = res.output
    assert out.added == 15
    places = [p for p in await ctx.store.get_places(s.id) if p.origin is PlaceOrigin.example]
    labels = latest_labels(await ctx.store.labels_for_search(s.id))
    assert len(places) == 15
    assert all(p.source is ExampleSource.osm and p.region == "US-MA" for p in places)
    yes = {
        p.id for p in places if labels.get(p.id) and labels[p.id].label in (CheckLabel.sure_yes, CheckLabel.likely_yes)
    }
    assert {p.id for p in places if p.accepted} == yes
    assert out.accepted == out.total_accepted == len(yes)
    assert [b.ref for b in out.examples] == [f"e{i}" for i in range(1, 16)]
    assert out.status is examples_status(out.total_accepted, out.areas)
    # every answered place streamed a check_result; one examples event with all examples
    assert len(ctx.events.of(EventType.check_result)) == len(labels)
    ex = ctx.events.of(EventType.examples)
    assert len(ex) == 1
    assert ex[0].accepted == out.total_accepted
    # the in-scope count updates the expected results (capped at the potential results)
    assert out.exists_in_scope == FAKE_TOTAL
    assert out.expected_results == FAKE_TOTAL
    assert (await ctx.store.get_search(s.id)).expected_results == FAKE_TOTAL
    req = ctx.checker.requests[0]
    assert len(req.items) == 15
    assert any(it.geometry for it in req.items)  # outlines go to the checker
    assert not any(it.result for it in req.items)  # an example's outline is the thing, not a result box


async def test_second_call_adds_only_new_places_and_numbers_on():
    ctx, _ = await _ctx(potential=20)
    tool = FindExamplesTool(FakeExampleSources())
    first = (await tool.run(ctx, FindExamplesIn(**OSM, limit=10))).output
    again = (await tool.run(ctx, FindExamplesIn(**OSM, limit=12))).output  # same fake places + 2 new ones
    assert first.expected_results == 20  # capped at the potential results
    assert again.added == 2
    assert [b.ref for b in again.examples] == ["e11", "e12"]
    assert again.total_accepted >= first.total_accepted


async def test_reaching_ready():
    ctx, _ = await _ctx()
    out = (await FindExamplesTool(FakeExampleSources()).run(ctx, FindExamplesIn(**OSM, limit=30))).output
    assert out.total_accepted >= 8
    assert out.areas >= 3
    assert out.status is ToolStatus.ready
    assert "search(" in out.next


async def test_wikidata_and_places_sources():
    ctx, s = await _ctx()
    tool = FindExamplesTool(FakeExampleSources())
    wd = (await tool.run(ctx, FindExamplesIn(search_id="s1", source="wikidata", wikidata_class="Q1048525"))).output
    assert wd.added == 12
    assert wd.exists_in_scope == 12
    web = (
        await tool.run(
            ctx,
            FindExamplesIn(
                search_id="s1", source="places",
                places=[WebPlace(name="Example Golf Club", near="Concord, MA", url="https://example.com/a"),
                        WebPlace(name="Nowhere Links")],
            ),
        )
    ).output  # fmt: skip
    assert web.added == 1
    assert web.exists_in_scope is None
    assert any("Nowhere Links" in w for w in web.warnings)
    p = next(p for p in await ctx.store.get_places(s.id) if p.source is ExampleSource.places)
    assert p.ref == "https://example.com/a"
    assert p.geometry is None


@pytest.mark.parametrize(
    ("inp", "status", "gate"),
    [
        ({"search_id": "s1", "source": "osm"}, ToolStatus.error, None),
        ({"search_id": "s1", "source": "wikidata"}, ToolStatus.error, None),
        ({"search_id": "s1", "source": "places"}, ToolStatus.error, None),
        ({"search_id": "s9", "source": "osm", "osm_tags": ["a=b"]}, ToolStatus.error, None),
    ],
)
async def test_bad_input(inp, status, gate):
    ctx, _ = await _ctx()
    out = (await FindExamplesTool(FakeExampleSources()).run(ctx, FindExamplesIn(**inp))).output
    assert out.status is status
    assert out.gate is gate
    assert out.budget is not None


async def test_refused_without_scope():
    ctx = await make_context()
    s = await ctx.store.open_search(ctx.chat_id, "Golf courses")
    ctx.handles[s.handle] = s.id
    out = (await FindExamplesTool(FakeExampleSources()).run(ctx, FindExamplesIn(**OSM))).output
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G1


async def test_polygon_scope_uses_its_bbox_and_not_the_count():
    ctx, s = await _ctx()
    ring = [[-71.5, 42.3], [-71.2, 42.3], [-71.2, 42.5], [-71.5, 42.5], [-71.5, 42.3]]
    scope = Scope(
        id=new_id(), search_id=s.id, kind="polygon", label="Middlesex County", regions=["US-MA"],
        polygon={"type": "Polygon", "coordinates": [ring]}, resolution_m=40, cells=500_000, coverage=1.0,
        search_possible=True, created_at=datetime.now(UTC),
    )  # fmt: skip
    await ctx.store.add_scope(scope)
    await ctx.store.update_search(s.id, scope_id=scope.id)
    out = (await FindExamplesTool(FakeExampleSources()).run(ctx, FindExamplesIn(**OSM, limit=10))).output
    assert out.exists_in_scope is None  # the bbox holds more than the polygon
    places = await ctx.store.get_places(s.id)
    assert all(-71.5 <= p.lon <= -71.2 and 42.3 <= p.lat <= 42.5 for p in places)


async def test_fakes_setting_picks_the_fake_sources():
    ctx = await make_context(settings=AgentSettings(_env_file=None, fakes=True))
    await seed_search(ctx, examples=0, rejected=0)
    out = (await FindExamplesTool().run(ctx, FindExamplesIn(**OSM, limit=5))).output
    assert out.added == 5


def test_areas_counts_regions_or_grid_cells():
    from earthgrep.agent_schemas import Place

    def p(lon, lat, region):
        return Place(id=new_id(), search_id=new_id(), origin=PlaceOrigin.example, source=ExampleSource.osm,
                     lon=lon, lat=lat, region=region, created_at=datetime.now(UTC))  # fmt: skip

    one_state = [p(-71.1, 42.3, "US-MA"), p(-71.12, 42.31, "US-MA"), p(-71.6, 42.6, "US-MA")]
    assert areas(one_state) == 2
    assert areas([*one_state, p(-72.7, 41.7, "US-CT")]) == 2  # several regions: regions count
    assert examples_status(8, 3) is ToolStatus.ready
    assert examples_status(8, 2) is ToolStatus.can_search
    assert examples_status(2, 5) is ToolStatus.cannot


async def _no_wikidata(text, limit=10):
    from types import SimpleNamespace

    return SimpleNamespace(items=[])


async def test_places_geocoding_tries_context_then_bare_name_then_osm_names(monkeypatch):
    import earthgrep_tools as t
    from earthgrep_agents.v2.tools.find_examples import ToolsExampleSources, name_pattern

    calls = []

    class G:
        osm_id, lon, lat, region_id = "way/1", -71.5, 41.8, "US-RI"

    async def geocode_feature(text, viewbox=None, bounded=False, country=None):
        calls.append(("nominatim", text, bounded, country))
        return G() if text == "Upper Pines Campground" else None

    class P:
        name, osm_id, lon, lat, kind, area_m2, region = (
            "Hope Farm Solar, LLC",
            "way/2",
            -71.52,
            41.75,
            "polygon",
            9e4,
            "US-RI",
        )
        geometry: ClassVar[dict] = {"type": "Polygon", "coordinates": []}
        tags: ClassVar[dict] = {"power": "plant"}

    class Res:
        places: ClassVar[list] = [P()]

    async def osm_find(tags, region=None, bbox=None, limit=50):
        calls.append(("osm", tags[0], region))
        return Res()

    async def geocode(text, country="us"):
        return None  # "Yosemite National Park" as an area: not found here

    monkeypatch.setattr(t, "geocode_feature", geocode_feature)
    monkeypatch.setattr(t, "osm_find", osm_find)
    monkeypatch.setattr(t, "geocode", geocode)
    monkeypatch.setattr(t, "wikidata_search", _no_wikidata)
    src = ToolsExampleSources()
    hit = await src.geocode("Upper Pines Campground", "Yosemite National Park", "US-RI", None)
    assert hit is not None
    assert hit.ref == "way/1"
    assert [c[1] for c in calls] == ["Upper Pines Campground, Yosemite National Park", "Upper Pines Campground"]
    assert calls[-1][2:] == (True, "US")  # the bare name is bounded to the region, restricted to its country
    calls.clear()
    solar = await src.geocode("Hope Farm Solar", None, "US-RI", None)
    assert solar is not None
    assert solar.ref == "way/2"
    assert solar.geometry is not None
    assert [c[1] for c in calls[:2]] == ["Hope Farm Solar, Rhode Island", "Hope Farm Solar"]  # no near: region name
    assert calls[-1] == ("osm", "name~[Hh]ope.*[Ss]olar", "US-RI")  # "Farm" names the kind, not the place
    assert await src.geocode("Anything", None, None, None) is None  # no area: no CONUS-wide name search
    assert name_pattern("A B") is None
    assert name_pattern("Fish Creek 2") == "[Ff]ish.*[Cc]reek.*2"


# ---- multi-country scopes (dev, 30 Oct: "nuclear detonations in the Americas or Europe" crashed in _where) ---------


class Recording(FakeExampleSources):
    def __init__(self, slow: float = 0.0):
        self.calls, self.slow = [], slow

    async def osm(self, tags, region, bbox, limit):
        self.calls.append(("osm", region, bbox, limit))
        return await super().osm(tags, region, bbox, limit)

    async def wikidata(self, class_qid, region, limit):
        import asyncio

        self.calls.append(("wikidata", region))
        await asyncio.sleep(self.slow)
        return await super().wikidata(class_qid, region, limit)

    async def geocode(self, name, near, region, bbox):
        self.calls.append(("geocode", region, bbox))
        return await super().geocode(name, near, region, bbox)


async def _europe():
    from earthgrep.agent_schemas import ConceptCard, Resolution
    from earthgrep_agents.v2.schemas import SetScopeIn
    from earthgrep_agents.v2.tools.set_scope import SetScopeTool

    ctx = await make_context()
    card = ConceptCard(label="Nuclear test site", features=["craters"], look_alikes=["quarry"])
    inp = SetScopeIn(search_id="new", title="Nuclear tests", user_words="nuclear detonations in Europe",
                     regions=["Europe"], resolution_m=Resolution.m40, concept_card=card, visible=True,
                     visible_reason="craters")  # fmt: skip
    out = (await SetScopeTool().run(ctx, inp)).output
    assert out.status is ToolStatus.ok
    assert "AT" in out.regions  # whole countries as compact codes
    assert "DE" in out.regions
    return ctx


async def test_europe_scope_wikidata_asks_all_countries_at_once():
    ctx = await _europe()
    src = Recording()
    out = (await FindExamplesTool(src).run(ctx, FindExamplesIn(search_id="s1", source="wikidata",
                                                               wikidata_class="Q210112"))).output  # fmt: skip
    assert out.status in (ToolStatus.ready, ToolStatus.can_search, ToolStatus.cannot)
    kind, region = src.calls[0]
    assert kind == "wikidata"
    assert region.split(",")[:3] == ["AT", "BE", "CH"]
    assert "DE" in region.split(",")  # Germany, not Delaware
    assert out.exists_in_scope == 12  # every country of the scope is whole: the count is the scope's


async def test_europe_scope_places_and_osm_never_build_one_giant_box():
    ctx = await _europe()
    src = Recording()
    tool = FindExamplesTool(src)
    places = [WebPlace(name="Example Site", near="Nevada")]
    web = (await tool.run(ctx, FindExamplesIn(search_id="s1", source="places", places=places))).output
    assert web.status is not ToolStatus.error
    assert src.calls[0][0] == "geocode"
    assert "," in src.calls[0][1]  # restricted to the scope's countries
    assert src.calls[0][2] is None
    osm = (await tool.run(ctx, FindExamplesIn(search_id="s1", source="osm", osm_tags=["landuse=quarry"],
                                              limit=12))).output  # fmt: skip
    assert osm.status is not ToolStatus.error
    osm_calls = [c for c in src.calls if c[0] == "osm"]
    assert len(osm_calls) == 4  # a few countries, not one box over the continent
    assert all(c[2] is None and "," not in c[1] and c[3] == 3 for c in osm_calls)
    assert any("countries" in w for w in osm.warnings)


async def test_slow_wikidata_and_unexpected_failures_become_errors(monkeypatch):
    from earthgrep_agents.v2.tools import find_examples as fe

    ctx = await _europe()
    monkeypatch.setattr(fe, "WIKIDATA_TIMEOUT_S", 0.01)
    out = (await FindExamplesTool(Recording(slow=1.0)).run(ctx, FindExamplesIn(
        search_id="s1", source="wikidata", wikidata_class="Q210112"))).output  # fmt: skip
    assert out.status is ToolStatus.error
    assert "did not answer" in out.warnings[0]

    class Broken(FakeExampleSources):
        async def osm(self, tags, region, bbox, limit):
            raise KeyError("boom")

    out = (await FindExamplesTool(Broken()).run(ctx, FindExamplesIn(search_id="s1", source="osm",
                                                                    osm_tags=["a=b"]))).output  # fmt: skip
    assert out.status is ToolStatus.error
    assert "KeyError" in out.warnings[0]
    assert out.next


async def test_scope_country_code_is_the_country():
    from earthgrep_agents.v2.tools.find_examples import _where

    ctx, s = await _ctx()
    scope = await ctx.store.get_scope(s.scope_id)
    de = _where(scope.model_copy(update={"regions": ["DE"]}), None)
    assert (de.region, de.in_scope) == ("Germany", True)
    us_de = _where(scope.model_copy(update={"regions": ["US-DE"]}), None)
    assert us_de.region == "US-DE"
    part = _where(scope.model_copy(update={"regions": ["DE-BY", "DE-BW"]}), None)
    assert part.region is None
    assert part.bbox is not None
    with pytest.raises(Exception, match="no known regions"):
        _where(scope.model_copy(update={"regions": ["XX"]}), None)


async def test_tools_sources_use_the_multi_country_query(monkeypatch):
    import earthgrep_tools as t
    from earthgrep_agents.v2.tools.find_examples import ToolsExampleSources
    from earthgrep_tools.models import WikidataCount, WikidataPlace

    seen = {}

    async def wcc(class_qid, countries, subclasses=True):
        seen["countries"] = countries
        return WikidataCount(class_qid=class_qid, region=",".join(countries), country_qid=None, count=2, exact=True,
                             method="country", places=[WikidataPlace(qid="Q1", lon=1.0, lat=2.0)])  # fmt: skip

    monkeypatch.setattr(t, "wikidata_count_countries", wcc)
    f = await ToolsExampleSources().wikidata("Q210112", "AT,DE", 5)
    assert seen["countries"] == ["AT", "DE"]
    assert f.exists == 2
    assert len(f.candidates) == 1


# ---- small things prefer places with sharp imagery (Linus, 30 Oct) ---------------------------------------------


def _pl(lon, lat):
    from earthgrep.agent_schemas import Place

    return Place(id=new_id(), search_id=new_id(), origin=PlaceOrigin.example, source=ExampleSource.osm, lon=lon,
                 lat=lat, created_at=datetime.now(UTC))  # fmt: skip


@pytest.mark.parametrize(
    ("n_sharp", "n_coarse", "limit", "want_sharp", "want_coarse"),
    [(20, 10, 12, 9, 3), (3, 10, 12, 3, 9), (20, 0, 12, 12, 0), (0, 5, 4, 0, 4), (20, 10, 2, 1, 1)],
)
async def test_prefer_sharp(n_sharp, n_coarse, limit, want_sharp, want_coarse):
    from earthgrep_agents.v2.tools.find_examples import prefer_sharp

    places = [_pl(-116.0, 37.0) for _ in range(n_coarse)] + [_pl(-71.0, 42.3) for _ in range(n_sharp)]  # coarse first
    picked, note = await prefer_sharp(FakeExampleSources(), places, limit)
    assert sum(p.lon == -71.0 for p in picked) == want_sharp
    assert sum(p.lon == -116.0 for p in picked) == want_coarse
    assert (note is None) == (n_coarse == 0)


async def test_small_things_ask_for_more_and_prefer_sharp_places():
    from earthgrep.agent_schemas import ConceptCard

    class NV(FakeExampleSources):
        async def osm(self, tags, region, bbox, limit):
            self.asked = limit
            return await super().osm(tags, None, [-117.0, 36.0, -115.0, 38.0], limit)  # half inside the test site box

    ctx = await make_context()
    s = await seed_search(ctx, examples=0, rejected=0)
    small = ConceptCard(label="Crater", features=["round pit"], typical_size_m=60)
    await ctx.store.update_search(s.id, concept_card=small)
    src = NV()
    out = (await FindExamplesTool(src).run(ctx, FindExamplesIn(**OSM, limit=8))).output
    assert src.asked == 16  # 2x for prefer_sharp (prefer_sized is off by default, D38)
    assert out.added == 8
    gsd = [await src.best_gsd(p.lon, p.lat) for p in await ctx.store.get_places(s.id)]
    assert sum(g >= 5 for g in gsd) == 2  # a quarter stays coarse-only
    assert any("preferred places with sharp imagery" in w for w in out.warnings)
    # a large thing: no preference, the source's own sample
    await ctx.store.update_search(s.id, concept_card=small.model_copy(update={"typical_size_m": 800}))
    src2 = NV()
    await FindExamplesTool(src2).run(ctx, FindExamplesIn(**OSM, limit=8))
    assert src2.asked == 8  # not small, no sizing: the limit itself


# ---- OSM candidates nearest the typical size first (E2, 10 Nov: random samples gave motor pools and grass strips) ---


def _sized(area_m2):
    from earthgrep.agent_schemas import Place

    return Place(id=new_id(), search_id=new_id(), origin=PlaceOrigin.example, source=ExampleSource.osm, lon=-71.0,
                 lat=42.3, area_m2=area_m2, created_at=datetime.now(UTC))  # fmt: skip


def test_prefer_sized_orders_by_distance_to_the_typical_size_and_points_last():
    from earthgrep_agents.v2.tools.find_examples import prefer_sized

    places = [_sized(a) for a in (100 * 100, None, 3000 * 3000, 700 * 700, 900 * 900, None, 250 * 250)]
    picked, note = prefer_sized(places, 800.0, 4)
    assert [p.area_m2 for p in picked] == [900 * 900, 700 * 700, 250 * 250, 3000 * 3000]  # log scale: 900 before 700
    assert note == "kept the 4 of 7 OSM candidates nearest the typical size (800 m), 250-3000 m across"
    # room for everything: the order still changes (points last), but there is nothing to tell
    picked, note = prefer_sized(places, 800.0, 10)
    assert [p.area_m2 for p in picked][-2:] == [None, None]
    assert note is None
    # only points: kept as they came
    pts = [_sized(None) for _ in range(3)]
    assert prefer_sized(pts, 800.0, 2)[0] == pts[:2]


async def test_osm_examples_are_the_ones_sized_like_the_thing():
    from earthgrep.agent_schemas import ConceptCard

    class Mixed(FakeExampleSources):
        async def osm(self, tags, region, bbox, limit):
            self.asked = limit
            found = await super().osm(tags, region, bbox, limit)
            polys = [c for c in found.candidates if c.area_m2]  # 15 of 18 (every fifth fake place is a node)
            for i, c in enumerate(polys):  # parcels of 100 m, bases of 2 km, a few in between: 5 of each
                c.area_m2 = (100.0, 2000.0, 600.0)[i % 3] ** 2
            return found

    ctx = await make_context(settings=AgentSettings(_env_file=None, examples_sized=True))
    s = await seed_search(ctx, examples=0, rejected=0)
    card = ConceptCard(label="Military base", features=["barracks"], typical_size_m=2000)
    await ctx.store.update_search(s.id, concept_card=card)
    src = Mixed()
    out = (await FindExamplesTool(src).run(ctx, FindExamplesIn(**OSM, limit=6))).output
    assert src.asked == 18
    assert out.added == 6
    sizes = sorted(p.area_m2 for p in await ctx.store.get_places(s.id))
    assert sizes == [600.0**2] + [2000.0**2] * 5  # the five bases, then the nearest in-between one; no parcel, no node
    assert any("nearest the typical size (2000 m)" in w for w in out.warnings)
    # no typical size on the card: the source's own sample, nothing asked on top
    await ctx.store.update_search(s.id, concept_card=card.model_copy(update={"typical_size_m": None}))
    src2 = Mixed()
    await FindExamplesTool(src2).run(ctx, FindExamplesIn(**OSM, limit=6))
    assert src2.asked == 6
    # the default (AGENT_EXAMPLES_SIZED=false since the E2 bisect, D38): the typical size is ignored
    off = await make_context()
    s_off = await seed_search(off, examples=0, rejected=0)
    await off.store.update_search(s_off.id, concept_card=card)
    src3 = Mixed()
    out3 = (await FindExamplesTool(src3).run(off, FindExamplesIn(**OSM, limit=6))).output
    assert src3.asked == 6
    assert not any("nearest the typical size" in w for w in out3.warnings)


# ---- places never block a turn (dev, 30 Oct: 15 wind farms x ~42 s each, one after another) -------------------------


async def test_places_lookup_is_parallel_and_bounded(monkeypatch):
    import asyncio
    import time

    from earthgrep_agents.v2.tools import find_examples as fe

    class Slow(FakeExampleSources):
        async def geocode(self, name, near, region, bbox):
            await asyncio.sleep(30 if "stuck" in name.lower() else 0.2)
            return await super().geocode(name, near, region, bbox)

    monkeypatch.setattr(fe, "PLACES_TIMEOUT_S", 1.0)
    monkeypatch.setattr(fe, "PLACE_TIMEOUT_S", 20.0)
    ctx, _ = await _ctx()
    names = [f"Wind Farm {i}" for i in range(8)] + ["Stuck Wind Farm"]
    t0 = time.monotonic()
    out = (await FindExamplesTool(Slow()).run(ctx, FindExamplesIn(
        search_id="s1", source="places", places=[WebPlace(name=n) for n in names]))).output  # fmt: skip
    took = time.monotonic() - t0
    assert took < 3  # 8 x 0.2 s four at a time, and the stuck one is cut off at 1 s
    assert out.added == 8
    assert any("call again with these): Stuck Wind Farm" in w for w in out.warnings)


async def test_one_slow_place_times_out_alone(monkeypatch):
    import asyncio

    from earthgrep_agents.v2.tools import find_examples as fe

    class Slow(FakeExampleSources):
        async def geocode(self, name, near, region, bbox):
            if "slow" in name:
                await asyncio.sleep(30)
            return await super().geocode(name, near, region, bbox)

    monkeypatch.setattr(fe, "PLACE_TIMEOUT_S", 0.2)
    ctx, _ = await _ctx()
    places = [WebPlace(name="A Farm"), WebPlace(name="slow Farm")]
    out = (
        await FindExamplesTool(Slow()).run(ctx, FindExamplesIn(search_id="s1", source="places", places=places))
    ).output
    assert out.added == 1
    assert any("not found by the geocoder: slow Farm" in w for w in out.warnings)


async def test_osm_name_search_is_skipped_on_huge_boxes_and_time_limited(monkeypatch):
    import asyncio

    import earthgrep_tools as t
    from earthgrep_agents.v2.tools import find_examples as fe

    calls = []

    async def osm_find(tags, region=None, bbox=None, limit=50):
        calls.append(region or bbox)
        await asyncio.sleep(5)

    monkeypatch.setattr(t, "osm_find", osm_find)
    monkeypatch.setattr(fe, "OSM_NAME_TIMEOUT_S", 0.1)
    src = fe.ToolsExampleSources()
    assert await src._osm_name("Buffalo Gap Wind Farm", None, [-125.0, 24.0, -66.0, 50.0]) is None
    assert calls == []  # CONUS-sized box: not searched at all
    assert await src._osm_name("Buffalo Gap Wind Farm", "US-TX", None) is None  # searched, cut off
    assert calls == ["US-TX"]


async def test_stop_ends_the_places_lookup():
    import asyncio
    import time

    class Slow(FakeExampleSources):
        async def geocode(self, name, near, region, bbox):
            await asyncio.sleep(0.1 if name == "Quick" else 20)
            return await super().geocode(name, near, region, bbox)

    ctx, _ = await _ctx()
    asyncio.get_running_loop().call_later(0.5, ctx.cancel.set)
    places = [WebPlace(name="Quick"), *(WebPlace(name=f"Farm {i}") for i in range(6))]
    t0 = time.monotonic()
    out = (
        await FindExamplesTool(Slow()).run(ctx, FindExamplesIn(search_id="s1", source="places", places=places))
    ).output
    assert time.monotonic() - t0 < 3
    assert out.added == 1
    assert any(w.startswith("stopped by the user") for w in out.warnings)


async def test_unaddressed_places_are_found_by_osm_name_near_their_hint(monkeypatch):
    """Dev, 30 Oct: Nominatim has none of the big Texas wind farms (power=plant site relations, other names)."""
    import earthgrep_tools as t
    from earthgrep_agents.v2.tools.find_examples import ToolsExampleSources, name_patterns

    calls = []

    async def geocode_feature(text, viewbox=None, bounded=False, country=None):
        calls.append(("nominatim", text))
        return None

    class County:
        bbox = (-101.2, 31.6, -100.8, 32.1)

    async def geocode(text, country="us"):
        calls.append(("near", text, country))
        return County() if text == "Sterling County, Texas" else None

    def pl(name, tags, kind="point"):
        class P:
            pass

        p = P()
        p.name, p.tags, p.kind, p.osm_id, p.lon, p.lat, p.geometry, p.area_m2, p.region = (
            name, tags, kind, f"relation/{len(name)}", -101.0, 31.9, None, None, "US-TX")  # fmt: skip
        return p

    async def osm_find(tags, region=None, bbox=None, limit=50):
        calls.append(("osm", tags[0], bbox))

        from types import SimpleNamespace

        found = [
            pl("Capricorn Ridge Wind Substation", {"power": "substation"}, "polygon"),
            pl("Capricorn Ridge Wind II", {}),
            pl("Capricorn Ridge Wind", {"power": "plant"}),
        ]
        return SimpleNamespace(places=found)

    monkeypatch.setattr(t, "geocode_feature", geocode_feature)
    monkeypatch.setattr(t, "geocode", geocode)
    monkeypatch.setattr(t, "osm_find", osm_find)
    monkeypatch.setattr(t, "wikidata_search", _no_wikidata)
    hit = await ToolsExampleSources().geocode("Capricorn Ridge Wind Farm", "Sterling County, Texas", None,
                                              [-124.7, 24.5, -66.9, 49.4])  # fmt: skip
    assert hit is not None
    assert hit.name == "Capricorn Ridge Wind"  # the plant, not its substation or one phase
    assert calls[0] == ("nominatim", "Capricorn Ridge Wind Farm, Sterling County, Texas")
    osm = [c for c in calls if c[0] == "osm"]
    assert osm[0][1] == "name~[Cc]apricorn.*[Rr]idge.*[Ww]ind"
    assert osm[0][2] == pytest.approx([-101.35, 31.45, -100.65, 32.25])  # the county, padded: not all of CONUS
    assert name_patterns("Horse Hollow Wind Energy Center") == ["[Hh]orse.*[Hh]ollow.*[Ww]ind", "[Hh]orse.*[Hh]ollow"]
    assert name_patterns("Roscoe Wind Farm") == ["[Rr]oscoe.*[Ww]ind"]
    assert name_patterns("The Farm") == ["[Tt]he.*[Ff]arm"]  # only generic words: keep them


async def test_wikidata_name_step_checks_label_and_scope(monkeypatch):
    import earthgrep_tools as t
    from earthgrep_agents.v2.tools.find_examples import ToolsExampleSources
    from earthgrep_tools.models import WikidataItem, WikidataResult

    nominatim = []

    async def geocode_feature(text, viewbox=None, bounded=False, country=None):
        nominatim.append(text)
        return None

    items = [
        WikidataItem(qid="Q1", label="Cedar Creek", lon=-90.0, lat=35.0),  # misses "wind"
        WikidataItem(qid="Q2", label="Cedar Creek Wind Farm", lon=10.0, lat=50.0),  # outside the scope
        WikidataItem(qid="Q5056650", label="Cedar Creek Wind Farm", lon=-104.093, lat=40.871),
    ]

    async def wikidata_search(text, limit=10):
        return WikidataResult(items=items)

    monkeypatch.setattr(t, "geocode_feature", geocode_feature)
    monkeypatch.setattr(t, "wikidata_search", wikidata_search)
    hit = await ToolsExampleSources().geocode("Cedar Creek Wind Farm", "Weld County, Colorado", None,
                                              [-124.7, 24.5, -66.9, 49.4])  # fmt: skip
    assert hit is not None
    assert (hit.ref, hit.lon) == ("Q5056650", -104.093)
    assert nominatim == ["Cedar Creek Wind Farm, Weld County, Colorado"]  # one Nominatim query, then Wikidata


def test_too_few_on_a_change_search_points_at_the_concept_card() -> None:
    """Anthony's "developed since 2017" (9 Nov 2026): a card about the change rejected every long-standing example."""
    plain = _next(ToolStatus.cannot, 0, 0, ExampleSource.osm, "s3")
    change = _next(ToolStatus.cannot, 0, 0, ExampleSource.osm, "s3", change=True)
    assert "concept card" not in plain
    assert change.startswith(plain)
    assert "names the thing itself, not the change" in change
    assert len(change) <= 300
    ready = _next(ToolStatus.ready, 10, 4, ExampleSource.osm, "s3", change=True)
    assert "concept card" not in ready
