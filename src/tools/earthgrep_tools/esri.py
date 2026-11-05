"""Esri World Imagery chips: where no NAIP or national orthophoto covers a point, before the Sentinel-2 fallback.

Linus's decision, 30 Oct 2026: non-commercial AC215 use, behind AGENT_CHECK_ESRI (ToolSettings.check_esri, off unless
set, on in infra/aws/app/dev.env); revisit before billing starts (docs/imagery.md). One chip's tiles per query, never
bulk, and chips only stay in the tools' 24 h chip cache like every other source.

The chip is cut from the tiles of the zoom that matches its pixel size. Esri answers tiles it has no picture for with
one grey "Map data not yet available" JPEG (the same bytes at every zoom and place, see the frontend's
lib/imageryFill.ts): then the chip steps down a zoom, and when even a zoom as coarse as Sentinel-2 has none, it reports
no imagery and the router goes on. native_gsd_m is the ground size of a tile pixel at the zoom used: the sharpest the
chip can be. Esri's own date for a place is not read, so `captured` stays None (no date in the prompt or the caps).

**A year** (`wayback_chip`, imagery_chip's `year`): Esri World Imagery Wayback, the archive of every World Imagery
release since Feb 2014 (same decision: per-query chips only). A release's name is not the photo's date (the "2017"
release near Worcester MA shows an April 2011 photo), so each release's metadata layer is asked for the real capture
date at the chip's centre (SRC_DATE, yyyymmdd), and a release counts only if that date is within models.year_window.
All checked live 5 Nov 2026: the release list (`wayback_config_url`: itemTitle with the release date, itemURL
.../tile/{num}/{level}/{row}/{col}, metadataLayerUrl), the metadata layers (layer k answers zoom 23 - k: layer 5 gave
the z18-19 photo, layer 6 the z14-17 one), and the tiles (a release that did not change a tile answers 301 to the one
that did; the sea answers 404).
"""

import asyncio
import hashlib
import io
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import ESRI_ATTRIBUTION, Chip, encode_rgb, in_year_window, year_window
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


async def _tile(ctx: ToolContext, z: int, x: int, y: int, base: str | None = None) -> bytes | None:
    """One tile (of World Imagery, or of the Wayback release at `base`); None for the placeholder or a missing tile."""
    s = ctx.settings
    async with ctx.semaphore("esri", s.esri_max_concurrency):
        try:
            r = await ctx.request("esri", "GET", f"{base or s.esri_tile_url}/{z}/{y}/{x}", timeout_s=s.esri_timeout_s)
        except ToolError as e:
            if e.status == 404:
                return None
            raise
    return None if is_placeholder(r.content) else r.content


