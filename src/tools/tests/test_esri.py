"""Esri World Imagery chips (esri.py) on a fake tile server: zoom, placeholder steps, honest sharpness, the setting."""

import asyncio
import hashlib
import io
import re

import httpx
import numpy as np
import pytest
from PIL import Image

from earthgrep_tools import esri, get_chip, imagery_chip, sources
from earthgrep_tools.models import Chip, encode_rgb

SEDAN = (-116.0465, 37.177)
BY_HASH = b"\xff\xd8placeholder" + b"x" * (esri.PLACEHOLDER_BYTES - 13)


def jpeg(seed: int, grey: int | None = None) -> bytes:
    rng = np.random.default_rng(seed)
    a = np.full((256, 256, 3), grey, np.uint8) if grey else rng.integers(40, 200, (256, 256, 3), dtype=np.uint8)
    return encode_rgb(a)


def small_grey() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (204, 204, 204)).save(buf, "JPEG", quality=30)
    return buf.getvalue()


def server(max_zoom: int, seen: list[int], grey: bytes):
    """Real tiles up to max_zoom, the placeholder above it."""

    def handler(request):
        z = int(re.search(r"/tile/(\d+)/", str(request.url))[1])
        seen.append(z)
        return httpx.Response(200, content=jpeg(z) if z <= max_zoom else grey)

    return handler


def run(mock_ctx, handler, size_m=400.0, px=512):
    async def go():
        ctx = mock_ctx(handler, imagery_sources="esri,sentinel2", check_esri=True)
        try:
            c = await esri.chip(ctx, *SEDAN, size_m, px)
            stored = await get_chip(c.chip_id, ctx)
            return c, stored
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def test_zoom_matches_the_chip_and_says_its_sharpness(mock_ctx):
    seen = []
    c, stored = run(mock_ctx, server(19, seen, small_grey()))
    assert c.ok
    assert set(seen) == {18}  # 400 m at 512 px = 0.78 m per pixel: z18 is 0.48 m on the ground here
    assert c.native_gsd_m == pytest.approx(0.48, abs=0.01)
    assert c.coverage == 1.0
    assert c.source == "esri"
    assert c.captured is None
    assert "Esri" in c.attribution
    assert Image.open(io.BytesIO(c.png_bytes)).size == (512, 512)
    assert stored.png_bytes == c.png_bytes


def test_placeholder_steps_down_a_zoom(mock_ctx):
    seen = []
    c, _ = run(mock_ctx, server(15, seen, small_grey()))
    assert c.ok
    assert c.native_gsd_m == pytest.approx(3.81, abs=0.02)  # z15: honest, not the 0.48 m it asked for
    assert c.items == ["World_Imagery z15"]
    assert max(seen) == 18


def test_only_placeholders_means_no_imagery(mock_ctx):
    c, _ = run(mock_ctx, server(0, [], small_grey()))
    assert not c.ok
    assert "placeholder" in c.reason


def test_placeholder_by_its_exact_bytes(monkeypatch):
    monkeypatch.setattr(esri, "PLACEHOLDER_SHA256", hashlib.sha256(BY_HASH).hexdigest())
    assert esri.is_placeholder(BY_HASH)
    assert esri.is_placeholder(small_grey())
    assert not esri.is_placeholder(jpeg(1))


def fake_source(name):
    async def fetch(ctx, lon, lat, size_m, px):
        return Chip(chip_id=name, lon=lon, lat=lat, size_m=size_m, px=px, gsd_m=size_m / px, source=name,
                    png_bytes=b"x", coverage=1.0)  # fmt: skip

    return fetch


@pytest.mark.parametrize(("on", "want"), [(True, "esri"), (False, "sentinel2")])
def test_router_uses_esri_only_with_the_setting_and_before_sentinel2(monkeypatch, mock_ctx, on, want):
    for name in ("esri", "sentinel2"):
        s = sources.SOURCES[name]
        monkeypatch.setitem(sources.SOURCES, name, sources.Source(name, s.areas, s.gsd_m, fake_source(name)))

    async def go():
        ctx = mock_ctx(lambda r: None, imagery_sources="esri,sentinel2", check_esri=on)
        try:
            return await imagery_chip(*SEDAN, size_m=400, px=64, ctx=ctx)
        finally:
            await ctx.aclose()

    assert asyncio.run(go()).source == want


def test_order_after_orthophotos_and_cbers():
    names = [s.name for s in sources.route(-47.9, -15.8, ["esri", "sentinel2", "cbers4a"])]
    assert names == ["cbers4a", "esri", "sentinel2"]
