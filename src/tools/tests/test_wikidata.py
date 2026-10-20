import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from earthgrep_tools import ToolError, wikidata_search, wikidata_sparql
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
