"""Direct NAIP backend (naip.py + imagery._direct_chip) on synthetic local COGs: footprint lookup, overview choice,
window math, mosaics across item edges, the SAS fallback and the fall back to pc_tiler."""

import asyncio
import io
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from PIL import Image

from earthgrep_tools import imagery, imagery_chip, models, naip
from earthgrep_tools.imagery import chip_square

EPSG = 26919  # NAD83 / UTM 19N, as Massachusetts NAIP
RES = 0.6
SIZE_PX = 2000  # 1.2 km items
X0, Y0 = 330_000.0, 4_652_400.0  # the corner the four items share (~ -71.03, 42.00)
COLORS = {"nw": (200, 30, 30), "ne": (30, 200, 30), "sw": (30, 30, 200), "se": (200, 200, 30)}


def make_cog(path: Path, left: float, top: float, color: tuple[int, int, int], overviews: bool = True) -> None:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin

    data = np.empty((4, SIZE_PX, SIZE_PX), np.uint8)
    for b, v in enumerate((*color, 120)):
        data[b] = v
    profile = {
        "driver": "GTiff",
        "width": SIZE_PX,
        "height": SIZE_PX,
        "count": 4,
        "dtype": "uint8",
        "crs": f"EPSG:{EPSG}",
        "transform": from_origin(left, top, RES, RES),
        "tiled": True,
        "blockxsize": 256,
        "blockysize": 256,
        "compress": "deflate",
    }
    with rasterio.open(path, "w", **profile) as ds:
        ds.write(data)
        if overviews:
            ds.build_overviews([2, 4, 8, 16, 32], Resampling.average)


def wgs_bbox(left: float, bottom: float, right: float, top: float) -> tuple[float, ...]:
    from rasterio.warp import transform_bounds

    return tuple(transform_bounds(f"EPSG:{EPSG}", "EPSG:4326", left, bottom, right, top, densify_pts=21))


def item_row(item_id: str, href: str, left: float, top: float, day: date) -> dict:
    w, s, e, n = wgs_bbox(left, top - SIZE_PX * RES, left + SIZE_PX * RES, top)
    return {
        "id": item_id,
        "href": href,
        "xmin": w,
        "ymin": s,
        "xmax": e,
        "ymax": n,
        "captured": day,
        "epsg": EPSG,
        "res": RES,
    }


@pytest.fixture
def corner_index(tmp_path):
    """Four 1.2 km items around (X0, Y0), one colour each, 2023; returns (index path, corner lon/lat)."""
    from pyproj import Transformer

    span = SIZE_PX * RES
    rows = []
    for name, (dx, dy) in {"nw": (-1, 1), "ne": (0, 1), "sw": (-1, 0), "se": (0, 0)}.items():
        left, top = X0 + dx * span, Y0 + dy * span
        p = tmp_path / f"{name}.tif"
        make_cog(p, left, top, COLORS[name])
        rows.append(item_row(f"ma_m_4207100_{name}_19_060_20230707", str(p), left, top, date(2023, 7, 7)))
    path = tmp_path / "naip-test.parquet"
    pq.write_table(pa.Table.from_pylist(rows), path)
    lon, lat = Transformer.from_crs(EPSG, 4326, always_xy=True).transform(X0, Y0)
    return path, lon, lat


@pytest.fixture(autouse=True)
def fresh_state():
    naip.reset_index()
    imagery._direct_failed_at = None
    imagery._use_token = False
    yield
    naip.reset_index()
    imagery._direct_failed_at = None
    imagery._use_token = False


def direct_ctx(mock_ctx, index_path, handler=None, **kw):
    def no_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request {request.url}")

    return mock_ctx(handler or no_http, imagery_backend="direct", naip_index_path=index_path, **kw)


def pixel(png: bytes, x: int, y: int) -> tuple[int, ...]:
    px = Image.open(io.BytesIO(png)).convert("RGB").getpixel((x, y))
    assert isinstance(px, tuple)
    return px


