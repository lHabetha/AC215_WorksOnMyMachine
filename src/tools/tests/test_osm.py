import asyncio
import math
from urllib.parse import parse_qs

import httpx
import pytest
import shapely
from shapely.geometry import Point, shape

from earthgrep_tools import ToolError, osm_find
from earthgrep_tools.osm import _outline, _sample, geodesic_area_m2, overpass, parse_filter, simplify_to


@pytest.mark.parametrize(
    ("text", "ql"),
    [
        ("leisure=golf_course", '["leisure"="golf_course"]'),
        ("leisure", '["leisure"]'),
        ("leisure=*", '["leisure"]'),
        ("sport=golf|tennis", '["sport"~"^(golf|tennis)$"]'),
        ("name~Airport", '["name"~"Airport"]'),
        ("access!=private", '["access"!="private"]'),
        ("power=plant, plant:source=solar", '["power"="plant"]["plant:source"="solar"]'),
        ('name=Joe"s', '["name"="Joe\\"s"]'),
    ],
)
def test_parse_filter(text, ql):
    assert parse_filter(text) == ql


@pytest.mark.parametrize("bad", ["", "a b=c", "k=", "x);out;(=1"])
def test_parse_filter_rejects(bad):
    with pytest.raises(ValueError, match=r"bad|empty"):
        parse_filter(bad)


def test_osm_find_rhode_island_from_recording(replay_ctx):
    """Recorded 20 Oct 2026: golf courses in RI, limit 5 -> a random sample of polygons with outlines."""

    async def go():
        ctx = replay_ctx("osm_ri")
        res = await osm_find(["leisure=golf_course"], region="US-RI", limit=5, ctx=ctx)
        n_calls = len(ctx.transport.calls)
        again = await osm_find(["leisure=golf_course"], region="ri", limit=5, ctx=ctx)  # cached: no new request
        assert len(ctx.transport.calls) == n_calls == 1
        await ctx.aclose()
        return res, again

    res, again = asyncio.run(go())
    assert res.area == "US-RI"
    assert res.complete
    assert res.sampled
    assert res.total > 5
    assert len(res.places) == 5
    assert [p.osm_id for p in again.places] == [p.osm_id for p in res.places]  # seeded sample
    for p in res.places:
        assert p.region == "US-RI"
        assert p.tags["leisure"] == "golf_course"
        assert p.kind == "polygon"
        assert p.geometry is not None
        assert p.area_m2
        assert p.area_m2 > 1e4
        g = shape(p.geometry)
        assert shapely.get_num_coordinates(g) <= 200
        assert g.buffer(0.01).contains(Point(p.lon, p.lat))
        assert p.url.startswith("https://www.openstreetmap.org/")
    assert "Found" in res.summary()
    assert "random sample" in res.summary()


def _el_way(i, lon, lat, closed=True):
    pts = [(lon, lat), (lon + 0.01, lat), (lon + 0.01, lat + 0.01), (lon, lat + 0.01)]
    if closed:
        pts.append(pts[0])
    return {
        "type": "way",
        "id": i,
        "tags": {"leisure": "golf_course", "name": f"G{i}"},
        "bounds": {"minlon": lon, "minlat": lat, "maxlon": lon + 0.01, "maxlat": lat + 0.01},
        "geometry": [{"lon": x, "lat": y} for x, y in pts],
    }


def _answer(elements, count=None):
    els = [{"type": "count", "tags": {"total": str(count if count is not None else len(elements))}}, *elements]
    return httpx.Response(200, json={"elements": els})


def test_overpass_moves_to_the_mirror_on_504_and_runtime_errors(mock_ctx):
    urls = ("https://a.example/api", "https://b.example/api", "https://c.example/api")
    hits = []

    def handler(request):
        hits.append(request.url.host)
        if request.url.host == "a.example":
            return httpx.Response(504, text="gateway timeout")
        if request.url.host == "b.example":
            return httpx.Response(200, json={"elements": [], "remark": "runtime error: Query timed out"})
        return _answer([_el_way(1, -71.5, 42.0)])

    async def go():
        ctx = mock_ctx(handler, overpass_urls=urls)
        d, url = await overpass("[out:json];node(1);out;", ctx)
        await ctx.aclose()
        return d, url

    d, url = asyncio.run(go())
    assert url == urls[2]
    assert hits == ["a.example", "b.example", "c.example"]
    assert d["elements"][1]["id"] == 1


def test_overpass_hedges_a_slow_primary(mock_ctx):
    urls = ("https://slow.example/api", "https://fast.example/api")

    async def handler(request):
        if request.url.host == "slow.example":
            await asyncio.sleep(5)
        return _answer([])

    async def go():
        ctx = mock_ctx(handler, overpass_urls=urls, overpass_hedge_s=0.05)
        ctx.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        _, url = await asyncio.wait_for(overpass("[out:json];node(2);out;", ctx), 2)
        await ctx.aclose()
        return url

    assert asyncio.run(go()) == urls[1]


def test_overpass_bad_query_is_not_retried(mock_ctx):
    hits = []

    def handler(request):
        hits.append(1)
        return httpx.Response(400, text="parse error")

    async def go():
        ctx = mock_ctx(handler)
        try:
            await overpass("[out:json];nonsense;", ctx)
        finally:
            await ctx.aclose()

    with pytest.raises(ToolError, match="rejected"):
        asyncio.run(go())
    assert len(hits) == 1


