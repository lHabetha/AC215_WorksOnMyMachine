"""Sentinel-2 L2A chips: the imagery router's global fallback (sources.py), 10 m true colour.

Copernicus Sentinel data are free, full and open, commercial use allowed, with the credit line in
models.S2_ATTRIBUTION. Coarse for 200 m chips (20 native pixels) but the only free imagery everywhere; the router
uses it where no sharper source covers the point (most of Canada, Alaska, Latin America outside Brazil and Uruguay).

1. **Scenes.** One STAC search per chip (cached 24 h) at Element 84 Earth Search (`s2_stac_url`, collection
   `sentinel-2-l2a`): scenes over the chip square from the last `s2_lookback_days` with at most `s2_max_cloud` %
   cloud on the whole tile, newest first.
2. **Choice.** Clouds are only known per 110 km tile, so the least cloudy bucket wins (0-5 %, 5-10 %, ...), then the
   newest scene; a chip that runs off its scene (tile edge, orbit edge) is filled from the next ones (at most 4).
3. **Read.** The `visual` asset (TCI: RGB uint8 COG in the tile's UTM zone, nodata 0, in s3://sentinel-cogs,
   us-west-2, read over HTTPS) with the same windowed read and Mercator reprojection as NAIP (naip.read_rgba).

**A year** (`chip(year=...)`, imagery_chip's `year`): scenes of that calendar year only, the least cloudy first (the
search sorts by eo:cloud_cover, checked live 5 Nov 2026 back to 2017), and within a cloud bucket the scene nearest
the local midsummer (1 Jul north of the equator, 1 Jan south), not the newest: fewer snow and leaf-off scenes.

Measured 27 Oct 2026 (imagery sourcing report, Project/imagery-tests/RESULTS.md): 161 chips/s from us-west-2, 17 from
a laptop, no rate limit or rate-limit headers seen in 500 requests.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from earthgrep_tools import naip
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError
from earthgrep_tools.models import S2_ATTRIBUTION, BBox, Chip, encode_rgb

COLLECTION = "sentinel-2-l2a"
RES = 10.0
CLOUD_BUCKET = 5.0  # % cloud steps between which the newer scene wins


@dataclass(frozen=True)
class S2Item:
    id: str
    href: str  # https URL of the visual (TCI) COG, or a local path (tests)
    bbox: tuple[float, float, float, float]
    captured: date
    epsg: int
    cloud: float  # eo:cloud_cover of the whole tile, %
    res: float = RES


def since(today: date, lookback_days: int) -> date:
    """Start of the search window, on the first of a month so that chip ids stay the same for a month."""
    d = today - timedelta(days=lookback_days)
    return d.replace(day=1)


def search_body(wgs: BBox, start: date, max_cloud: float, limit: int = 50, end: date | None = None) -> dict[str, Any]:
    """Scenes since `start`, newest first; with `end`, scenes from start to end, least cloudy first."""
    w, s, e, n = wgs
    stop = f"{end.isoformat()}T23:59:59Z" if end else ".."
    field, order = ("properties.eo:cloud_cover", "asc") if end else ("properties.datetime", "desc")
    return {
        "collections": [COLLECTION],
        "intersects": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
        "datetime": f"{start.isoformat()}T00:00:00Z/{stop}",
        "query": {"eo:cloud_cover": {"lte": max_cloud}},
        "sortby": [{"field": field, "direction": order}],
        "limit": limit,
    }


def _epsg(props: dict[str, Any]) -> int | None:
    if props.get("proj:epsg"):
        return int(props["proj:epsg"])
    code = str(props.get("proj:code") or "")  # STAC projection extension v2: "EPSG:32633"
    return int(code.split(":")[1]) if code.upper().startswith("EPSG:") else None


def parse_items(fc: dict[str, Any]) -> list[S2Item]:
    """S2Items of a STAC FeatureCollection, skipping features without a visual asset or a projection."""
    out = []
    for f in fc.get("features", []):
        p = f.get("properties", {})
        href = (f.get("assets", {}).get("visual") or {}).get("href")
        epsg = _epsg(p) or _epsg(f.get("assets", {}).get("visual") or {})
        if not href or not epsg or not f.get("bbox") or not p.get("datetime"):
            continue
        out.append(
            S2Item(
                id=f["id"],
                href=href,
                bbox=tuple(float(v) for v in f["bbox"][:4]),  # ty: ignore[invalid-argument-type]
                captured=date.fromisoformat(p["datetime"][:10]),
                epsg=epsg,
                cloud=float(p.get("eo:cloud_cover") or 0.0),
            )
        )
    return out


def rank(items: Sequence[S2Item], wgs: BBox, near: date | None = None) -> list[S2Item]:
    """Scenes over the chip in reading order: whole-chip scenes before partial ones, then the least cloudy bucket,
    then newest (or, with `near`, the scene nearest that day)."""
    over = [i for i in items if naip.coverage(wgs, i.bbox) > 0]
    return sorted(
        over,
        key=lambda i: (
            naip.coverage(wgs, i.bbox) < naip.FULL,
            int(i.cloud // CLOUD_BUCKET),
            abs(i.captured.toordinal() - near.toordinal()) if near else -i.captured.toordinal(),
            i.id,
        ),
    )


async def _scenes(ctx: ToolContext, wgs: BBox, start: date, end: date | None = None) -> list[S2Item]:
    s = ctx.settings
    body = search_body(wgs, start, s.s2_max_cloud, end=end)
    key = key_hash("s2-search", s.s2_stac_url, body)
    hit = await ctx.cache.get_json("s2", key)
    if hit is None:
        async with ctx.semaphore("s2", s.s2_max_concurrency):
            r = await ctx.request("s2", "POST", f"{s.s2_stac_url}/search", json=body, timeout_s=s.s2_timeout_s)
        hit = r.json()
        await ctx.cache.set_json("s2", key, {"features": hit.get("features", [])})
    return parse_items(hit)


async def _read(ctx: ToolContext, items: Sequence[S2Item], merc: BBox, px: int) -> list[Any]:
    loop = asyncio.get_running_loop()
    pool = naip.read_pool(ctx.settings.naip_read_threads)

    async def one(item: S2Item) -> Any:
        try:
            return await loop.run_in_executor(pool, naip.read_rgba, item, merc, px, None, ctx.settings.s2_timeout_s)
        except Exception as e:  # GDAL/network errors after GDAL's own retries
            raise ToolError("imagery", f"reading Sentinel-2 imagery failed: {type(e).__name__}: {e}"[:400]) from e

    return list(await asyncio.gather(*(one(i) for i in items)))


async def chip(
    ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, today: date | None = None, year: int | None = None
) -> Chip:
    """A Sentinel-2 true-colour chip of size_m around (lon, lat), px x px, from the last s2_lookback_days or, with
    `year`, from that calendar year; Chip with a reason when no scene fits."""
    import numpy as np

    from earthgrep_tools.imagery import _store, chip_square, get_chip

    s = ctx.settings
    start = date(year, 1, 1) if year else since(today or date.today(), s.s2_lookback_days)
    end = date(year, 12, 31) if year else None
    near = (date(year, 7, 1) if lat >= 0 else date(year, 1, 1)) if year else None
    cid = key_hash("s2", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), start, s.s2_max_cloud)
    if year:
        cid = key_hash("s2-year", cid, year)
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
        "source": "sentinel2",
        "attribution": "Copernicus Sentinel data (Sentinel-2 L2A)",
    }
    merc, wgs = chip_square(lon, lat, size_m)
    order = rank(await _scenes(ctx, wgs, start, end), wgs, near)
    when = f"in {year}" if year else f"since {start.isoformat()}"
    none = f"no Sentinel-2 scene with at most {s.s2_max_cloud:.0f} % cloud {when} at this point"
    if not order:
        c = Chip(**base, reason=none)
        await _store(ctx, c)
        return c
    layers = await _read(ctx, order[:1], merc, px)
    img, used = naip.mosaic(layers)
    if img is None or (img[..., 3] > 0).mean() < naip.FULL:
        more = order[1 : naip.MAX_ITEMS]
        layers = layers + await _read(ctx, more, merc, px)
        img, used = naip.mosaic(layers)
    if img is None:
        c = Chip(**base, reason=none)
        await _store(ctx, c)
        return c
    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    first = order[used[0]]
    c = Chip(
        **base | {"attribution": S2_ATTRIBUTION.format(year=first.captured.year)},
        png_bytes=encode_rgb(rgb),
        captured=first.captured,
        native_gsd_m=RES,
        items=[order[k].id for k in used],
        coverage=round(float(alpha.mean()), 4),
    )
    await _store(ctx, c)
    return c
