"""CBERS-4A WPM chips for Brazil: the imagery router's 2 m source between the orthophotos and Sentinel-2 (sources.py).

CBERS-4A (China-Brazil Earth Resources Satellite) WPM pan-sharpened true colour, published by INPE's Brazil Data
Cube under CC BY 4.0 (commercial use allowed, with the credit line below). Checked 27 Oct 2026
(Project/imagery-tests/ortho-config.json, cbers-item-*.json):

- STAC `https://data.inpe.br/bdc/stac/v1`, collection `CB4A-WPM-PCA-FUSED-1`; items carry two assets, `tci` (the
  RGB COG) and `thumbnail`, no projection fields and `eo:cloud_cover` null, so the search cannot rank by cloud.
- `tci`: uint8, 3 bands, nodata 0, already 8-bit display colour (no stretch), the scene's UTM zone (e.g. EPSG:32723
  in Sao Paulo), 2 m pixels, overviews x2 ... x128, 512 px blocks. Its colour-interpretation tags are wrong
  (gray/undefined): bands are R, G, B by position, which is how naip.read_rgba reads them.

Per chip: one STAC search (cached 24 h) for scenes over the square from the last `cbers_lookback_days`, newest first;
the CRS of each scene is read from its COG header (cached per process). Clouds are screened per pixel: bright and
grey pixels (every band >= `cbers_cloud_min`, spread <= CLOUD_SPREAD) count as no data, so a cloudy chip is filled
from the next older scene (at most naip.MAX_ITEMS) and, if still under `imagery_min_coverage`, the router goes on to
Sentinel-2. The rule also blanks white sand, salt flats and white roofs; on those the router falls back too.
"""

import asyncio
import io
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

import numpy as np

from earthgrep_tools import naip
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import BBox, Chip

RES = 2.0
CLOUD_SPREAD = 30  # max - min over the bands of a cloud pixel (clouds are grey)
ATTRIBUTION = "CBERS-4A WPM {year}, INPE / Brazil Data Cube (CC BY 4.0)"


@dataclass(frozen=True)
class CbersItem:
    id: str
    href: str  # https URL of the tci COG, or a local path (tests)
    bbox: tuple[float, float, float, float]
    captured: date
    epsg: int = 0  # 0 until read from the COG header
    res: float = RES


def search_body(wgs: BBox, start: date, collection: str, limit: int = 20) -> dict[str, Any]:
    w, s, e, n = wgs
    return {
        "collections": [collection],
        "intersects": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
        "datetime": f"{start.isoformat()}T00:00:00Z/..",
        "limit": limit,
    }


def since(today: date, lookback_days: int) -> date:
    """Start of the search window, on the first of a month so that chip ids stay the same for a month."""
    return (today - timedelta(days=lookback_days)).replace(day=1)


def parse_items(fc: dict[str, Any]) -> list[CbersItem]:
    """CbersItems of a STAC FeatureCollection, newest first, skipping features without a tci asset."""
    out = []
    for f in fc.get("features", []):
        p = f.get("properties", {})
        href = (f.get("assets", {}).get("tci") or {}).get("href")
        if not href or not f.get("bbox") or not p.get("datetime"):
            continue
        out.append(
            CbersItem(
                id=f["id"],
                href=href,
                bbox=tuple(float(v) for v in f["bbox"][:4]),  # ty: ignore[invalid-argument-type]
                captured=date.fromisoformat(p["datetime"][:10]),
            )
        )
    return sorted(out, key=lambda i: (-i.captured.toordinal(), i.id))


def mask_clouds(rgba: np.ndarray | None, cloud_min: int) -> np.ndarray | None:
    """The layer with bright grey (cloud) pixels set to no data."""
    if rgba is None:
        return None
    rgb = rgba[..., :3].astype(np.int16)
    cloud = (rgb.min(axis=-1) >= cloud_min) & (rgb.max(axis=-1) - rgb.min(axis=-1) <= CLOUD_SPREAD)
    out = rgba.copy()
    out[cloud] = 0
    return out