def close(a: tuple[int, ...], b: tuple[int, ...], tol: int = 3) -> bool:
    return all(abs(int(u) - int(v)) <= tol for u, v in zip(a, b, strict=True))


# ---- index ---------------------------------------------------------------------------------------------------------


def test_qq_key():
    assert naip.qq_key("ma_m_4207148_nw_19_030_20230707_20231116") == "ma_4207148_nw"
    assert naip.qq_key("ri_m_4107150_ne_19_060_20210620") == "ri_4107150_ne"
    assert naip.qq_key("odd") == "odd"


def stac_table(rows: list[tuple[str, date, tuple[float, float, float, float]]]) -> pa.Table:
    """A table shaped like Planetary Computer's stac-geoparquet snapshot (only the columns build_index reads)."""
    return pa.table(
        {
            "id": [r[0] for r in rows],
            "bbox": [dict(zip(("xmin", "ymin", "xmax", "ymax"), r[2], strict=True)) for r in rows],
            "datetime": pa.array(
                [datetime(d.year, d.month, d.day, 16, tzinfo=UTC) for _, d, _ in rows], pa.timestamp("us", tz="UTC")
            ),
            "proj:epsg": [26919] * len(rows),
            "proj:transform": [[0.6, 0.0, 1.0, 0.0, -0.6, 2.0, 0.0, 0.0, 1.0]] * len(rows),
            "assets": [{"image": {"href": f"https://example.blob/{r[0]}.tif"}} for r in rows],
        }
    )


def test_build_index_keeps_newest_per_quarter_quad_and_state():
    box = (-71.1, 42.0, -71.0, 42.1)
    t2021 = stac_table([("ma_m_4207101_ne_19_060_20210601", date(2021, 6, 1), box)])
    t2023 = stac_table(
        [
            ("ma_m_4207101_ne_19_030_20230707", date(2023, 7, 7), box),  # same quarter quad, newer, 30 cm
            ("ri_m_4207101_ne_19_060_20220801", date(2022, 8, 1), box),  # same quad flown by the neighbour state
            ("ma_m_4207102_nw_19_060_20170501", date(2017, 5, 1), box),  # before `since`
        ]
    )
    t = naip.build_index([t2021, t2023], date(2018, 1, 1))
    rows = {r["id"]: r for r in t.to_pylist()}
    assert set(rows) == {"ma_m_4207101_ne_19_030_20230707", "ri_m_4207101_ne_19_060_20220801"}
    r = rows["ma_m_4207101_ne_19_030_20230707"]
    assert r["href"] == "https://example.blob/ma_m_4207101_ne_19_030_20230707.tif"
    assert (r["xmin"], r["ymax"], r["epsg"], r["res"]) == (-71.1, 42.1, 26919, 0.6)
    assert r["captured"] == date(2023, 7, 7)


def test_lookup_intersects_and_sorts_newest_first():
    rows = [
        {
            "id": "a_old",
            "href": "a",
            "xmin": 0.0,
            "ymin": 0.0,
            "xmax": 1.0,
            "ymax": 1.0,
            "captured": date(2021, 1, 1),
            "epsg": 1,
            "res": 0.6,
        },
        {
            "id": "b_new",
            "href": "b",
            "xmin": 0.5,
            "ymin": 0.5,
            "xmax": 2.0,
            "ymax": 2.0,
            "captured": date(2023, 1, 1),
            "epsg": 1,
            "res": 0.3,
        },
        {
            "id": "c_far",
            "href": "c",
            "xmin": 5.0,
            "ymin": 5.0,
            "xmax": 6.0,
            "ymax": 6.0,
            "captured": date(2023, 1, 1),
            "epsg": 1,
            "res": 0.6,
        },
    ]
    idx = naip.NaipIndex(pa.Table.from_pylist(rows))
    assert len(idx) == 3
    assert [i.id for i in idx.lookup((0.8, 0.8, 0.9, 0.9))] == ["b_new", "a_old"]
    assert [i.id for i in idx.lookup((0.1, 0.1, 0.2, 0.2))] == ["a_old"]
    assert idx.lookup((3, 3, 4, 4)) == []
    assert idx.lookup((0.8, 0.8, 0.9, 0.9))[0].res == 0.3