async def _read(ctx: ToolContext, merc: Any, px: int, lat: float, base: str | None = None) -> tuple[Any, int] | None:
    """(RGBA chip, zoom) from the sharpest zoom with imagery on every tile of the chip, None if no zoom has."""
    z = zoom_for((merc[2] - merc[0]) / px, TILE_PX, MAX_ZOOM)
    while ground_res_m(z, lat) < COARSEST_M:
        xy, bounds, (cols, rows) = tiles_for(merc, z, TILE_PX)
        if len(xy) > MAX_TILES:
            z -= 1
            continue
        mid = xy[len(xy) // 2]
        probe = await _tile(ctx, z, *mid, base)  # one tile first: most places need several zooms' worth of grey skipped
        if probe is None:
            z -= 1
            continue
        rest = [t for t in xy if t != mid]
        got = dict(zip(rest, await asyncio.gather(*(_tile(ctx, z, x, y, base) for x, y in rest)), strict=True)) | {
            mid: probe
        }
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


def _base(cid: str, lon: float, lat: float, size_m: float, px: int) -> dict[str, Any]:
    return {
        "chip_id": cid, "lon": lon, "lat": lat, "size_m": float(size_m), "px": px, "gsd_m": size_m / px,
        "source": "esri", "attribution": ESRI_ATTRIBUTION,
    }  # fmt: skip


async def _cut(ctx: ToolContext, merc: Any, px: int, lat: float, tiles: str | None = None) -> tuple[Any, int] | None:
    try:
        return await _read(ctx, merc, px, lat, tiles)
    except ToolError:
        raise
    except Exception as e:  # undecodable tile, reprojection errors
        raise ToolError("imagery", f"esri: {type(e).__name__}: {e}"[:400]) from e


async def _done(ctx: ToolContext, base: dict[str, Any], img: Any, z: int, item: str, captured: date | None) -> Chip:
    from earthgrep_tools.imagery import _store

    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    c = Chip(
        **base, png_bytes=encode_rgb(rgb), native_gsd_m=round(ground_res_m(z, base["lat"]), 2), items=[item],
        coverage=round(float(alpha.mean()), 4), captured=captured,
    )  # fmt: skip
    await _store(ctx, c)
    return c


async def _none(ctx: ToolContext, base: dict[str, Any], reason: str) -> Chip:
    from earthgrep_tools.imagery import _store

    c = Chip(**base, reason=reason)
    await _store(ctx, c)
    return c


async def chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    """A chip from Esri World Imagery; Chip with a reason when it has only the placeholder here."""
    from earthgrep_tools.imagery import chip_square, get_chip

    cid = key_hash("esri", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px))
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base = _base(cid, lon, lat, size_m, px)
    got = await _cut(ctx, chip_square(lon, lat, size_m)[0], px, lat)
    if got is None:
        return await _none(ctx, base, "esri: no imagery at this point (placeholder tiles)")
    return await _done(ctx, base, got[0], got[1], f"World_Imagery z{got[1]}", None)


# ---- Wayback: the release whose photo at the point is from the year asked for ------------------------------------


@dataclass(frozen=True)
class Release:
    num: int  # the release number in its tile URL (not in date order)
    day: date  # the release date (its title: "World Imagery (Wayback 2014-02-20)")
    tiles: str  # .../MapServer/tile/{num}: + /{z}/{y}/{x}
    metadata: str  # .../World_Imagery_Metadata_2014_r01/MapServer


_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")


def parse_releases(config: dict[str, Any]) -> list[Release]:
    """The releases of waybackconfig.json, oldest first; entries without a date, tile URL or metadata are skipped."""
    out = []
    for num, v in config.items():
        m, url, meta = _DAY.search(str(v.get("itemTitle", ""))), str(v.get("itemURL", "")), v.get("metadataLayerUrl")
        if m and "/{level}" in url and meta and str(num).isdigit():
            out.append(Release(int(num), date.fromisoformat(m[1]), url.split("/{level}")[0], str(meta).rstrip("/")))
    return sorted(out, key=lambda r: (r.day, r.num))


async def releases(ctx: ToolContext) -> list[Release]:
    s = ctx.settings
    key = key_hash("wayback-config", s.wayback_config_url)
    hit = await ctx.cache.get_json("esri", key)
    if hit is None:
        async with ctx.semaphore("esri", s.esri_max_concurrency):
            hit = (await ctx.request("esri", "GET", s.wayback_config_url, timeout_s=s.esri_timeout_s)).json()
        await ctx.cache.set_json("esri", key, hit)
    return parse_releases(hit)


def metadata_layer(z: int) -> int:
    """A release's metadata layer for map zoom z: layer 0 is the 1.9 cm one (z23), layer 13 the 150 m one."""
    return max(0, min(13, 23 - z))


