"""Outlined chips (overlay.py) on synthetic grey images: where the yellow lands, and the effective sharpness."""

import asyncio
import io

import numpy as np
import pytest
from PIL import Image

from earthgrep_tools import get_chip, sources
from earthgrep_tools.imagery import chip_square
from earthgrep_tools.models import Chip, encode_rgb
from earthgrep_tools.overlay import bbox_polygon, draw_outline, effective_gsd_m, outlined_chip, pixels_across

LON, LAT, SIZE, PX = -71.0, 42.0, 400.0, 256


def grey_chip(**kw) -> Chip:
    rgb = np.full((PX, PX, 3), 100, dtype=np.uint8)
    base = dict(chip_id="c1", lon=LON, lat=LAT, size_m=SIZE, px=PX, gsd_m=SIZE / PX, native_gsd_m=0.6)
    return Chip(**(base | {"png_bytes": encode_rgb(rgb)} | kw))


def yellow(data: bytes) -> np.ndarray:
    a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)
    return (a[..., 0] > 180) & (a[..., 1] > 160) & (a[..., 2] < 140)  # JPEG blurs the chroma


def inner_box(frac: float) -> list[float]:
    """A bbox covering the middle `frac` of the chip square (WGS84)."""
    _, (w, s, e, n) = chip_square(LON, LAT, SIZE)
    dx, dy = (e - w) * (1 - frac) / 2, (n - s) * (1 - frac) / 2
    return [w + dx, s + dy, e - dx, n - dy]


def test_polygon_outline_lands_on_its_edges():
    chip = grey_chip()
    mask = yellow(draw_outline(chip.png_bytes, chip, bbox_polygon(inner_box(0.5))))
    # the box spans pixels 64..192: its edges are yellow, the centre and the corners are not
    assert mask[64, 128]
    assert mask[192, 128]
    assert mask[128, 64]
    assert mask[128, 192]
    assert not mask[128, 128]
    assert not mask[10, 10]
    assert 0.01 < mask.mean() < 0.05


def test_multipolygon_with_hole_and_offchip_parts():
    chip = grey_chip()
    outer = bbox_polygon(inner_box(0.8))["coordinates"][0]
    hole = bbox_polygon(inner_box(0.2))["coordinates"][0]
    far = bbox_polygon([LON + 1, LAT + 1, LON + 1.01, LAT + 1.01])["coordinates"]
    geom = {"type": "MultiPolygon", "coordinates": [[outer, hole], far]}
    mask = yellow(draw_outline(chip.png_bytes, chip, geom))
    assert mask[128, 26]  # outer ring edge (~pixel 25.6)
    assert mask[128, 103]  # hole edge (~pixel 102.4)
    assert not mask[128, 128]


@pytest.mark.parametrize("geom", [None, {"type": "Point", "coordinates": [LON, LAT]}])
def test_point_or_nothing_gets_a_ring_at_the_centre(geom):
    chip = grey_chip()
    mask = yellow(draw_outline(chip.png_bytes, chip, geom))
    r = round(PX * 0.06)
    assert mask[128, 128 + r] or mask[128, 128 + r - 1]
    assert not mask[128, 128]
    assert mask.mean() < 0.02


def test_effective_sharpness():
    assert effective_gsd_m(grey_chip()) == pytest.approx(1.562, abs=1e-3)  # 400 m at 256 px: the pixel limits
    sharp = grey_chip(px=1024, gsd_m=400 / 1024, native_gsd_m=0.6)
    assert effective_gsd_m(sharp) == 0.6  # the source limits
    s2 = grey_chip(source="sentinel2", native_gsd_m=None, px=512, gsd_m=400 / 512)
    assert effective_gsd_m(s2) == 10.0  # unknown native: the source's usual resolution
    assert pixels_across(100, s2) == pytest.approx(10)
    odd = grey_chip(source="ortho_xx", native_gsd_m=None, px=512, gsd_m=2000 / 512)
    assert effective_gsd_m(odd) == pytest.approx(3.906, abs=1e-3)


def test_outlined_chip_is_cached_under_its_own_id(monkeypatch, mock_ctx):
    base = grey_chip()

    async def routed(ctx, lon, lat, size_m, px):
        return base

    monkeypatch.setattr(sources, "routed_chip", routed)
    geom = bbox_polygon(inner_box(0.5))

    async def go():
        ctx = mock_ctx(lambda r: None)
        try:
            out = await outlined_chip(LON, LAT, geom, size_m=SIZE, px=PX, ctx=ctx)
            again = await outlined_chip(LON, LAT, geom, size_m=SIZE, px=PX, ctx=ctx)
            stored = await get_chip(out.chip_id, ctx)
            return out, again, stored
        finally:
            await ctx.aclose()

    out, again, stored = asyncio.run(go())
    assert out.chip_id != base.chip_id
    assert out.chip_id == again.chip_id
    assert out.png_bytes[:3] == b"\xff\xd8\xff"
    assert yellow(out.png_bytes).any()
    assert not yellow(base.png_bytes).any()
    assert stored is not None
    assert stored.png_bytes == out.png_bytes
    assert stored.native_gsd_m == 0.6


def test_outlined_chip_without_imagery_passes_the_reason(monkeypatch, mock_ctx):
    empty = Chip(chip_id="e", lon=LON, lat=LAT, size_m=SIZE, px=PX, gsd_m=SIZE / PX, reason="no imagery here")

    async def routed(ctx, lon, lat, size_m, px):
        return empty

    monkeypatch.setattr(sources, "routed_chip", routed)

    async def go():
        ctx = mock_ctx(lambda r: None)
        try:
            return await outlined_chip(LON, LAT, None, size_m=SIZE, px=PX, ctx=ctx)
        finally:
            await ctx.aclose()

    out = asyncio.run(go())
    assert not out.ok
    assert out.reason == "no imagery here"