# ---- window math ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("native", "size_m", "factor"),
    [
        (0.6, 400, 1),  # 0.78 m output pixels: native 0.6 m
        (0.3, 400, 2),  # 30 cm imagery: the x2 overview (0.6 m) is still finer than 0.78 m
        (0.6, 1000, 2),  # 1.95 m: x2 (1.2 m); x4 (2.4 m) would be coarser
        (0.6, 2000, 4),  # 3.9 m: x4 (2.4 m)
        (0.3, 2000, 8),  # 3.9 m: x8 (2.4 m)
        (0.6, 200, 1),  # finer than native: never upsample from an overview
        (0.3, 100_000, 32),  # capped at the coarsest NAIP overview
    ],
)
def test_overview_factor(native, size_m, factor):
    assert naip.overview_factor(native, size_m / 512) == factor


def test_pixel_window():
    t = (0.6, 0.0, 1000.0, 0.0, -0.6, 5000.0)  # 100 x 100 px raster from (1000, 5000) down to (1060, 4940)
    assert naip.pixel_window((1006, 4970, 1012, 4994), t, 100, 100, pad_px=0) == (10, 10, 20, 50)
    assert naip.pixel_window((1006, 4970, 1012, 4994), t, 100, 100, pad_px=2) == (8, 8, 22, 52)
    # off the left/top edge: clipped to the raster
    assert naip.pixel_window((990, 4990, 1003, 5010), t, 100, 100, pad_px=2) == (0, 0, 7, 19)
    # off the right/bottom edge
    assert naip.pixel_window((1050, 4930, 1070, 4945), t, 100, 100, pad_px=0) == (83, 91, 100, 100)
    assert naip.pixel_window((2000, 4000, 2010, 4010), t, 100, 100) is None


def test_choose_items_full_item_or_newest_year_first():
    chip = (0.4, 0.4, 0.6, 0.6)

    def it(i: str, bbox: tuple, year: int) -> naip.NaipItem:
        return naip.NaipItem(i, i, bbox, date(year, 6, 1), 26919, 0.6)

    whole_old = it("whole_old", (0, 0, 1, 1), 2021)
    whole_new = it("whole_new", (0, 0, 1, 1), 2023)
    assert naip.choose_items([whole_new, whole_old], chip) == ([whole_new], True)
    # a chip on a corner of four 2023 items with an older one holding it all: the older item is newest-year last
    quads = [
        it(f"q{k}", b, 2023)
        for k, b in enumerate([(0, 0, 0.5, 0.5), (0.5, 0, 1, 0.5), (0, 0.5, 0.5, 1), (0.5, 0.5, 1, 1)])
    ]
    big_old = it("big_old", (0.45, 0.45, 2, 2), 2021)
    order, full = naip.choose_items([*quads, big_old], chip)
    assert not full
    assert len(order) == naip.MAX_ITEMS
    assert {i.id for i in order} == {"q0", "q1", "q2", "q3"}


def test_mosaic_fills_holes_in_order():
    a = np.zeros((4, 4, 4), np.uint8)
    a[:2, :, :] = (10, 10, 10, 255)  # top half
    b = np.zeros((4, 4, 4), np.uint8)
    b[:, :, :] = (20, 20, 20, 255)  # everything
    c = np.full((4, 4, 4), 99, np.uint8)
    img, used = naip.mosaic([None, a, b, c])
    assert used == [1, 2]  # c is never needed: the chip is full after b
    assert img[0, 0, 0] == 10
    assert img[3, 3, 0] == 20
    assert naip.mosaic([None, np.zeros((4, 4, 4), np.uint8)]) == (None, [])


