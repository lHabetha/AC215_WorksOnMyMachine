"""CBERS-4A source (cbers.py) on synthetic local COGs behind a mocked STAC search: parsing, the CRS read from the
COG, the per-pixel cloud screen and filling clouds from an older scene."""

import asyncio
import io
import json
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from earthgrep_tools import cbers

EPSG = 32723  # UTM 23S, as the Sao Paulo scene
X0, Y0 = 330_000.0, 7_396_000.0  # top-left of a 2 km test scene (~ 46.63 W, 23.53 S)
SPAN_PX = 1000  # 2 m pixels


def make_tci(path: Path, color: tuple[int, int, int], cloud_rows: int = 0) -> None:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin

    data = np.empty((3, SPAN_PX, SPAN_PX), np.uint8)
    for b, v in enumerate(color):
        data[b] = v
    data[:, :cloud_rows] = 240  # a cloud over the northern rows
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=SPAN_PX,
        height=SPAN_PX,
        count=3,
        dtype="uint8",
        crs=f"EPSG:{EPSG}",
        transform=from_origin(X0, Y0, 2, 2),
        tiled=True,
        blockxsize=256,
        blockysize=256,
        nodata=0,
    ) as ds:
        ds.write(data)
        ds.build_overviews([2, 4], Resampling.average)


def feature(item_id: str, href: str, day: str) -> dict:
    from rasterio.warp import transform_bounds

    bbox = transform_bounds(f"EPSG:{EPSG}", "EPSG:4326", X0, Y0 - SPAN_PX * 2, X0 + SPAN_PX * 2, Y0)
    return {
        "type": "Feature",
        "id": item_id,
        "bbox": list(bbox),
        "properties": {"datetime": f"{day}T00:00:00.000000Z", "eo:cloud_cover": None},
        "assets": {"tci": {"href": href}, "thumbnail": {"href": "https://x/t.png"}},
    }


def centre() -> tuple[float, float]:
    from pyproj import Transformer

    return Transformer.from_crs(EPSG, 4326, always_xy=True).transform(X0 + 1000, Y0 - 1000)


def stac(features: list[dict], seen: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/search")
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

    return handler


def run(mock_ctx, feats, seen, size=600, px=64):
    lon, lat = centre()

    async def go():
        ctx = mock_ctx(stac(feats, seen))
        try:
            return await cbers.chip(ctx, lon, lat, size, px, today=date(2026, 10, 27))
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def test_parse_items_newest_first_and_needs_tci():
    fc = {
        "features": [
            feature("old", "https://x/old.tif", "2026-05-01"),
            feature("new", "https://x/new.tif", "2026-09-22"),
            {**feature("thumb-only", "", "2026-10-01"), "assets": {"thumbnail": {"href": "https://x/t.png"}}},
        ]
    }
    items = cbers.parse_items(fc)
    assert [i.id for i in items] == ["new", "old"]
    assert items[0].captured == date(2026, 9, 22)
    assert items[0].epsg == 0  # read from the COG later
    assert items[0].res == 2.0


def test_mask_clouds_blanks_bright_grey_only():
    a = np.full((4, 4, 4), 255, np.uint8)
    a[..., :3] = (230, 228, 235)  # cloud
    a[0, 0, :3] = (240, 230, 120)  # bright but yellow: sand-coloured, kept
    a[1, 1, :3] = (60, 90, 50)  # forest
    out = cbers.mask_clouds(a, 215)
    assert out is not None
    assert out[0, 0, 3] == 255
    assert out[1, 1, 3] == 255
    assert out[2, 2, 3] == 0
    assert cbers.mask_clouds(None, 215) is None


def test_chip_reads_crs_from_the_cog(tmp_path, mock_ctx):
    clear = tmp_path / "clear.tif"
    make_tci(clear, (60, 110, 70))
    seen: list[dict] = []
    c = run(mock_ctx, [feature("CBERS4A_WPM_PCA_RGB321_20260922_202_143", str(clear), "2026-09-22")], seen)
    assert c.ok
    assert c.source == "cbers4a"
    assert c.native_gsd_m == 2.0
    assert c.captured == date(2026, 9, 22)
    assert c.coverage == 1.0
    assert "INPE" in c.attribution
    rgb = Image.open(io.BytesIO(c.png_bytes)).convert("RGB").getpixel((32, 32))
    assert isinstance(rgb, tuple)
    assert all(abs(a - b) <= 3 for a, b in zip(rgb, (60, 110, 70), strict=True))
    assert seen[0]["collections"] == ["CB4A-WPM-PCA-FUSED-1"]
    assert seen[0]["datetime"] == "2025-10-01T00:00:00Z/.."


def test_clouds_in_the_newest_scene_are_filled_from_an_older_one(tmp_path, mock_ctx):
    cloudy, clear = tmp_path / "cloudy.tif", tmp_path / "clear.tif"
    make_tci(cloudy, (60, 110, 70), cloud_rows=500)  # northern half clouded
    make_tci(clear, (90, 80, 60))
    feats = [feature("new", str(cloudy), "2026-10-14"), feature("old", str(clear), "2026-08-01")]
    c = run(mock_ctx, feats, [])
    assert c.ok
    assert c.items == ["new", "old"]
    assert c.captured == date(2026, 10, 14)
    assert c.coverage > 0.99
    img = np.asarray(Image.open(io.BytesIO(c.png_bytes)).convert("RGB"))
    assert abs(int(img[2, 32, 0]) - 90) <= 4  # the clouded north comes from the older scene
    assert abs(int(img[60, 32, 0]) - 60) <= 4


def test_all_cloud_is_a_partial_or_empty_chip(tmp_path, mock_ctx):
    cloudy = tmp_path / "cloudy.tif"
    make_tci(cloudy, (60, 110, 70), cloud_rows=SPAN_PX)
    c = run(mock_ctx, [feature("new", str(cloudy), "2026-10-14")], [])
    assert not c.ok
    assert "no clear CBERS-4A scene" in (c.reason or "")


def test_no_scene_is_a_chip_with_a_reason(mock_ctx):
    c = run(mock_ctx, [], [])
    assert not c.ok


@pytest.mark.network
def test_real_chip_in_manaus():
    from earthgrep_tools.context import ToolContext
    from earthgrep_tools.settings import ToolSettings

    async def go():
        ctx = ToolContext(ToolSettings(_env_file=None, redis_url=None))
        try:
            return await cbers.chip(ctx, -60.02, -3.10, 400, 256)
        finally:
            await ctx.aclose()

    c = asyncio.run(go())
    assert c.ok, c.reason
    assert c.coverage > 0.5
