import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from earthgrep_tools import ToolError, wikidata_count, wikidata_osm, wikidata_search, wikidata_sparql
from earthgrep_tools.states import region_of
from earthgrep_tools.wikidata import parse_point

GOLF = (
    "SELECT ?item ?itemLabel ?coord WHERE { ?item wdt:P31 wd:Q1048525; wdt:P17 wd:Q30; wdt:P625 ?coord. "
    'SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } } LIMIT 5'
)


def test_search_and_sparql_from_recording(replay_ctx):
    async def go():
        ctx = replay_ctx("wikidata")
        s = await wikidata_search("Fenway Park", 3, ctx=ctx)
        q = await wikidata_sparql(GOLF, ctx=ctx)
        await ctx.aclose()
        return s, q

    s, q = asyncio.run(go())
    fenway = s.items[0]
    assert fenway.qid == "Q49136"
    assert fenway.label == "Fenway Park"
    assert fenway.lon == pytest.approx(-71.0975, abs=1e-3)
    assert fenway.lat == pytest.approx(42.3464, abs=1e-3)
    assert fenway.url == "https://www.wikidata.org/wiki/Q49136"
    assert len(q.items) == 5
    assert not q.truncated
    assert q.columns == ["item", "itemLabel", "coord"]
    assert all(i.qid and i.qid.startswith("Q") and i.lon is not None and i.label for i in q.items)


def test_sparql_adds_limit_and_reports_truncation(mock_ctx):
    sent = []

    def handler(request):
        sent.append(parse_qs(request.content.decode())["query"][0])
        rows = [{"x": {"type": "literal", "value": str(i)}} for i in range(4)]
        return httpx.Response(200, json={"head": {"vars": ["x"]}, "results": {"bindings": rows}})

    async def go():
        ctx = mock_ctx(handler, wikidata_max_rows=3)
        r = await wikidata_sparql("SELECT ?x WHERE { ?x ?p ?o }", ctx=ctx)
        await ctx.aclose()
        return r

    r = asyncio.run(go())
    assert sent[0].endswith("LIMIT 4")
    assert r.truncated
    assert len(r.items) == 3
    assert r.items[0].values == {"x": "0"}
    assert r.items[0].qid is None


def test_sparql_timeout_hint(mock_ctx):
    def handler(request):
        return httpx.Response(500, text="java.util.concurrent.TimeoutException")

    async def go():
        ctx = mock_ctx(handler)
        try:
            await wikidata_sparql("SELECT ?x WHERE { ?x wdt:P131* wd:Q30 } LIMIT 3", ctx=ctx)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match="transitive"):
        asyncio.run(go())


def test_parse_point():
    assert parse_point("Point(-71.1 42.3)") == (-71.1, 42.3)
    assert parse_point("<http://www.wikidata.org/entity/Q405> Point(10 20)") is None  # the Moon
    assert parse_point("garbage") is None


def test_empty_inputs(mock_ctx):
    def handler(request):
        return httpx.Response(200, json={"search": []})

    async def go():
        ctx = mock_ctx(handler)
        r = await wikidata_search("nothing", ctx=ctx)
        with pytest.raises(ToolError):
            await wikidata_sparql(" ", ctx=ctx)
        await ctx.aclose()
        return r

    assert asyncio.run(go()).items == []


# ---- wikidata_count and wikidata_osm (recorded 29 Oct 2026) -------------------------------------------------------


def test_counts_and_osm_links_from_recording(replay_ctx):
    async def go():
        ctx = replay_ctx("wikidata_counts")
        ma = await wikidata_count("Q1048525", "US-MA", ctx=ctx)
        us = await wikidata_count("q1048525", "United States", ctx=ctx)
        links = await wikidata_osm(["Q771", "Q49136", "Q2278251", "Q771"], ctx=ctx)
        await ctx.aclose()
        return ma, us, links

    ma, us, links = asyncio.run(go())
    assert ma.method == "bbox"
    assert ma.exact
    assert ma.in_bbox is not None
    assert ma.count == len(ma.places) <= ma.in_bbox  # the bbox reaches into RI, CT, NY, NH, VT
    assert ma.count >= 5
    assert all(region_of(p.lon, p.lat) == "US-MA" for p in ma.places)
    assert ma.with_osm == sum(p.osm_id is not None for p in ma.places) > 0
    assert us.method == "country"
    assert us.region == "US"
    assert us.country_qid == "Q30"
    assert us.count >= 400
    assert len(us.places) <= us.count  # places need coordinates, the count does not
    assert not us.truncated
    assert [p.qid for p in links] == ["Q771", "Q49136", "Q2278251"]
    assert links[0].osm_relation == 61315
    assert links[0].osm_id == "relation/61315"  # the relation wins over the node
    assert links[1].lon == pytest.approx(-71.0975, abs=1e-3)
    assert links[2].osm_id == "way/29870415"


