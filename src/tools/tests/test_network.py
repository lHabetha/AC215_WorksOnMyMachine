"""One live smoke test per tool (Overpass, Nominatim, Wikidata, Planetary Computer). Skipped by default:
    uv run pytest -m network src/tools
On a laptop whose IPv6 route is broken, set EARTHGREP_TOOLS_IPV4_ONLY=1."""

import asyncio
import io

import pytest
from PIL import Image

from earthgrep_tools import (
    ToolContext,
    geocode,
    imagery_chip,
    osm_find,
    wikidata_count,
    wikidata_osm,
    wikidata_search,
    wikidata_sparql,
)
from earthgrep_tools.cache import Cache
from earthgrep_tools.settings import ToolSettings

pytestmark = pytest.mark.network


def _run(fn):
    async def go():
        s = ToolSettings(_env_file=None, redis_url=None)
        ctx = ToolContext(s, cache=Cache(None))
        try:
            return await fn(ctx)
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def test_osm_find_live():
    res = _run(lambda ctx: osm_find(["leisure=golf_course"], region="US-RI", limit=5, ctx=ctx))
    assert res.total >= 20
    assert len(res.places) == 5
    assert res.places[0].kind == "polygon"


def test_geocode_live():
    g = _run(lambda ctx: geocode("Worcester, Massachusetts", ctx=ctx))
    assert g is not None
    assert g.region_id == "US-MA"
    assert abs(g.lat - 42.26) < 0.1


def test_wikidata_live():
    s = _run(lambda ctx: wikidata_search("Fenway Park", 3, ctx=ctx))
    assert s.items[0].qid == "Q49136"
    assert s.items[0].lat is not None
    q = _run(
        lambda ctx: wikidata_sparql(
            "SELECT ?item ?coord WHERE { wd:Q49136 wdt:P625 ?coord. BIND(wd:Q49136 AS ?item) }", ctx=ctx
        )
    )
    assert q.items[0].lon == pytest.approx(-71.097, abs=0.01)


def test_wikidata_count_and_osm_live():
    ma = _run(lambda ctx: wikidata_count("Q1048525", "US-MA", ctx=ctx))  # golf courses
    assert ma.method == "bbox"
    assert ma.count >= 5
    links = _run(lambda ctx: wikidata_osm(["Q771"], ctx=ctx))  # Massachusetts
    assert links[0].osm_relation == 61315


def test_imagery_chip_live():
    chip = _run(lambda ctx: imagery_chip(-71.16051, 42.11159, size_m=400, px=256, ctx=ctx))
    assert chip.ok
    assert chip.coverage > 0.99
    assert Image.open(io.BytesIO(chip.png_bytes)).size == (256, 256)


@pytest.mark.parametrize(
    ("sources", "lon", "lat", "year", "source"),
    [
        ("naip", -71.80, 42.27, 2017, "naip"),  # Worcester MA: the 2016 and 2018 campaigns are in the window
        ("esri", -71.80, 42.27, 2017, "esri"),  # Esri's "2017" release there shows 2011: a later release is taken
        ("sentinel2", 11.58, 48.14, 2018, "sentinel2"),  # Munich
    ],
)
def test_imagery_chip_of_a_year_live(sources, lon, lat, year, source):
    from datetime import date

    async def go():
        s = ToolSettings(_env_file=None, redis_url=None, imagery_sources=sources, check_esri=True)
        ctx = ToolContext(s, cache=Cache(None))
        try:
            return await imagery_chip(lon, lat, size_m=400, px=256, ctx=ctx, year=year)
        finally:
            await ctx.aclose()

    chip = asyncio.run(go())
    assert chip.ok, chip.reason
    assert chip.source == source
    assert chip.captured is not None
    assert date(year - 1, 1, 1) <= chip.captured <= date(year + 1, 12, 31)
