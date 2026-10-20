import asyncio
import io
import math
from datetime import date

import pytest
from PIL import Image

from earthgrep_tools import ToolError, get_chip, get_chip_png, imagery_chip
from earthgrep_tools.imagery import chip_square, coverage, item_info


def test_chips_from_recording(replay_ctx):
    """Recorded 20 Oct 2026 at 64 px: one item, a quarter-quad corner (4 items pasted), Anchorage (no NAIP)."""

    async def go():
        ctx = replay_ctx("naip", imagery_backend="pc_tiler")
        one = await imagery_chip(-71.16051, 42.11159, size_m=400, px=64, ctx=ctx)
        corner = await imagery_chip(-71.0625, 42.375, size_m=2000, px=64, ctx=ctx)
        none = await imagery_chip(-149.9, 61.2, size_m=400, px=64, ctx=ctx)
        n = len(ctx.transport.calls)
        again = await imagery_chip(-71.16051, 42.11159, size_m=400, px=64, ctx=ctx)
        assert len(ctx.transport.calls) == n  # served from the cache
        stored = await get_chip(one.chip_id, ctx)
        png = await get_chip_png(corner.chip_id, ctx)
        missing = await get_chip("nope", ctx)
        await ctx.aclose()
        return one, corner, none, again, stored, png, missing

    one, corner, none, again, stored, png, missing = asyncio.run(go())
    assert one.ok
    assert one.coverage == 1.0
    assert len(one.items) == 1
    assert Image.open(io.BytesIO(one.png_bytes)).size == (64, 64)
    assert one.captured
    assert one.captured.year >= 2018
    assert one.native_gsd_m in (0.3, 0.6, 1.0)
    assert one.gsd_m == 400 / 64
    assert "public domain" in one.attribution
    assert corner.ok
    assert len(corner.items) == 4
    assert corner.coverage == 1.0
    assert corner.captured == date(2023, 7, 7)
    assert not none.ok
    assert "no NAIP" in none.reason
    assert again == one
    assert stored == one
    assert png == corner.png_bytes
    assert missing is None
    assert len(one.chip_id) == 24
    assert one.chip_id != corner.chip_id


def test_item_info():
    assert item_info("ma_m_4207148_nw_19_030_20230707_20231116") == (date(2023, 7, 7), 0.3)
    assert item_info("ca_m_3411863_sw_11_060_20220511") == (date(2022, 5, 11), 0.6)
    assert item_info("weird") == (None, None)


def test_chip_square_is_square_on_the_ground():
    from pyproj import Geod

    merc, (w, s, e, n) = chip_square(-71.06, 42.36, 1000)
    assert math.isclose(merc[2] - merc[0], merc[3] - merc[1])
    g = Geod(ellps="WGS84")
    ew = g.inv(w, 42.36, e, 42.36)[2]
    ns = g.inv(-71.06, s, -71.06, n)[2]
    assert ew == pytest.approx(1000, rel=0.01)
    assert ns == pytest.approx(1000, rel=0.01)


def test_coverage():
    assert coverage((0, 0, 1, 1), (0, 0, 2, 2)) == 1.0
    assert coverage((0, 0, 1, 1), (0.5, 0, 2, 2)) == 0.5
    assert coverage((0, 0, 1, 1), (2, 2, 3, 3)) == 0.0


@pytest.mark.parametrize(
    ("kw", "msg"), [({"size_m": 50}, "size_m"), ({"px": 4000}, "px"), ({"lat": 95}, "coordinates")]
)
def test_imagery_input_errors(kw, msg):
    args = {"lon": -71.0, "lat": 42.0, "size_m": 400, "px": 512} | kw
    with pytest.raises(ToolError, match=msg):
        asyncio.run(imagery_chip(**args))