def _sparql_handler(count, rows):
    """A fake query service: COUNT queries get `count`, list queries get `rows`, ISO lookups get Q55."""

    def handler(request):
        q = parse_qs(request.content.decode())["query"][0]
        if "P297" in q:
            b = [{"item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q55"}}]
            return httpx.Response(200, json={"head": {"vars": ["item"]}, "results": {"bindings": b}})
        if "COUNT" in q:
            b = [{"n": {"type": "literal", "value": str(count)}}]
            return httpx.Response(200, json={"head": {"vars": ["n"]}, "results": {"bindings": b}})
        return httpx.Response(200, json={"head": {"vars": ["item", "coord", "rel"]}, "results": {"bindings": rows}})

    return handler


def _row(qid, lon, lat, rel=None):
    r = {
        "item": {"type": "uri", "value": f"http://www.wikidata.org/entity/{qid}"},
        "coord": {"type": "literal", "datatype": "http://www.opengis.net/ont/geosparql#wktLiteral",
                  "value": f"Point({lon} {lat})"},
    }  # fmt: skip
    if rel:
        r["rel"] = {"type": "literal", "value": str(rel)}
    return r


def test_count_scales_when_the_bbox_holds_too_many(mock_ctx):
    # 4 listed (cap 3 + 1): 2 of the first 3 in Massachusetts, 1 in Rhode Island; 300 in the bbox in total
    rows = [_row("Q1", -71.8, 42.3, 7), _row("Q2", -71.1, 42.4), _row("Q3", -71.5, 41.7), _row("Q4", -71.0, 42.3)]

    async def go():
        ctx = mock_ctx(_sparql_handler(300, rows), wikidata_count_max_items=3)
        try:
            return await wikidata_count("Q12323", "MA", ctx=ctx)
        finally:
            await ctx.aclose()

    r = asyncio.run(go())
    assert r.truncated
    assert not r.exact
    assert r.count == 200  # 300 x 2/3
    assert [p.qid for p in r.places] == ["Q1", "Q2"]
    assert r.with_osm == 1
    assert any("scaled" in n for n in r.notes)


def test_count_of_a_whole_country_region(mock_ctx):
    async def go():
        ctx = mock_ctx(_sparql_handler(12, [_row("Q9", 5.0, 52.0)]))
        try:
            return await wikidata_count("Q12323", "NL", subclasses=False, ctx=ctx)
        finally:
            await ctx.aclose()

    r = asyncio.run(go())
    assert (r.method, r.region, r.country_qid, r.count, r.exact) == ("country", "NL", "Q55", 12, True)
    assert [p.qid for p in r.places] == ["Q9"]


@pytest.mark.parametrize(("cls", "region", "match"), [("golf", "US-MA", "item id"), ("Q1", "Atlantis", "unknown")])
def test_count_rejects_bad_input(mock_ctx, cls, region, match):
    async def go():
        ctx = mock_ctx(_sparql_handler(0, []))
        try:
            await wikidata_count(cls, region, ctx=ctx)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match=match):
        asyncio.run(go())


def test_count_over_several_countries_is_one_query(mock_ctx):
    from earthgrep_tools import wikidata_count_countries

    sent = []

    def handler(request):
        q = parse_qs(request.content.decode())["query"][0]
        sent.append(q)
        if "P297" in q:
            b = [{"item": {"type": "uri", "value": f"http://www.wikidata.org/entity/Q{n}"}} for n in (40, 183)]
            return httpx.Response(200, json={"head": {"vars": ["item"]}, "results": {"bindings": b}})
        return _sparql_handler(7, [_row("Q5", 13.0, 47.5, 9)])(request)

    async def go():
        ctx = mock_ctx(handler)
        try:
            return await wikidata_count_countries("Q12323", ["de", "AT"], ctx=ctx)
        finally:
            await ctx.aclose()

    r = asyncio.run(go())
    assert (r.region, r.count, r.exact, r.with_osm) == ("AT,DE", 7, True, 1)
    assert [p.qid for p in r.places] == ["Q5"]
    assert 'VALUES ?code { "AT" "DE" }' in sent[0]
    assert all("VALUES ?country { wd:Q40 wd:Q183 }" in q for q in sent[1:])
    with pytest.raises(ToolError):
        asyncio.run(wikidata_count_countries("Q1", ["Austria"], ctx=mock_ctx(handler)))