def test_sas_expiry():
    assert (
        naip.sas_expiry({"msft:expiry": "2026-10-20T08:17:56Z"})
        == datetime(2026, 10, 20, 8, 17, 56, tzinfo=UTC).timestamp()
    )
    assert naip.sas_expiry({}) > datetime.now(UTC).timestamp()


# ---- reads and chips on synthetic COGs -----------------------------------------------------------------------------


def test_read_rgba_one_item(corner_index, tmp_path):
    path, lon, lat = corner_index
    idx = naip.NaipIndex.read(path)
    ne = next(i for i in idx.lookup((lon, lat, lon + 0.001, lat + 0.001)) if "_ne_" in i.id)
    merc, _ = chip_square(lon + 0.004, lat + 0.004, 300)  # well inside the NE item
    rgba = naip.read_rgba(ne, merc, 32)
    assert rgba.shape == (32, 32, 4)
    assert (rgba[..., 3] == 255).all()
    assert close(tuple(rgba[16, 16, :3]), COLORS["ne"])
    far = chip_square(lon + 1, lat + 1, 300)[0]
    assert naip.read_rgba(ne, far, 32) is None


def test_read_rgba_without_overviews_falls_back_to_full_resolution(tmp_path):
    from pyproj import Transformer

    p = tmp_path / "pytest-401" / "plain.tif"  # "401" in the path is not an auth error (was flaky in pytest-401/)
    p.parent.mkdir()
    make_cog(p, X0, Y0, (50, 60, 70), overviews=False)
    item = naip.NaipItem("plain", str(p), wgs_bbox(X0, Y0 - 1200, X0 + 1200, Y0), date(2023, 1, 1), EPSG, RES)
    lon, lat = Transformer.from_crs(EPSG, 4326, always_xy=True).transform(X0 + 600, Y0 - 600)
    rgba = naip.read_rgba(item, chip_square(lon, lat, 1000)[0], 64)  # wants the x8 overview, which is missing
    assert close(tuple(rgba[32, 32, :3]), (50, 60, 70))


def test_direct_chip_across_four_items(corner_index, mock_ctx):
    """A 400 m chip on the corner where four quarter quads meet: four reads, one seamless chip, colours in place."""
    path, lon, lat = corner_index

    async def go():
        ctx = direct_ctx(mock_ctx, path)
        c = await imagery_chip(lon, lat, size_m=400, px=64, ctx=ctx)
        again = await imagery_chip(lon, lat, size_m=400, px=64, ctx=ctx)
        await ctx.aclose()
        return c, again

    c, again = asyncio.run(go())
    assert c.ok
    assert c.coverage == 1.0
    assert len(c.items) == 4
    assert c.captured == date(2023, 7, 7)
    assert c.native_gsd_m == 0.6
    assert again == c
    png = c.png_bytes
    assert Image.open(io.BytesIO(png)).size == (64, 64)
    assert Image.open(io.BytesIO(png)).format == "JPEG"
    assert models.image_type(png) == "image/jpeg"
    assert close(pixel(png, 8, 8), COLORS["nw"])  # north-up: row 0 is north
    assert close(pixel(png, 56, 8), COLORS["ne"])
    assert close(pixel(png, 8, 56), COLORS["sw"])
    assert close(pixel(png, 56, 56), COLORS["se"])


