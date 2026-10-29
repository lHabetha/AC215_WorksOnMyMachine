"""National orthophoto sources (ogc.py): zoom and tile math, no-data rules, and chips from mocked WMS, tile and
ArcGIS services."""

import asyncio
import io
import math
from urllib.parse import parse_qs, urlsplit

import httpx
import numpy as np
import pytest
from PIL import Image

from earthgrep_tools import ToolError, ogc
from earthgrep_tools.imagery import chip_square


def png(color: tuple[int, int, int], size: tuple[int, int] = (256, 256), fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def textured(size: tuple[int, int], base: tuple[int, int, int]) -> bytes:
    """A non-uniform image (a uniform one counts as a blank answer)."""
    w, h = size
    a = np.empty((h, w, 3), np.uint8)
    a[:] = base
    a[::2, ::2] = (base[0] + 10, base[1] + 10, base[2] + 10)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    return buf.getvalue()


def src(kind: str, url: str, **kw) -> ogc.OrthoSource:
    return ogc.OrthoSource("test_ortho", frozenset({"XX"}), 0.2, kind, url, "© Test", "CC BY 4.0", **kw)


def run(mock_ctx, handler, source, lon=11.58, lat=48.14, size=400, px=64):
    async def go():
        ctx = mock_ctx(handler)
        try:
            return await ogc.chip(ctx, source, lon, lat, size, px)
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def mean_rgb(c) -> tuple[float, ...]:
    a = np.asarray(Image.open(io.BytesIO(c.png_bytes)).convert("RGB")).astype(float)
    return tuple(a.reshape(-1, 3).mean(axis=0))


def test_zoom_for():
    # 0.6 m per Mercator pixel -> z18 (0.597 m); capped by the service; never below 0
    assert ogc.zoom_for(0.6, 256, 20) == 18
    assert ogc.zoom_for(0.3, 256, 18) == 18
    assert ogc.zoom_for(0.6, 512, 20) == 17
    assert ogc.zoom_for(1e9, 256, 18) == 0


def test_tiles_for_covers_the_chip():
    merc, _ = chip_square(11.58, 48.14, 400)
    xy, bounds, (cols, rows) = ogc.tiles_for(merc, 17)  # 400 m at 48 N = 598 Mercator m; z17 tiles are 306 m
    assert len(xy) == cols * rows
    assert 4 <= len(xy) <= 9
    assert bounds[0] <= merc[0]
    assert bounds[1] <= merc[1]
    assert bounds[2] >= merc[2]
    assert bounds[3] >= merc[3]
    span = ogc.WORLD / 2**17
    assert math.isclose(bounds[2] - bounds[0], cols * span)


def test_decode_marks_no_data():
    assert ogc.decode(png((255, 255, 255))) is None  # blank white
    assert ogc.decode(png((0, 0, 0))) is None
    assert ogc.decode(png((90, 120, 60))) is None  # a single colour is a blank answer too
    a = np.zeros((10, 10, 3), np.uint8)
    a[:, :5] = (90, 120, 60)
    a[:, 5:] = 255  # half outside coverage
    a[0, 0] = (91, 121, 61)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    img = ogc.decode(buf.getvalue())
    assert img is not None
    assert (img[:, 5:, 3] == 0).all()
    assert (img[:, :5, 3] == 255).all()


def test_wms_in_web_mercator_asks_for_the_chip_square(mock_ctx):
    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(r.url)).query).items()}
        seen.append(q)
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((64, 64), (80, 120, 60)))

    c = run(mock_ctx, handler, src("wms", "https://wms.test/ows", layer="ortho"))
    assert c.ok
    assert c.source == "test_ortho"
    assert c.coverage == 1.0
    assert c.attribution == "© Test"
    assert c.native_gsd_m == 0.2
    q = seen[0]
    assert q["REQUEST"] == "GetMap"
    assert q["LAYERS"] == "ortho"
    assert q["SRS"] == "EPSG:3857"
    assert (q["WIDTH"], q["HEIGHT"]) == ("64", "64")
    merc, _ = chip_square(11.58, 48.14, 400)
    assert [round(float(v)) for v in q["BBOX"].split(",")] == [round(v) for v in merc]


def test_wms_in_a_national_grid_is_reprojected(mock_ctx):
    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(r.url)).query).items()}
        seen.append(q)
        w, h = int(q["WIDTH"]), int(q["HEIGHT"])
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((w, h), (150, 60, 40)))

    c = run(mock_ctx, handler, src("wms", "https://wms.test/ows", layer="dop", crs=25832))
    assert c.ok
    assert c.coverage > 0.98
    assert seen[0]["SRS"] == "EPSG:25832"
    x0, y0, x1, y1 = (float(v) for v in seen[0]["BBOX"].split(","))
    assert 395 < x1 - x0 < 420  # metres on the ground in UTM
    assert 395 < y1 - y0 < 420
    r, g, _ = mean_rgb(c)
    assert abs(r - 152) < 6
    assert abs(g - 62) < 6