async def captured_at(ctx: ToolContext, rel: Release, z: int, lon: float, lat: float) -> date | None:
    """The capture date of the release's photo at the point and zoom (SRC_DATE), None where it has none."""
    s = ctx.settings
    layer = metadata_layer(z)
    key = key_hash("wayback-date", rel.metadata, layer, round(lon, 6), round(lat, 6))
    hit = await ctx.cache.get_json("esri", key)
    if hit is None:
        params = {
            "geometry": f"{lon:.6f},{lat:.6f}", "geometryType": "esriGeometryPoint", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects", "outFields": "SRC_DATE", "returnGeometry": "false", "f": "json",
        }  # fmt: skip
        async with ctx.semaphore("esri", s.esri_max_concurrency):
            r = await ctx.request(
                "esri", "GET", f"{rel.metadata}/{layer}/query", params=params, timeout_s=s.esri_timeout_s
            )
        d = r.json()
        if "error" in d:  # ArcGIS answers errors with HTTP 200
            raise ToolError("esri", f"wayback metadata: {str(d['error'])[:200]}")
        feats = d.get("features") or []
        hit = {"src_date": (feats[0].get("attributes") or {}).get("SRC_DATE") if feats else None}
        await ctx.cache.set_json("esri", key, hit)
    v = str(hit.get("src_date") or "")
    try:
        return date(int(v[:4]), int(v[4:6]), int(v[6:8])) if len(v) == 8 else None
    except ValueError:
        return None


async def pick_release(
    ctx: ToolContext, rels: list[Release], z: int, lon: float, lat: float, year: int
) -> tuple[Release, date] | None:
    """The release whose photo at the point is nearest `year` within year_window, with that photo's date. Releases
    from before the window cannot hold a photo from it. A binary search for the first release with a photo from
    `year` or later, then that release and the one before it: ~8 metadata queries for ~200 releases. It assumes the
    photo at a point does not get older from one release to the next (Esri replaces photos with newer ones) [verify]:
    where that fails a release may be missed (the router then goes on to Sentinel-2), but the date a chip reports is
    always the one read for its release."""
    cands = [r for r in rels if r.day >= year_window(year)[0]]
    seen: dict[int, date | None] = {}

    async def at(i: int) -> date | None:
        if i not in seen:
            seen[i] = await captured_at(ctx, cands[i], z, lon, lat)
        return seen[i]

    a, b = 0, len(cands)
    while a < b:
        m = (a + b) // 2
        d = await at(m)
        if d is not None and d.year >= year:
            b = m
        else:
            a = m + 1
    best: tuple[Release, date] | None = None
    for i in (a, a - 1):
        if 0 <= i < len(cands):
            d = await at(i)
            if d is None or not in_year_window(d, year):
                continue
            if best is None or abs(d.year - year) < abs(best[1].year - year):
                best = (cands[i], d)
    return best


async def wayback_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    """A chip from the Wayback release whose photo at the point was taken within a year of `year`; `captured` is that
    photo's date. Chip with a reason when no release has one."""
    from earthgrep_tools.imagery import chip_square, get_chip

    cid = key_hash("wayback", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), year)
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base = _base(cid, lon, lat, size_m, px)
    lo, hi = year_window(year)
    merc, _ = chip_square(lon, lat, size_m)
    z0 = zoom_for((merc[2] - merc[0]) / px, TILE_PX, MAX_ZOOM)
    pick = await pick_release(ctx, await releases(ctx), z0, lon, lat, year)
    if pick is None:
        return await _none(ctx, base, f"esri wayback: no release with a photo from {lo.year}-{hi.year} here")
    rel, captured = pick
    got = await _cut(ctx, merc, px, lat, rel.tiles)
    if got is None:
        return await _none(ctx, base, f"esri wayback {rel.day}: no imagery at this point (placeholder tiles)")
    img, z = got
    if z != z0:  # a coarser zoom than the one whose date was read can show another photo
        captured = await captured_at(ctx, rel, z, lon, lat)
        if captured is None or not in_year_window(captured, year):
            return await _none(ctx, base, f"esri wayback {rel.day}: the photo at zoom {z} is from {captured}")
    return await _done(ctx, base, img, z, f"Wayback {rel.day.isoformat()} (release {rel.num}) z{z}", captured)
