import asyncio
import time

import httpx
import pytest

from earthgrep_tools import ToolError, geocode


def test_geocode_from_recording(replay_ctx):
    async def go():
        ctx = replay_ctx("geocode", nominatim_min_interval_s=0)
        out = [
            await geocode(q, ctx=ctx) for q in ("Worcester, Massachusetts", "Massachusetts", "zzzz no such place qqqq")
        ]
        await geocode("worcester,   MASSACHUSETTS", ctx=ctx)  # same key after normalising: cached
        assert len(ctx.transport.calls) == 3
        await ctx.aclose()
        return out

    worcester, ma, none = asyncio.run(go())
    assert worcester.name == "Worcester"
    assert worcester.region_id == "US-MA"
    w, s, e, n = worcester.bbox
    assert w < worcester.lon < e
    assert s < worcester.lat < n
    assert worcester.osm_id == "relation/1844209"
    assert ma.region_id == "US-MA"
    assert ma.category == "boundary/administrative"
    assert none is None


def test_region_from_outline_when_nominatim_has_no_state_code(mock_ctx):
    def handler(request):
        assert request.url.params["countrycodes"] == "us"
        return httpx.Response(
            200,
            json=[
                {
                    "lat": "30.27",
                    "lon": "-97.74",
                    "display_name": "Austin, Texas",
                    "boundingbox": ["30.1", "30.5", "-97.9", "-97.5"],
                    "type": "city",
                }
            ],
        )

    async def go():
        ctx = mock_ctx(handler, nominatim_min_interval_s=0)
        g = await geocode("Austin", ctx=ctx)
        await ctx.aclose()
        return g

    g = asyncio.run(go())
    assert g.region_id == "US-TX"
    assert g.name == "Austin"
    assert g.osm_id is None


def test_nominatim_one_request_per_interval(mock_ctx):
    def handler(request):
        return httpx.Response(200, json=[])

    async def go():
        ctx = mock_ctx(handler, nominatim_min_interval_s=0.2)
        t0 = time.monotonic()
        for q in ("a", "b", "c"):
            await geocode(q, ctx=ctx)
        await ctx.aclose()
        return time.monotonic() - t0

    assert asyncio.run(go()) >= 0.39


def test_geocode_empty():
    with pytest.raises(ToolError, match="empty"):
        asyncio.run(geocode("  "))


def _hit(name, category, kind, lon=-105.6, lat=40.36):
    return {"lon": str(lon), "lat": str(lat), "boundingbox": [str(lat), str(lat), str(lon), str(lon)],
            "display_name": f"{name}, Colorado", "name": name, "category": category, "type": kind,
            "osm_type": "way", "osm_id": 1}  # fmt: skip


def test_geocode_feature_skips_bus_stops_and_sends_the_viewbox(mock_ctx):
    from urllib.parse import parse_qs, urlsplit

    from earthgrep_tools import geocode_feature

    sent = []

    def handler(request):
        sent.append(parse_qs(urlsplit(str(request.url)).query))
        q = sent[-1]["q"][0]
        if q == "nothing":
            return httpx.Response(200, json=[])
        if q == "only a stop":
            return httpx.Response(200, json=[_hit("Stop", "highway", "bus_stop")])
        name = "Moraine Park Campground"
        both = [_hit(name, "highway", "bus_stop"), _hit(name, "tourism", "camp_site", -105.6037)]
        return httpx.Response(200, json=both)

    async def go():
        ctx = mock_ctx(handler)
        box = (-109.06, 36.99, -102.04, 41.0)
        a = await geocode_feature("Moraine Park Campground", viewbox=box, bounded=True, country="US", ctx=ctx)
        b = await geocode_feature("only a stop", ctx=ctx)
        c = await geocode_feature("nothing", ctx=ctx)
        await ctx.aclose()
        return a, b, c

    a, b, c = asyncio.run(go())
    assert a.category == "tourism/camp_site"
    assert a.lon == -105.6037
    assert b.category == "highway/bus_stop"  # nothing better: the top hit
    assert c is None
    assert sent[0]["viewbox"] == ["-109.0600,41.0000,-102.0400,36.9900"]
    assert sent[0]["bounded"] == ["1"]
    assert sent[0]["countrycodes"] == ["us"]
    assert sent[0]["limit"] == ["5"]