def test_tiles_are_stitched_and_missing_tiles_are_no_data(mock_ctx):
    calls = []

    def handler(r: httpx.Request) -> httpx.Response:
        z, x, y = (int(p) for p in r.url.path.strip("/").split("/")[-3:])
        calls.append((z, x, y))
        if x % 2:  # every other column has no tile
            return httpx.Response(404, text="no tile")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=textured((256, 256), (60, 90, 140)))

    c = run(mock_ctx, handler, src("tiles", "https://tiles.test/{z}/{x}/{y}", max_zoom=18), size=300, px=512)
    assert c.ok
    assert {z for z, _, _ in calls} == {18}
    assert 1 < len(calls) <= ogc.MAX_TILES
    assert 0.2 < c.coverage < 0.8  # the missing columns are holes


def test_large_chips_step_out_to_a_coarser_zoom(mock_ctx):
    calls = []

    def handler(r: httpx.Request) -> httpx.Response:
        calls.append(r.url.path)
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((256, 256), (60, 90, 140)))

    c = run(mock_ctx, handler, src("tiles", "https://tiles.test/{z}/{x}/{y}", max_zoom=19), size=2000, px=1024)
    assert c.ok
    assert len(calls) <= ogc.MAX_TILES


def test_arcgis_export(mock_ctx):
    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r.url)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=textured((64, 64), (70, 70, 70)))

    c = run(mock_ctx, handler, src("arcgis", "https://ags.test/MapServer"))
    assert c.ok
    assert seen[0].path == "/MapServer/export"
    assert seen[0].params["bboxSR"] == "3857"
    assert seen[0].params["f"] == "image"