def test_osm_find_falls_back_to_centres_when_too_many(mock_ctx, monkeypatch):
    """More matches than GEOM_CAP: centres of all, then outlines of the sample only."""
    monkeypatch.setattr("earthgrep_tools.osm.GEOM_CAP", 2)
    ways = [_el_way(i, -71.6 + 0.02 * i, 42.3) for i in range(6)]
    node = {"type": "node", "id": 99, "lat": 42.31, "lon": -71.4, "tags": {"leisure": "golf_course"}}
    queries = []

    def handler(request):
        q = parse_qs(request.content.decode())["data"][0]
        queries.append(q)
        if "out count" in q:
            return _answer(ways[:2], count=7)
        if "out tags center" in q:
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {k: v for k, v in w.items() if k not in ("geometry", "bounds")}
                        | {"center": {"lon": w["bounds"]["minlon"] + 0.005, "lat": 42.305}}
                        for w in ways
                    ]
                    + [node]
                },
            )
        ids = {int(x) for x in q.split("way(id:")[1].split(")")[0].split(",")}
        return httpx.Response(200, json={"elements": [w for w in ways if w["id"] in ids]})

    async def go():
        ctx = mock_ctx(handler)
        res = await osm_find(["leisure=golf_course"], region="US-MA", limit=3, ctx=ctx)
        await ctx.aclose()
        return res

    res = asyncio.run(go())
    assert len(queries) == 3
    assert "out geom" in queries[2]
    assert res.total == 7
    assert res.sampled
    assert len(res.places) == 3
    assert all(p.kind == "polygon" and p.area_m2 for p in res.places)  # ways preferred over the node


def test_osm_find_conus_is_chunked_and_capped(mock_ctx):
    boxes = []

    def handler(request):
        boxes.append(parse_qs(request.content.decode())["data"][0])
        return _answer([_el_way(len(boxes), -100.0, 40.0)])

    async def go():
        ctx = mock_ctx(handler, overpass_max_chunks=3)
        res = await osm_find(["leisure=golf_course"], limit=10, ctx=ctx)
        await ctx.aclose()
        return res

    res = asyncio.run(go())
    assert res.area == "CONUS"
    assert not res.complete
    assert len(boxes) == 3
    assert res.places
    assert res.places[0].region == "US-NE"


def test_osm_find_input_errors():
    async def go(**kw):
        await osm_find(**kw)

    with pytest.raises(ToolError, match="at least one tag"):
        asyncio.run(go(tags=[]))
    with pytest.raises(ToolError, match="bad tag"):
        asyncio.run(go(tags=["a b"]))
    with pytest.raises(ToolError, match="unknown region"):
        asyncio.run(go(tags=["leisure"], region="Atlantis"))
    with pytest.raises(ToolError, match="bbox must be"):
        asyncio.run(go(tags=["leisure"], bbox=[1, 2, 0, 3]))


def test_outline_relation_with_hole_and_open_way():
    def ring(x0, y0, d):
        return [{"lon": x, "lat": y} for x, y in [(x0, y0), (x0 + d, y0), (x0 + d, y0 + d), (x0, y0 + d), (x0, y0)]]

    rel = {
        "type": "relation",
        "id": 1,
        "members": [
            {"type": "way", "role": "outer", "geometry": ring(0, 0, 1)},
            {"type": "way", "role": "inner", "geometry": ring(0.25, 0.25, 0.5)},
        ],
    }
    g = _outline(rel)
    assert math.isclose(g.area, 0.75)
    assert _outline({"type": "way", "id": 2, "geometry": ring(0, 0, 1)[:3]}) is None
    assert _outline({"type": "relation", "id": 3, "members": []}) is None


def test_simplify_to_200_vertices_and_area():
    circle = Point(-71.0, 42.0).buffer(0.01, quad_segs=500)  # ~2000 vertices
    s = simplify_to(circle)
    assert shapely.get_num_coordinates(s) <= 200
    assert abs(s.area - circle.area) / circle.area < 0.01
    many = shapely.MultiPolygon([Point(i, 0).buffer(0.1, quad_segs=4) for i in range(80)])
    assert shapely.get_num_coordinates(simplify_to(many)) <= 200
    area = geodesic_area_m2(Point(-71.0, 42.0).buffer(0.001))  # ~0.0000031 deg^2 ~ 2.6e4 m^2 at 42 N
    assert 2.0e4 < area < 3.0e4


def test_sample_prefers_areas_and_is_seeded():
    cands = [{"type": "node", "id": i} for i in range(10)] + [{"type": "way", "id": i} for i in range(3)]
    s1 = _sample(cands, 5, "seed")
    assert sum(c["type"] == "way" for c in s1) == 3
    assert s1 == _sample(cands, 5, "seed")
    assert _sample(cands, 50, "seed") == cands


def test_osm_find_chunked_budget_drops_slow_boxes(mock_ctx):
    n = [0]

    async def handler(request):
        n[0] += 1
        if n[0] > 1:
            await asyncio.sleep(5)  # every box after the first is too slow
        return _answer([_el_way(n[0], -100.0, 40.0)])

    async def go():
        ctx = mock_ctx(handler, overpass_max_chunks=3, overpass_budget_s=0.2, overpass_hedge_s=10)
        res = await asyncio.wait_for(osm_find(["leisure=golf_course"], limit=10, ctx=ctx), 3)
        await ctx.aclose()
        return res

    res = asyncio.run(go())
    assert len(res.places) == 1
    assert not res.complete
    assert any("budget" in note for note in res.notes)