@lru_cache(maxsize=4096)
def _epsg_of(href: str) -> int:
    """EPSG code of a COG, from its header (one range read; GDAL keeps the header for the pixel read)."""
    import rasterio

    with rasterio.Env(**naip.GDAL_ENV), rasterio.open(naip._open_path(href, None)) as ds:
        if ds.crs is None or ds.crs.to_epsg() is None:
            raise ValueError(f"{href} has no EPSG code")
        return int(ds.crs.to_epsg())


def _read_one(item: CbersItem, merc: BBox, px: int, timeout_s: float, cloud_min: int) -> np.ndarray | None:
    if not item.epsg:
        item = replace(item, epsg=_epsg_of(item.href))
    return mask_clouds(naip.read_rgba(item, merc, px, None, timeout_s), cloud_min)


async def _scenes(ctx: ToolContext, wgs: BBox, start: date) -> list[CbersItem]:
    s = ctx.settings
    body = search_body(wgs, start, s.cbers_collection)
    key = key_hash("cbers-search", s.cbers_stac_url, body)
    hit = await ctx.cache.get_json("cbers", key)
    if hit is None:
        async with ctx.semaphore("cbers", s.cbers_max_concurrency):
            r = await ctx.request("cbers", "POST", f"{s.cbers_stac_url}/search", json=body, timeout_s=s.cbers_timeout_s)
        hit = {"features": r.json().get("features", [])}
        await ctx.cache.set_json("cbers", key, hit)
    return [i for i in parse_items(hit) if naip.coverage(wgs, i.bbox) > 0]


async def _read(ctx: ToolContext, items: Sequence[CbersItem], merc: BBox, px: int) -> list[Any]:
    loop = asyncio.get_running_loop()
    pool = naip.read_pool(ctx.settings.naip_read_threads)
    s = ctx.settings

    async def one(item: CbersItem) -> Any:
        try:
            return await loop.run_in_executor(pool, _read_one, item, merc, px, s.cbers_timeout_s, s.cbers_cloud_min)
        except Exception as e:  # GDAL/network errors after GDAL's own retries
            raise ToolError("imagery", f"reading CBERS-4A imagery failed: {type(e).__name__}: {e}"[:400]) from e

    return list(await asyncio.gather(*(one(i) for i in items)))


async def chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, today: date | None = None) -> Chip:
    """A CBERS-4A chip of size_m around (lon, lat), px x px; Chip with a reason when no clear scene covers it."""
    from PIL import Image

    from earthgrep_tools.imagery import _store, chip_square, get_chip

    s = ctx.settings
    start = since(today or date.today(), s.cbers_lookback_days)
    cid = key_hash("cbers", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), start, s.cbers_cloud_min)
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    base: dict[str, Any] = {
        "chip_id": cid,
        "lon": lon,
        "lat": lat,
        "size_m": float(size_m),
        "px": px,
        "gsd_m": size_m / px,
        "source": "cbers4a",
        "attribution": ATTRIBUTION.format(year=start.year),
    }
    merc, wgs = chip_square(lon, lat, size_m)
    order = await _scenes(ctx, wgs, start)
    none = f"no clear CBERS-4A scene since {start.isoformat()} at this point"
    img, used, layers = None, [], []
    for k in range(min(len(order), naip.MAX_ITEMS)):  # newest first; older scenes fill clouds and edges
        layers += await _read(ctx, order[k : k + 1], merc, px)
        img, used = naip.mosaic(layers)
        if img is not None and (img[..., 3] > 0).mean() >= naip.FULL:
            break
    if img is None:
        c = Chip(**base, reason=none)
        await _store(ctx, c)
        return c
    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb, "RGB").save(buf, format="PNG")
    first = order[used[0]]
    c = Chip(
        **base | {"attribution": ATTRIBUTION.format(year=first.captured.year)},
        png_bytes=buf.getvalue(),
        captured=first.captured,
        native_gsd_m=RES,
        items=[order[k].id for k in used],
        coverage=round(float(alpha.mean()), 4),
    )
    await _store(ctx, c)
    return c