def test_blank_answer_is_a_chip_with_a_reason(mock_ctx):
    def handler(r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/png"}, content=png((255, 255, 255), (64, 64)))

    c = run(mock_ctx, handler, src("wms", "https://wms.test/ows", layer="x"))
    assert not c.ok
    assert "no imagery" in (c.reason or "")


def test_xml_exception_is_a_failed_read(mock_ctx):
    def handler(r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/vnd.ogc.se_xml"}, text="<ServiceException/>")

    with pytest.raises(ToolError, match="ServiceException"):
        run(mock_ctx, handler, src("wms", "https://wms.test/ows", layer="x"))


def test_every_configured_source_is_consistent():
    from earthgrep_tools.states import regions

    known = {r.id for r in regions()} | {r.id.split("-")[0] for r in regions()}
    names = [s.name for s in ogc.ORTHO_SOURCES]
    assert len(names) == len(set(names))
    for s in ogc.ORTHO_SOURCES:
        assert s.areas, s.name
        assert s.areas <= known, (s.name, s.areas - known)
        assert s.attribution, s.name
        assert s.licence, s.name
        if s.kind == "tiles":
            assert all(k in s.url for k in ("{z}", "{x}", "{y}")), s.name
        if s.kind == "wms":
            assert s.layer, s.name


LIVE_POINTS = {  # the probe's test points (ortho-config.json)
    "ign_fr": (4.85, 45.75),
    "pnoa_es": (-3.70, 40.42),
    "pdok_nl": (5.12, 52.09),
    "swissimage_ch": (7.45, 46.95),
    "basemap_at": (16.37, 48.21),
    "cuzk_cz": (14.42, 50.08),
    "lio_on": (-79.38, 43.65),
    "mml_fi": (24.94, 60.17),
    "dfd_dk": (12.57, 55.68),
    "mrnf_qc": (-71.25, 46.85),
    "gugik_pl": (21.01, 52.23),
    "omw_vl": (3.72, 51.05),
    "spw_wa": (4.87, 50.47),
    "ide_uy": (-56.16, -34.90),
    "de_bb": (13.06, 52.40),
    "de_be": (13.40, 52.52),
    "de_bw": (9.18, 48.78),
    "de_by": (11.58, 48.14),
    "de_he": (8.68, 50.11),
    "de_hh": (10.00, 53.55),
    "de_mv": (12.10, 54.09),
    "de_ni": (9.73, 52.37),
    "de_nw": (6.96, 50.94),
    "de_rp": (8.27, 50.00),
    "de_sh": (10.13, 54.32),
    "de_sl": (6.99, 49.23),
    "de_sn": (13.74, 51.05),
    "de_st": (11.63, 52.13),
    "de_th": (11.03, 50.98),
}


def test_every_source_has_a_live_point():
    assert set(LIVE_POINTS) == {s.name for s in ogc.ORTHO_SOURCES}


@pytest.mark.network
@pytest.mark.parametrize("name", sorted(LIVE_POINTS))
def test_real_chip(name):
    from earthgrep_tools import sources
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.settings import ToolSettings

    lon, lat = LIVE_POINTS[name]
    assert name in {s.name for s in sources.route(lon, lat, [name])}
    source = next(s for s in ogc.ORTHO_SOURCES if s.name == name)

    async def go():
        ctx = ToolContext(ToolSettings(_env_file=None, redis_url=None))
        try:
            return await ogc.chip(ctx, source, lon, lat, 300, 512)
        finally:
            await ctx.aclose()

    c = asyncio.run(go())
    assert c.ok, c.reason
    assert c.coverage > 0.9


def test_keyed_source_without_a_key_is_skipped(mock_ctx):
    def handler(r: httpx.Request) -> httpx.Response:
        raise AssertionError("no request without a key")

    c = run(mock_ctx, handler, src("tiles", "https://k.test/{z}/{x}/{y}.jpg?api-key={key}", key="mml_api_key"))
    assert not c.ok
    assert "MML_API_KEY" in (c.reason or "")


def test_keyed_source_fills_the_key_and_hides_it_in_errors(mock_ctx, monkeypatch):
    from pydantic import SecretStr

    seen = []

    def ok(r: httpx.Request) -> httpx.Response:
        seen.append(str(r.url))
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((256, 256), (60, 90, 140)))

    def bad(r: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text=f"bad key for {r.url}")

    async def go(handler):
        ctx = mock_ctx(handler)
        ctx.settings = ctx.settings.model_copy(update={"mml_api_key": SecretStr("s3cret")})
        try:
            source = src("tiles", "https://k.test/{z}/{x}/{y}.jpg?api-key={key}", key="mml_api_key")
            return await ogc.chip(ctx, source, 11.58, 48.14, 300, 512)
        finally:
            await ctx.aclose()

    assert asyncio.run(go(ok)).ok
    assert all("api-key=s3cret" in u for u in seen)
    with pytest.raises(ToolError) as err:
        asyncio.run(go(bad))
    assert "s3cret" not in str(err.value)
    assert "***" in str(err.value)


def test_basic_auth_key_stays_out_of_the_url(mock_ctx):
    from pydantic import SecretStr

    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append((str(r.url), r.headers.get("authorization", "")))
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((256, 256), (60, 90, 140)))

    async def go():
        ctx = mock_ctx(handler)
        ctx.settings = ctx.settings.model_copy(update={"mml_api_key": SecretStr("s3cret")})
        try:
            source = src("tiles", "https://k.test/{z}/{x}/{y}.jpg", key="mml_api_key", key_auth="basic")
            return await ogc.chip(ctx, source, 11.58, 48.14, 300, 512)
        finally:
            await ctx.aclose()

    assert asyncio.run(go()).ok
    assert all("s3cret" not in u for u, _ in seen)
    assert {a for _, a in seen} == {"Basic czNjcmV0Og=="}  # base64("s3cret:")


def test_header_key_stays_out_of_the_url(mock_ctx):
    from pydantic import SecretStr

    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append((str(r.url), r.headers.get("token", "")))
        return httpx.Response(200, headers={"content-type": "image/png"}, content=textured((256, 256), (60, 90, 140)))

    async def go():
        ctx = mock_ctx(handler)
        ctx.settings = ctx.settings.model_copy(update={"dataforsyningen_token": SecretStr("s3cret")})
        try:
            source = src("tiles", "https://k.test/t?z={z}&x={x}&y={y}", key="dataforsyningen_token", key_auth="header")
            return await ogc.chip(ctx, source, 11.58, 48.14, 300, 512)
        finally:
            await ctx.aclose()

    assert asyncio.run(go()).ok
    assert all("s3cret" not in u for u, _ in seen)
    assert {t for _, t in seen} == {"s3cret"}


def test_query_key_is_redacted_in_retry_logs(mock_ctx, caplog):
    from pydantic import SecretStr

    def handler(r: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text=f"upstream down for {r.url}")

    async def go():
        ctx = mock_ctx(handler)
        ctx.settings = ctx.settings.model_copy(update={"mml_api_key": SecretStr("s3cret"), "max_attempts": 2})
        try:
            source = src("wms", "https://k.test/wms?token={key}", layer="x", key="mml_api_key")
            return await ogc.chip(ctx, source, 11.58, 48.14, 300, 64)
        finally:
            await ctx.aclose()

    with caplog.at_level("WARNING"), pytest.raises(ToolError) as err:
        asyncio.run(go())
    assert "s3cret" not in str(err.value)
    assert "s3cret" not in caplog.text
    assert any("token=***" in str(getattr(r, "error", "")) for r in caplog.records)  # the token was sent