def test_direct_chip_inside_one_item_and_off_the_index(corner_index, mock_ctx):
    path, lon, lat = corner_index

    async def go():
        ctx = direct_ctx(mock_ctx, path)
        inside = await imagery_chip(lon - 0.006, lat + 0.004, size_m=300, px=64, ctx=ctx)
        edge = await imagery_chip(lon + 0.0145, lat - 0.004, size_m=400, px=64, ctx=ctx)  # half off the SE item
        none = await imagery_chip(-149.9, 61.2, size_m=400, px=64, ctx=ctx)
        await ctx.aclose()
        return inside, edge, none

    inside, edge, none = asyncio.run(go())
    assert inside.items == ["ma_m_4207100_nw_19_060_20230707"]
    assert inside.coverage == 1.0
    assert 0.3 < edge.coverage < 0.8
    assert close(pixel(edge.png_bytes, 4, 32), COLORS["se"])
    assert pixel(edge.png_bytes, 60, 32) == (0, 0, 0)  # no imagery: black
    assert not none.ok
    assert "no NAIP" in none.reason
    assert inside.chip_id != edge.chip_id


def test_direct_chip_uses_a_shared_token_after_a_refused_read(corner_index, mock_ctx, monkeypatch):
    path, lon, lat = corner_index
    real = naip.read_rgba
    seen: list[str | None] = []

    def needs_token(item, merc, px, token=None, timeout_s=30):
        seen.append(token)
        if token is None:
            raise naip.NaipAuthError("HTTP response code: 409 PublicAccessNotPermitted")
        return real(item, merc, px, None, timeout_s)

    monkeypatch.setattr(naip, "read_rgba", needs_token)
    token_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/sas/v1/token/naip"
        token_requests.append(1)
        return httpx.Response(200, json={"token": "sv=x&sig=y", "msft:expiry": "2099-01-01T00:00:00Z"})

    async def go():
        ctx = direct_ctx(mock_ctx, path, handler)
        a = await imagery_chip(lon - 0.006, lat + 0.004, size_m=300, px=64, ctx=ctx)
        b = await imagery_chip(lon + 0.006, lat - 0.004, size_m=300, px=64, ctx=ctx)
        await ctx.aclose()
        return a, b

    a, b = asyncio.run(go())
    assert a.ok
    assert b.ok
    assert len(token_requests) == 1  # cached for the next reads (Redis on the VMs)
    assert seen == [None, "sv=x&sig=y", "sv=x&sig=y"]  # after one refusal every read carries the token


def test_direct_refused_read_with_sas_never_is_a_tool_error(corner_index, mock_ctx, monkeypatch):
    path, lon, lat = corner_index

    def refused(*a, **kw):
        raise naip.NaipAuthError("HTTP response code: 403")

    monkeypatch.setattr(naip, "read_rgba", refused)

    async def go():
        ctx = direct_ctx(mock_ctx, path, naip_sas="never")
        try:
            await imagery_chip(lon, lat, size_m=300, px=64, ctx=ctx)
        finally:
            await ctx.aclose()

    with pytest.raises(imagery.ToolError, match="refused an anonymous read"):
        asyncio.run(go())


def test_direct_falls_back_to_the_tiler_without_an_index(replay_ctx, tmp_path):
    """No index file: the chip comes from the recorded pc_tiler answers instead, and the direct backend is not
    retried for DIRECT_RETRY_S."""

    async def go():
        ctx = replay_ctx("naip", imagery_backend="direct", naip_index_path=tmp_path / "missing.parquet")
        c = await imagery_chip(-71.16051, 42.11159, size_m=400, px=64, ctx=ctx)
        await ctx.aclose()
        return c

    c = asyncio.run(go())
    assert c.ok
    assert len(c.items) == 1
    assert imagery._direct_failed_at is not None


def test_backend_setting_reads_the_documented_env_name(monkeypatch):
    from earthgrep_tools.settings import ToolSettings

    monkeypatch.setenv("EARTHGREP_IMAGERY_BACKEND", "pc_tiler")
    assert ToolSettings(_env_file=None).imagery_backend == "pc_tiler"
    monkeypatch.delenv("EARTHGREP_IMAGERY_BACKEND")
    assert ToolSettings(_env_file=None).imagery_backend == "direct"
