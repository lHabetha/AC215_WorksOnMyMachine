"""Esri World Imagery chips: where no NAIP or national orthophoto covers a point, before the Sentinel-2 fallback.

Linus's decision, 30 Oct 2026: non-commercial AC215 use, behind AGENT_CHECK_ESRI (ToolSettings.check_esri, off unless
set, on in infra/aws/app/dev.env); revisit before billing starts (docs/imagery.md). One chip's tiles per query, never
bulk, and chips only stay in the tools' 24 h chip cache like every other source.

The chip is cut from the tiles of the zoom that matches its pixel size. Esri answers tiles it has no picture for with
one grey "Map data not yet available" JPEG (the same bytes at every zoom and place, see the frontend's
lib/imageryFill.ts): then the chip steps down a zoom, and when even a zoom as coarse as Sentinel-2 has none, it reports
no imagery and the router goes on. native_gsd_m is the ground size of a tile pixel at the zoom used: the sharpest the
chip can be. Esri's own date for a place is not read, so `captured` stays None (no date in the prompt or the caps).
"""

import asyncio
import hashlib
import io
import math
from typing import Any

import numpy as np

from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import ESRI_ATTRIBUTION, Chip, encode_rgb
from earthgrep_tools.ogc import decode, tiles_for, warp, zoom_for

TILE_PX = 256
MAX_ZOOM = 19
MAX_TILES = 36  # one chip: 900 m at 512 px needs 25 tiles at the zoom that matches it
MERC_RES_Z0 = 156_543.03392  # Web Mercator metres per pixel at zoom 0
COARSEST_M = 8.0  # stop stepping down here: Sentinel-2 (10 m) is as good and has a date
PLACEHOLDER_BYTES = 2521
PLACEHOLDER_SHA256 = "9eafd300d61393184a4abc1d458564cfd1cd9b6f9c4e9c74687045c0a0e5b858"
PLACEHOLDER_GREY = 204


def ground_res_m(z: int, lat: float) -> float:
    return MERC_RES_Z0 / 2**z * math.cos(math.radians(lat))


def is_placeholder(data: bytes) -> bool:
    """The grey tile by its bytes; a small tile that is not is checked for a flat grey border (a changed one)."""
    if len(data) == PLACEHOLDER_BYTES and hashlib.sha256(data).hexdigest() == PLACEHOLDER_SHA256:
        return True
    if len(data) >= 4096:
        return False
    from PIL import Image

    a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    return bool(
        (np.abs(edge[:, 0] - PLACEHOLDER_GREY) <= 3).all()
        and (np.abs(edge[:, 1] - edge[:, 0]) <= 2).all()
        and (np.abs(edge[:, 2] - edge[:, 0]) <= 2).all()
    )


async def _tile(ctx: ToolContext, z: int, x: int, y: int) -> bytes | None:
    """One tile; None for the placeholder or a tile Esri does not have."""
    s = ctx.settings
    async with ctx.semaphore("esri", s.esri_max_concurrency):
        try:
            r = await ctx.request("esri", "GET", f"{s.esri_tile_url}/{z}/{y}/{x}", timeout_s=s.esri_timeout_s)
        except ToolError as e:
            if e.status == 404:
                return None
            raise
    return None if is_placeholder(r.content) else r.content


async def _read(ctx: ToolContext, merc: Any, px: int, lat: float) -> tuple[Any, int] | None:
    """(RGBA chip, zoom) from the sharpest zoom with imagery on every tile of the chip, None if no zoom has."""
    z = zoom_for((merc[2] - merc[0]) / px, TILE_PX, MAX_ZOOM)
    while ground_res_m(z, lat) < COARSEST_M:
        xy, bounds, (cols, rows) = tiles_for(merc, z, TILE_PX)
        if len(xy) > MAX_TILES:
            z -= 1
            continue
        mid = xy[len(xy) // 2]
        probe = await _tile(ctx, z, *mid)  # one tile first: most places need several zooms' worth of grey skipped
        if probe is None:
            z -= 1
            continue
        rest = [t for t in xy if t != mid]
        got = dict(zip(rest, await asyncio.gather(*(_tile(ctx, z, x, y) for x, y in rest)), strict=True)) | {mid: probe}
        images = {t: decode(v) for t, v in got.items() if v}
        if len(images) < len(xy) or any(v is None for v in images.values()):  # part grey or blank: one zoom coarser
            z -= 1
            continue
        block = np.zeros((rows * TILE_PX, cols * TILE_PX, 4), np.uint8)
        x0, y0 = xy[0]
        for (x, y), image in images.items():
            if image is not None:
                r, c = (y - y0) * TILE_PX, (x - x0) * TILE_PX
                block[r : r + TILE_PX, c : c + TILE_PX] = image
        return warp(block, bounds, 3857, merc, px), z
    return None


async def chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    """A chip from Esri World Imagery; Chip with a reason when it has only the placeholder here."""
    from earthgrep_tools.imagery import _store, chip_square, get_chip

    cid = key_hash("esri", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px))
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base: dict[str, Any] = {
        "chip_id": cid, "lon": lon, "lat": lat, "size_m": float(size_m), "px": px, "gsd_m": size_m / px,
        "source": "esri", "attribution": ESRI_ATTRIBUTION,
    }  # fmt: skip
    merc, _ = chip_square(lon, lat, size_m)
    try:
        got = await _read(ctx, merc, px, lat)
    except ToolError:
        raise
    except Exception as e:  # undecodable tile, reprojection errors
        raise ToolError("imagery", f"esri: {type(e).__name__}: {e}"[:400]) from e
    if got is None:
        c = Chip(**base, reason="esri: no imagery at this point (placeholder tiles)")
        await _store(ctx, c)
        return c
    img, z = got
    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    c = Chip(
        **base, png_bytes=encode_rgb(rgb), native_gsd_m=round(ground_res_m(z, lat), 2),
        items=[f"World_Imagery z{z}"], coverage=round(float(alpha.mean()), 4),
    )  # fmt: skip
    await _store(ctx, c)
    return c
