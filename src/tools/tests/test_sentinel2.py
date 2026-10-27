"""Sentinel-2 source (sentinel2.py) on a synthetic local COG behind a mocked STAC search, plus the parsing and
scene-choice rules."""

import asyncio
import io
import json
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from earthgrep_tools import sentinel2

EPSG = 32632  # UTM 32N, as Sentinel-2 tile 32UNU (Bavaria)
X0, Y0 = 680_000.0, 5_340_000.0  # top-left of a 5 km test scene (~ 11.43 E, 48.18 N)
SPAN_PX = 500  # 10 m pixels


def make_tci(path: Path, color: tuple[int, int, int], left: float = X0, top: float = Y0) -> None:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin

    data = np.empty((3, SPAN_PX, SPAN_PX), np.uint8)
    for b, v in enumerate(color):
        data[b] = v
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=SPAN_PX,
        height=SPAN_PX,
        count=3,
        dtype="uint8",
        crs=f"EPSG:{EPSG}",
        transform=from_origin(left, top, 10, 10),
        tiled=True,
        blockxsize=256,
        blockysize=256,
        nodata=0,
    ) as ds:
        ds.write(data)
        ds.build_overviews([2, 4], Resampling.average)


def feature(item_id: str, href: str, day: str, cloud: float, left: float = X0, top: float = Y0) -> dict:
    from rasterio.warp import transform_bounds

    bbox = transform_bounds(f"EPSG:{EPSG}", "EPSG:4326", left, top - SPAN_PX * 10, left + SPAN_PX * 10, top)
    return {
        "type": "Feature",
        "id": item_id,
        "bbox": list(bbox),
        "properties": {"datetime": f"{day}T10:20:30Z", "eo:cloud_cover": cloud, "proj:epsg": EPSG},
        "assets": {"visual": {"href": href}},
    }


def centre() -> tuple[float, float]:
    from pyproj import Transformer

    return Transformer.from_crs(EPSG, 4326, always_xy=True).transform(X0 + 2500, Y0 - 2500)


def stac(features: list[dict], seen: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/search")
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    return handler


def test_parse_items_reads_both_projection_spellings():
    fc = {
        "features": [
            feature("a", "https://x/a.tif", "2026-07-01", 3.0),
            {
                **feature("b", "https://x/b.tif", "2026-06-01", 1.0),
                "properties": {"datetime": "2026-06-01T10:00:00Z", "eo:cloud_cover": 1.0, "proj:code": "EPSG:32633"},
            },
            {**feature("c", "https://x/c.tif", "2026-06-01", 1.0), "assets": {}},  # no visual asset: skipped
        ]
    }
    items = sentinel2.parse_items(fc)
    assert [i.id for i in items] == ["a", "b"]
    assert items[0].epsg == 32632
    assert items[1].epsg == 32633
    assert items[0].captured == date(2026, 7, 1)
    assert items[0].res == 10.0


def test_rank_prefers_whole_chip_then_clear_then_newest():
    wgs = (11.40, 48.15, 11.41, 48.16)
    whole = (11.0, 48.0, 12.0, 49.0)
    part = (11.405, 48.0, 12.0, 49.0)

    def item(i, bbox, day, cloud):
        return sentinel2.S2Item(i, "", bbox, date.fromisoformat(day), EPSG, cloud)

    items = [
        item("new-cloudy", whole, "2026-09-01", 15),
        item("old-clear", whole, "2026-05-01", 1),
        item("new-clear", whole, "2026-08-01", 4),
        item("partial-clear", part, "2026-09-02", 0),
        item("elsewhere", (0, 0, 1, 1), "2026-09-03", 0),
    ]
    assert [i.id for i in sentinel2.rank(items, wgs)] == ["new-clear", "old-clear", "new-cloudy", "partial-clear"]


def test_since_is_the_first_of_a_month():
    assert sentinel2.since(date(2026, 10, 27), 548) == date(2025, 4, 1)


def test_chip_from_the_clearest_newest_scene(tmp_path, mock_ctx):
    clear, cloudy = tmp_path / "clear.tif", tmp_path / "cloudy.tif"
    make_tci(clear, (40, 120, 60))
    make_tci(cloudy, (230, 230, 230))
    feats = [
        feature("S2B_32UNU_20260901_0_L2A", str(cloudy), "2026-09-01", 18.0),
        feature("S2A_32UNU_20260815_0_L2A", str(clear), "2026-08-15", 2.0),
    ]
    seen: list[dict] = []
    lon, lat = centre()

    async def go():
        ctx = mock_ctx(stac(feats, seen))
        c = await sentinel2.chip(ctx, lon, lat, 1000, 64, today=date(2026, 10, 27))
        again = await sentinel2.chip(ctx, lon, lat, 1000, 64, today=date(2026, 10, 27))
        await ctx.aclose()
        return c, again

    c, again = asyncio.run(go())
    assert c.ok
    assert c.source == "sentinel2"
    assert c.items == ["S2A_32UNU_20260815_0_L2A"]
    assert c.captured == date(2026, 8, 15)
    assert c.native_gsd_m == 10.0
    assert c.coverage == 1.0
    assert "Copernicus Sentinel data 2026" in c.attribution
    rgb = Image.open(io.BytesIO(c.png_bytes)).convert("RGB").getpixel((32, 32))
    assert isinstance(rgb, tuple)
    assert all(abs(a - b) <= 3 for a, b in zip(rgb, (40, 120, 60), strict=True))
    assert again == c
    assert len(seen) == 1  # the chip came from the cache the second time
    body = seen[0]
    assert body["collections"] == ["sentinel-2-l2a"]
    assert body["datetime"] == "2025-04-01T00:00:00Z/.."
    assert body["query"] == {"eo:cloud_cover": {"lte": 20.0}}


def test_chip_off_the_scene_edge_is_filled_from_the_next_scene(tmp_path, mock_ctx):
    a, b = tmp_path / "a.tif", tmp_path / "b.tif"
    make_tci(a, (200, 40, 40))
    make_tci(b, (40, 40, 200), left=X0 + 5000)  # the scene east of it
    feats = [
        feature("west", str(a), "2026-08-15", 1.0),
        feature("east", str(b), "2026-08-10", 1.0, left=X0 + 5000),
    ]
    from pyproj import Transformer

    lon, lat = Transformer.from_crs(EPSG, 4326, always_xy=True).transform(X0 + 5000, Y0 - 2500)  # on the seam

    async def go():
        ctx = mock_ctx(stac(feats, []))
        c = await sentinel2.chip(ctx, lon, lat, 1000, 64, today=date(2026, 10, 27))
        await ctx.aclose()
        return c

    c = asyncio.run(go())
    assert c.ok
    assert set(c.items) == {"west", "east"}
    assert c.coverage > 0.95


def test_no_scene_is_a_chip_with_a_reason(mock_ctx):
    async def go():
        ctx = mock_ctx(stac([], []))
        c = await sentinel2.chip(ctx, 11.4, 48.2, 400, 64, today=date(2026, 10, 27))
        await ctx.aclose()
        return c

    c = asyncio.run(go())
    assert not c.ok
    assert "no Sentinel-2 scene" in (c.reason or "")


@pytest.mark.network
def test_real_chip_in_bavaria():
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.settings import ToolSettings

    async def go():
        ctx = ToolContext(ToolSettings(_env_file=None, redis_url=None))
        c = await sentinel2.chip(ctx, 11.5755, 48.1374, 2000, 256)  # Munich centre
        await ctx.aclose()
        return c

    c = asyncio.run(go())
    assert c.ok, c.reason
    assert c.coverage > 0.9
    assert c.captured is not None
