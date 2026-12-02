"""The set_polygon tool (P31) on a fake OSM database and the fake search service."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from shapely.geometry import LineString, box

from earthgrep.agent_schemas import (
    CantAnswerReason,
    ConceptCard,
    EventType,
    Resolution,
    Scope,
    ToolStatus,
    new_id,
)
from earthgrep_agents.backends import SearchError
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import ListSink, make_context
from earthgrep_agents.v2.schemas import PolygonPart, SetPolygonIn, SetPolygonOut
from earthgrep_agents.v2.tools import set_polygon as sp
from earthgrep_agents.v2.tools.set_polygon import SetPolygonTool, ensure_search_scope, fetch_part
from earthgrep_tools.models import WikidataCount, WikidataPlace
from earthgrep_tools.scope_osm import PartGeom

CAPE = box(-70.7, 41.5, -69.9, 42.1)  # Cape Cod and the sea around it
INLAND = box(-72.0, 42.2, -71.6, 42.5)  # central Massachusetts, all land
CARD = ConceptCard(label="Golf course", features=["fairways", "greens"], look_alikes=["park"])


class FakeDb:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def admin(self, query: str, country: str | None, regions: list[str] | None) -> PartGeom:
        self.calls.append(("admin", query, country, regions))
        if query == "Cook County":
            return PartGeom(2, candidates=["Cook County (US-IL, ...)", "Cook County (US-MN, ...)"])
        if query in ("Barnstable County", "Barnstable"):
            return PartGeom(1, CAPE, note="Barnstable County (US-MA, admin level 6, osm_relation 1)")
        if query == "Worcester":
            return PartGeom(1, INLAND)
        if query == "Nairobi":
            return PartGeom(1, box(36.7, -1.4, 36.9, -1.2))
        if query == "Tiny":
            return PartGeom(1, box(-71.80, 42.30, -71.7995, 42.3005))
        return PartGeom(0, note=f"no admin boundary named {query!r}")

    async def relation(self, osm_id: int) -> PartGeom:
        self.calls.append(("relation", osm_id))
        return PartGeom(1, INLAND if osm_id == 7 else CAPE)

    async def theme(self, theme: str, country: str | None) -> PartGeom:
        self.calls.append(("theme", theme, country))
        if theme == "coastline":
            return PartGeom(1, LineString([(-70.6, 41.6), (-70.0, 41.7)]))
        return PartGeom(0)

    async def padus(self, codes: dict[str, list[str]], name: str | None, states: list[str] | None = None) -> PartGeom:
        self.calls.append(("padus", codes, name) + ((states,) if states else ()))
        return PartGeom(63, INLAND)


def _tool(db: FakeDb) -> SetPolygonTool:
    @asynccontextmanager
    async def factory():
        yield db

    return SetPolygonTool(db=factory)


async def _ctx(polygons: bool = True, expected: int | None = 50) -> ToolContext:
    ctx = await make_context(settings=AgentSettings(_env_file=None, AGENT_POLYGONS=polygons))  # type: ignore[call-arg]
    s = await ctx.store.open_search(ctx.chat_id, "Golf courses", CARD)
    scope = Scope(
        id=new_id(), search_id=s.id, kind="regions", label="Massachusetts", regions=["US-MA"],
        resolution_m=Resolution.m40, cells=13_000_000, coverage=1.0, search_possible=True, created_at=datetime.now(UTC),
    )  # fmt: skip
    await ctx.store.add_scope(scope)
    await ctx.store.update_search(s.id, resolution_m=Resolution.m40, expected_results=expected, scope_id=scope.id)
    ctx.handles[s.handle] = s.id
    return ctx


def _in(*parts: PolygonPart, **kw: object) -> SetPolygonIn:
    return SetPolygonIn.model_validate({"search_id": "s1", "label": "Cape Cod", "parts": list(parts)} | kw)


def _admin(q: str, **kw: object) -> PolygonPart:
    return PolygonPart.model_validate({"strategy": "admin", "query": q, "country": "US"} | kw)


async def _run(ctx: ToolContext, inp: SetPolygonIn, db: FakeDb | None = None) -> tuple[SetPolygonOut, object]:
    res = await _tool(db or FakeDb()).run(ctx, inp)
    assert isinstance(res.output, SetPolygonOut)
    return res.output, res


async def test_admin_area_becomes_the_mask() -> None:
    ctx = await _ctx()
    out, res = await _run(ctx, _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.ok
    assert out.search_possible is True
    assert out.scope_line == "Cape Cod · 2025 · 40 m"
    assert out.parts[0].found == 1
    assert "US-MA" in (out.parts[0].note or "")
    assert 0.1 < (out.coverage or 0) < 0.8  # the sea is not in the index
    assert any("in our index" in w for w in out.warnings)
    assert out.cells
    assert out.cells > 16
    assert out.expected_results is not None
    assert out.expected_results < 50  # scaled down from the whole state
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    scope = await ctx.store.get_scope(s.scope_id)
    assert scope.kind == "polygon"
    assert scope.polygon["type"] in ("Polygon", "MultiPolygon")
    assert scope.search_scope_id in ctx.search.scopes  # type: ignore[attr-defined]
    assert scope.regions == ["US-MA"]
    assert scope.recipe["parts"][0]["query"] == "Barnstable County"
    assert isinstance(ctx.events, ListSink)
    assert len(ctx.events.of(EventType.scope)) == 1


async def test_ambiguous_name_asks() -> None:
    out, res = await _run(await _ctx(), _in(_admin("Cook County")))
    assert out.status is ToolStatus.ambiguous_place
    assert len(out.candidates) == 2
    assert res.reply_now  # type: ignore[attr-defined]


async def test_nothing_found_names_the_next_strategy() -> None:
    out, _ = await _run(await _ctx(), _in(_admin("Atlantis")))
    assert out.status is ToolStatus.unresolved
    assert "wikidata" in out.next


async def test_outside_and_too_small_are_not_possible() -> None:
    out, res = await _run(await _ctx(), _in(_admin("Nairobi", country="KE")))
    assert out.reason_code is CantAnswerReason.outside_coverage
    assert res.reply_now  # type: ignore[attr-defined]
    out, _ = await _run(await _ctx(), _in(_admin("Tiny")))
    assert out.reason_code is CantAnswerReason.too_few_cells


async def test_buffered_coastline_minus_and_relation() -> None:
    db = FakeDb()
    coast = PolygonPart(strategy="theme", query="coastline", theme="coastline", country="US")
    out, _ = await _run(await _ctx(), _in(coast, buffer_m=5000, label="Within 5 km of the Cape coast"), db)
    assert out.status is ToolStatus.ok
    assert ("theme", "coastline", "US") in db.calls
    out, _ = await _run(await _ctx(), _in(_admin("Barnstable County"), _admin("x", osm_relation=7), combine="minus"))
    assert out.status is ToolStatus.ok


async def test_flags_off_and_service_without_masks() -> None:
    out, _ = await _run(await _ctx(polygons=False), _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.not_supported
    ctx = await _ctx()

    async def no_masks(req: object) -> object:
        raise SearchError("search service answered 501", 501)

    setattr(ctx.search, "create_scope", no_masks)  # noqa: B010
    out, _ = await _run(ctx, _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.not_supported


async def test_needs_a_resolution_first() -> None:
    ctx = await make_context(settings=AgentSettings(_env_file=None, AGENT_POLYGONS=True))  # type: ignore[call-arg]
    s = await ctx.store.open_search(ctx.chat_id, "Golf courses", CARD)
    ctx.handles[s.handle] = s.id
    out, _ = await _run(ctx, _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.refused


async def test_strategies(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeDb()
    got = await fetch_part(db, PolygonPart(strategy="admin", query="Cook County, Illinois", country="US"))
    assert got.candidates
    assert db.calls[-1] == ("admin", "Cook County", "US", ["US-IL"])
    await fetch_part(db, PolygonPart(strategy="padus", query="national parks", theme="national_parks"))
    assert db.calls[-1] == ("padus", {"designation": ["NP"]}, None)
    await fetch_part(db, PolygonPart(strategy="padus", query="Yellowstone"))
    assert db.calls[-1] == ("padus", {}, "Yellowstone")
    web = await fetch_part(db, PolygonPart(strategy="web_list", query="list", names=["Worcester", "Nowhere"]))
    assert web.found == 1
    assert "Nowhere" in (web.note or "")
    panhandle = PolygonPart(strategy="web_list", query="Panhandle", country="US", names=["Escambia County, Florida"])
    await fetch_part(db, panhandle)
    assert db.calls[-1] == ("admin", "Escambia County", "US", ["US-FL"])  # the state after the comma narrows each name

    async def fake_count(qid: str, region: str) -> WikidataCount:
        return WikidataCount(class_qid=qid, region=region, country_qid="Q30", count=15, exact=True, method="country",
                             places=[WikidataPlace(qid="Q1", osm_relation=7), WikidataPlace(qid="Q2")])  # fmt: skip

    monkeypatch.setattr("earthgrep_tools.wikidata.wikidata_count", fake_count)
    wd = await fetch_part(db, PolygonPart(strategy="wikidata", query="Q46169", country="US"))
    assert wd.note == "OSM 1 / Wikidata 15"
    for strategy in ("theme", "wikidata"):
        with pytest.raises(sp.ToolFail):
            await fetch_part(db, PolygonPart(strategy=strategy, query="x"))  # type: ignore[arg-type]


async def test_ensure_search_scope_reposts_a_lost_mask() -> None:
    ctx = await _ctx()
    _, res = await _run(ctx, _in(_admin("Barnstable County")))
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    scope = await ctx.store.get_scope(s.scope_id)
    assert await ensure_search_scope(ctx, scope) == scope.search_scope_id
    ctx.search.scopes.clear()  # type: ignore[attr-defined]  # a new build: the service forgot it
    new = await ensure_search_scope(ctx, scope)
    assert new
    assert new in ctx.search.scopes  # type: ignore[attr-defined]
    regions_scope = await ctx.store.get_scope((await ctx.store.list_searches(ctx.chat_id))[0].scope_id)
    assert regions_scope.kind == "polygon"


async def test_offline_fake_resolves_middlesex_county() -> None:
    settings = AgentSettings(_env_file=None, AGENT_POLYGONS=True, fakes=True)  # type: ignore[call-arg]
    ctx = await make_context(settings=settings)
    s = await ctx.store.open_search(ctx.chat_id, "Golf courses", CARD)
    await ctx.store.update_search(s.id, resolution_m=Resolution.m40)
    ctx.handles[s.handle] = s.id
    tool = SetPolygonTool()
    res = await tool.run(ctx, _in(_admin("Middlesex County, Massachusetts"), label="Middlesex County, MA"))
    assert res.output.status is ToolStatus.ok
    assert res.output.scope_line == "Middlesex County, MA · 2025 · 40 m"  # type: ignore[attr-defined]
    res = await tool.run(ctx, _in(_admin("Middlesex County"), label="Middlesex County"))
    assert res.output.status is ToolStatus.ambiguous_place
    db = sp.FakeScopeDb()
    assert (await db.relation(1832206)).found == 1
    assert (await db.relation(1)).found == 0
    assert (await db.padus({"designation": ["NP"]}, None)).found == 1
    assert (await db.theme("lakes", "US")).found == 0


async def test_padus_states_are_postal_codes() -> None:
    db = FakeDb()
    await fetch_part(db, PolygonPart(strategy="padus", query="national parks, Utah", theme="national_parks"))
    assert db.calls[-1] == ("padus", {"designation": ["NP"]}, None, ["UT"])
    await fetch_part(db, PolygonPart(strategy="padus", query="Zion, UT"))
    assert db.calls[-1] == ("padus", {}, "Zion", ["UT"])


async def test_database_errors_become_status_error() -> None:
    import psycopg

    from earthgrep_tools.context import ToolError

    class Broken(FakeDb):
        def __init__(self, exc: Exception) -> None:
            super().__init__()
            self.exc = exc

        async def padus(
            self, codes: dict[str, list[str]], name: str | None, states: list[str] | None = None
        ) -> PartGeom:
            raise self.exc

        async def theme(self, theme: str, country: str | None) -> PartGeom:
            raise self.exc

    part = PolygonPart(strategy="padus", query="national parks", theme="national_parks")
    out, _ = await _run(await _ctx(), _in(part), Broken(psycopg.errors.UndefinedTable("relation padus does not exist")))
    assert out.status is ToolStatus.error
    assert "PAD-US is not loaded yet" in out.warnings
    assert "theme" in out.next
    out, _ = await _run(await _ctx(), _in(part), Broken(psycopg.errors.QueryCanceled("canceling statement")))
    assert out.status is ToolStatus.error
    assert "Narrow" in out.next
    out, _ = await _run(await _ctx(), _in(part), Broken(psycopg.OperationalError("server closed")))
    assert out.status is ToolStatus.error
    theme = PolygonPart(strategy="theme", query="volcanoes", theme="volcanoes", country="US")
    out, _ = await _run(await _ctx(), _in(theme), Broken(ToolError("set_polygon", "unknown theme 'volcanoes'")))
    assert out.status is ToolStatus.error
    assert "volcanoes" in out.warnings[0]


async def test_a_refused_mask_says_how_to_split() -> None:
    ctx = await _ctx()

    async def too_big(req: object) -> object:
        raise SearchError(
            "search service answered 422: polygon touches regions with more than 5,000,000,000 cells", 422
        )

    setattr(ctx.search, "create_scope", too_big)  # noqa: B010
    out, _ = await _run(ctx, _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.error
    assert "Split the area" in out.next
    assert "5,000,000,000" in out.warnings[0]


async def test_mask_index_still_warming_up() -> None:
    ctx = await _ctx()

    async def warming(req: object) -> object:
        raise SearchError("search service answered 422: mask grid still being built; retry in minutes", 422)

    setattr(ctx.search, "create_scope", warming)  # noqa: B010
    out, _ = await _run(ctx, _in(_admin("Barnstable County")))
    assert out.status is ToolStatus.error
    assert "few minutes" in out.next
