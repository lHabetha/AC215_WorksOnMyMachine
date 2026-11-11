"""imagery_chip: aerial and satellite chips through the imagery router (sources.py), and the NAIP source.

imagery_chip validates the request and lets the router pick the source (NAIP in the US, Sentinel-2 elsewhere, more
sources by country in docs/imagery.md). The rest of this module is the NAIP source (USDA FSA, public domain, hosted
by Microsoft Planetary Computer), `naip_chip`, with two backends, chosen by EARTHGREP_IMAGERY_BACKEND
(ToolSettings.imagery_backend):
- `direct` (default since 20 Oct 2026): windowed reads of the NAIP COGs straight from the blob store, with a local
  footprint index; no per-request API, so no per-IP rate limit (naip.py; numbers in docs/ms2/imagery.md). If the
  index cannot be loaded, the chip falls back to `pc_tiler` (logged once per process).
- `pc_tiler`: the Planetary Computer data API, below. It answers bursts with 403 "rate limit" per IP.

Both return the same Chip for the same square (Web Mercator, north up, px x px) and cache it by chip_id for 24 h.

pc_tiler method (chosen 20 Oct 2026 after measuring three; numbers in docs/ms2/tools.md):
  1. Register ONE mosaic search once (`POST /mosaic/register`: collection naip, datetime >= naip_since, newest
     first). Its id is a hash of the search, so it is stable; it is cached 24 h and re-registered on a 404.
  2. Per chip, `GET /mosaic/{id}/point/{lon},{lat}/assets` lists the NAIP items over the centre (~0.2 s, served from
     the registered search: no STAC /search call, which is what throttled the atlas run on 17 Oct). Planetary
     Computer dropped the older `/mosaic/{id}/{lon},{lat}/assets` route (404 for every point, seen 2 Nov 2026), so
     with that route every chip on this backend failed and the router fell through to Esri or Sentinel-2.
  3. `GET /item/bbox/...png` crops the chosen item server-side to the chip square in Web Mercator (~0.9 s for 512 px
     at any size from 200 m to 2 km). Planetary Computer reads the COG next to the data, so nothing large crosses
     the Atlantic (the NAIP blobs are in West Europe; direct COG reads from here took 1-10 s per 400 m chip and
     15-75 s per 2 km chip).
  4. A chip that runs off its item (NAIP items are ~6 x 7 km quarter quads) comes back partly transparent; the items
     at the chip corners are then cropped too and pasted under it, newest first.
No SAS token is needed (the data API signs its own reads), so no token is handed to anyone (PC terms: tokens are
not transferable). Chips are cached by chip_id (hash of the parameters and the mosaic search) for 24 h, so the
API can serve them at /api/v1/chips/{chip_id} with get_chip_png().
"""

import asyncio
import io
import math
import re
import time
from datetime import date
from typing import Any

from earthgrep.runlog import get_logger
from earthgrep_tools import naip
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import BBox, Chip, encode_rgb, in_year_window, year_window
from earthgrep_tools.naip import FULL, coverage

log = get_logger("tools")

MIN_SIZE_M, MAX_SIZE_M = 200.0, 4000.0  # 4 km since 10 Nov 2026 (agents E3: large outlines); tiles step out past 16
MIN_PX, MAX_PX = 64, 1024
# NAIP item id: <st>_m_<quad>_<qq>_<utm>_<gsd cm, 3 digits>_<acquired yyyymmdd>[_<processed yyyymmdd>]
_ITEM = re.compile(r"_(\d{3})_(\d{8})(?:_\d{8})?$")


def item_info(item_id: str) -> tuple[date | None, float | None]:
    """(acquisition date, native gsd in m) parsed from a NAIP item id, (None, None) if it does not match."""
    m = _ITEM.search(item_id)
    if not m:
        return None, None
    d = m[2]
    try:
        return date(int(d[:4]), int(d[4:6]), int(d[6:])), int(m[1]) / 100
    except ValueError:
        return None, int(m[1]) / 100


def chip_square(lon: float, lat: float, size_m: float) -> tuple[BBox, BBox]:
    """The chip square as (Web Mercator bbox, WGS84 bbox). Mercator is conformal: a square there is a square on
    the ground, its edge scaled by 1/cos(lat)."""
    r = 6378137.0
    x = math.radians(lon) * r
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * r
    h = size_m / 2 / math.cos(math.radians(lat))
    merc = (x - h, y - h, x + h, y + h)

    def inv(mx: float, my: float) -> tuple[float, float]:
        return math.degrees(mx / r), math.degrees(2 * math.atan(math.exp(my / r)) - math.pi / 2)

    w, s = inv(merc[0], merc[1])
    e, n = inv(merc[2], merc[3])
    return merc, (w, s, e, n)


def chip_id_for(lon: float, lat: float, size_m: float, px: int, search: str) -> str:
    return key_hash("naip", round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px), search)


def _search_body(since: str) -> dict[str, Any]:
    return {
        "collections": ["naip"],
        "filter-lang": "cql2-json",
        "filter": {"op": ">=", "args": [{"property": "datetime"}, f"{since}T00:00:00Z"]},
        "sortby": [{"field": "datetime", "direction": "desc"}],
    }


async def mosaic_search_id(ctx: ToolContext, refresh: bool = False) -> str:
    s = ctx.settings
    body = _search_body(s.naip_since)
    key = key_hash("naip-search", body)
    if not refresh:
        hit = await ctx.cache.get("naip", key)
        if hit:
            return hit.decode()
    async with ctx.semaphore("pc", s.pc_max_concurrency):
        r = await ctx.request("pc", "POST", f"{s.pc_data_url}/mosaic/register", json=body, timeout_s=120)
    sid = r.json()["searchid"]
    await ctx.cache.set("naip", key, sid.encode())
    return sid


async def _assets(ctx: ToolContext, sid: str, lon: float, lat: float) -> list[dict[str, Any]]:
    """NAIP items over the point, newest first (cached: points repeat when chips are re-cut)."""
    s = ctx.settings
    key = key_hash("assets", sid, round(lon, 6), round(lat, 6))
    hit = await ctx.cache.get_json("naip", key)
    if hit is not None:
        return hit
    async with ctx.semaphore("pc", s.pc_max_concurrency):
        r = await ctx.request(
            "pc", "GET", f"{s.pc_data_url}/mosaic/{sid}/point/{lon:.6f},{lat:.6f}/assets", timeout_s=s.pc_timeout_s
        )
    items = [{"id": i["id"], "bbox": i.get("bbox")} for i in r.json()]
    await ctx.cache.set_json("naip", key, items)
    return items


async def _crop(ctx: ToolContext, item_id: str, merc: BBox, px: int) -> Any:
    """RGBA uint8 array (px, px, 4) of the item cropped to the Mercator bbox; alpha 0 outside the item."""
    import numpy as np
    from PIL import Image

    s = ctx.settings
    b = ",".join(f"{v:.2f}" for v in merc)
    async with ctx.semaphore("pc", s.pc_max_concurrency):
        r = await ctx.request(
            "pc",
            "GET",
            f"{s.pc_data_url}/item/bbox/{b}/{px}x{px}.png",
            params={
                "collection": "naip",
                "item": item_id,
                "assets": "image",
                "asset_bidx": "image|1,2,3",
                "coord_crs": "EPSG:3857",
                "dst_crs": "EPSG:3857",
            },
            timeout_s=s.pc_timeout_s,
        )
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))


def _year(item_id: str) -> int:
    d = item_info(item_id)[0]
    return d.year if d else 0


MIN_YEAR = 2010  # oldest year a chip can be asked for (the searches cover 2017-2025)


async def imagery_chip(
    lon: float,
    lat: float,
    size_m: float = 400,
    px: int = 512,
    ctx: ToolContext | None = None,
    year: int | None = None,
) -> Chip:
    """A north-up RGB chip of size_m x size_m on the ground around (lon, lat), px x px PNG, from the sharpest source
    that covers the point (sources.py). With `year`, only an image captured within a year of it (models.year_window:
    NAIP of that time, Esri Wayback, Sentinel-2 of that year). No coverage -> Chip with png_bytes None and a reason."""
    ctx = resolve(ctx)
    if not (MIN_SIZE_M <= size_m <= MAX_SIZE_M):
        raise ToolError("imagery", f"size_m must be {MIN_SIZE_M:.0f}-{MAX_SIZE_M:.0f} m, got {size_m}")
    if not (MIN_PX <= px <= MAX_PX):
        raise ToolError("imagery", f"px must be {MIN_PX}-{MAX_PX}, got {px}")
    if not (-180 <= lon <= 180 and -85 <= lat <= 85):
        raise ToolError("imagery", f"bad coordinates lon={lon} lat={lat}")
    if year is not None and not (MIN_YEAR <= year <= date.today().year):
        raise ToolError("imagery", f"year must be {MIN_YEAR}-{date.today().year}, got {year}")
    from earthgrep_tools.sources import routed_chip

    if year is None:
        return await routed_chip(ctx, lon, lat, size_m, px)
    return await routed_chip(ctx, lon, lat, size_m, px, year)


async def naip_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int | None = None) -> Chip:
    """The NAIP source: a chip from NAIP alone (outside the US, or no NAIP since naip_since -> Chip with a reason).
    With `year`: from the campaign nearest that year within models.year_window (_year_chip)."""
    if year is not None:
        return await _year_chip(ctx, lon, lat, size_m, px, year)
    if ctx.settings.imagery_backend == "direct":
        index = await _direct_index(ctx)
        if index is not None:
            return await _direct_chip(ctx, index, lon, lat, size_m, px)
    return await _tiler_chip(ctx, lon, lat, size_m, px)


def _no_imagery(since: str) -> str:
    return f"no NAIP imagery since {since} at this point (NAIP covers the contiguous US; not Alaska or the territories)"


# ---- backend direct (naip.py) ------------------------------------------------------------------------------------

_direct_failed_at: float | None = None  # monotonic time of the last failed index load (then pc_tiler for a while)
DIRECT_RETRY_S = 300.0
_use_token = False  # set once the blob store refused an anonymous read (naip_sas="auto")


async def _direct_index(ctx: ToolContext) -> naip.NaipIndex | None:
    """The footprint index, loaded once per process; None (-> pc_tiler) if it cannot be loaded, retried after
    DIRECT_RETRY_S."""
    global _direct_failed_at
    if _direct_failed_at is not None and time.monotonic() - _direct_failed_at < DIRECT_RETRY_S:
        return None
    s = ctx.settings
    loop = asyncio.get_running_loop()
    try:
        index = await loop.run_in_executor(
            naip.read_pool(s.naip_read_threads),
            lambda: naip.load_index(s.naip_index_uri, s.naip_index_path, s.naip_index_dir),
        )
    except Exception as e:  # any load failure (no bucket access, no file): the tiler still works
        _direct_failed_at = time.monotonic()
        log.error("naip index unavailable, using pc_tiler", extra={"error": repr(e)[:300]})
        return None
    _direct_failed_at = None
    return index


async def naip_token(ctx: ToolContext, refresh: bool = False) -> str:
    """A Planetary Computer SAS token for the NAIP container, shared by every worker through the cache (Redis) until
    10 minutes before it expires: about one token request per hour in total."""
    s = ctx.settings
    if not refresh:
        hit = await ctx.cache.get("naip", "sas")
        if hit:
            return hit.decode()
    async with ctx.semaphore("pc", s.pc_max_concurrency):
        r = await ctx.request("pc", "GET", f"{s.pc_sas_url}/token/naip", timeout_s=s.pc_timeout_s)
    d = r.json()
    ttl = naip.sas_expiry(d) - time.time() - 600
    if ttl > 0:
        await ctx.cache.set("naip", "sas", str(d["token"]).encode(), ttl_s=ttl)
    return str(d["token"])


async def _read_items(ctx: ToolContext, items: list[naip.NaipItem], merc: BBox, px: int) -> list[Any]:
    """RGBA layers of the items on the chip grid (None where an item misses the chip), read in parallel threads."""
    global _use_token
    s = ctx.settings
    loop = asyncio.get_running_loop()
    pool = naip.read_pool(s.naip_read_threads)

    async def one(item: naip.NaipItem) -> Any:
        global _use_token
        tok = await naip_token(ctx) if (_use_token or s.naip_sas == "always") else None
        try:
            return await loop.run_in_executor(pool, naip.read_rgba, item, merc, px, tok, s.naip_timeout_s)
        except naip.NaipAuthError as e:
            if s.naip_sas == "never":
                raise ToolError("imagery", f"the NAIP blob store refused an anonymous read: {e}") from e
            _use_token = True
            tok = await naip_token(ctx, refresh=tok is not None)  # a cached token that fails has expired early
            try:
                return await loop.run_in_executor(pool, naip.read_rgba, item, merc, px, tok, s.naip_timeout_s)
            except naip.NaipAuthError as e2:
                raise ToolError("imagery", f"the NAIP blob store refused the read with a token: {e2}") from e2
        except ToolError:
            raise
        except Exception as e:  # GDAL/network errors after GDAL's own retries
            raise ToolError("imagery", f"reading NAIP imagery failed: {type(e).__name__}: {e}"[:400]) from e

    return list(await asyncio.gather(*(one(i) for i in items)))


async def _direct_chip(ctx: ToolContext, index: naip.NaipIndex, lon: float, lat: float, size_m: float, px: int) -> Chip:
    cid = chip_id_for(lon, lat, size_m, px, f"direct:{index.name}")
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    _, wgs = chip_square(lon, lat, size_m)
    return await _items_chip(ctx, cid, lon, lat, size_m, px, index.lookup(wgs), _no_imagery(ctx.settings.naip_since))


# ---- a year: the campaign nearest it (STAC search + the direct reads) ---------------------------------------------
# The footprint index keeps only the newest item per quarter quad since naip_since, so older campaigns are not in it.
# For a year, the Planetary Computer STAC API (`pc_stac_url`) lists every campaign over the chip (checked live 5 Nov
# 2026 near Worcester MA: 2012, 2014, 2016, 2018, 2021 and 2023 items, with proj:epsg, gsd and the COG href; older
# ids spell the gsd ".6" or "1", so dates and gsd come from the properties, not the id). One search per chip (cached
# 24 h), on either backend; the COGs are then read as in `direct`. (The tiler's mosaic search would take a
# t_intersects datetime filter too, also checked, but it is the rate-limited path.)


def _stac_items(fc: dict[str, Any], year: int) -> list[naip.NaipItem]:
    """NaipItems of a STAC FeatureCollection captured within year_window(year): the campaign nearest the year first,
    then newest."""
    out = []
    for f in fc.get("features", []):
        p, href = f.get("properties", {}), (f.get("assets", {}).get("image") or {}).get("href")
        if not href or not f.get("bbox") or not p.get("datetime") or not p.get("proj:epsg"):
            continue
        captured = date.fromisoformat(p["datetime"][:10])
        if in_year_window(captured, year):
            b = [float(v) for v in f["bbox"][:4]]
            item = naip.NaipItem(f["id"], href, (b[0], b[1], b[2], b[3]), captured, int(p["proj:epsg"]),
                                 round(float(p.get("gsd") or 0.6), 2))  # fmt: skip
            out.append(item)
    return sorted(out, key=lambda i: (abs(i.captured.year - year), -i.captured.toordinal(), i.id))


async def _year_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int, year: int) -> Chip:
    s = ctx.settings
    cid = chip_id_for(lon, lat, size_m, px, f"stac-year:{year}")
    cached = await get_chip(cid, ctx)
    if cached is not None:
        return cached
    _, wgs = chip_square(lon, lat, size_m)
    lo, hi = year_window(year)
    body = {
        "collections": ["naip"],
        "bbox": list(wgs),
        "datetime": f"{lo.isoformat()}T00:00:00Z/{hi.isoformat()}T23:59:59Z",
        "limit": 50,
    }
    key = key_hash("naip-stac", s.pc_stac_url, body)
    fc = await ctx.cache.get_json("naip", key)
    if fc is None:
        async with ctx.semaphore("pc", s.pc_max_concurrency):
            r = await ctx.request("pc", "POST", f"{s.pc_stac_url}/search", json=body, timeout_s=s.pc_timeout_s)
        fc = {"features": r.json().get("features", [])}
        await ctx.cache.set_json("naip", key, fc)
    none = f"no NAIP imagery from {lo.year}-{hi.year} at this point"
    return await _items_chip(ctx, cid, lon, lat, size_m, px, _stac_items(fc, year), none)


async def _items_chip(
    ctx: ToolContext, cid: str, lon: float, lat: float, size_m: float, px: int, items: list[naip.NaipItem], none: str
) -> Chip:
    """The chip from `items` (in preference order), read directly from the blob store; Chip with reason `none` if no
    item has pixels there."""
    import numpy as np

    base: dict[str, Any] = {
        "chip_id": cid,
        "lon": lon,
        "lat": lat,
        "size_m": float(size_m),
        "px": px,
        "gsd_m": size_m / px,
    }
    merc, wgs = chip_square(lon, lat, size_m)
    if not items:
        chip = Chip(**base, reason=none)
        await _store(ctx, chip)
        return chip
    order, first_full = naip.choose_items(items, wgs)
    layers = await _read_items(ctx, order, merc, px)
    img, used = naip.mosaic(layers)
    if first_full and (img is None or (img[..., 3] > 0).mean() < FULL):
        # The bbox said one item holds the chip, the pixels did not (no data along a campaign edge): add the others.
        rest = [i for i in items if i not in order and coverage(wgs, i.bbox) > 0][: naip.MAX_ITEMS - 1]
        if rest:
            order = order + rest
            layers = layers + await _read_items(ctx, rest, merc, px)
            img, used = naip.mosaic(layers)
    if img is None:
        chip = Chip(**base, reason=none)
        await _store(ctx, chip)
        return chip
    alpha = img[..., 3] > 0
    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    first = order[used[0]]
    chip = Chip(
        **base,
        png_bytes=encode_rgb(rgb),
        captured=first.captured,
        native_gsd_m=first.res,
        items=[order[k].id for k in used],
        coverage=round(float(alpha.mean()), 4),
    )
    await _store(ctx, chip)
    return chip


# ---- backend pc_tiler --------------------------------------------------------------------------------------------


async def _tiler_chip(ctx: ToolContext, lon: float, lat: float, size_m: float, px: int) -> Chip:
    import numpy as np

    sid = await mosaic_search_id(ctx)
    cid = chip_id_for(lon, lat, size_m, px, sid)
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
    }

    try:
        items = await _assets(ctx, sid, lon, lat)
    except ToolError as e:
        if e.status != 404:
            raise
        sid = await mosaic_search_id(ctx, refresh=True)  # the registered search expired on the server
        items = await _assets(ctx, sid, lon, lat)
    if not items:
        chip = Chip(**base, reason=_no_imagery(ctx.settings.naip_since))
        await _store(ctx, chip)
        return chip

    merc, wgs = chip_square(lon, lat, size_m)
    # The newest item that holds the whole chip; otherwise, of the newest campaign year at the centre, the item that
    # holds most of it (the rest is filled from the same year first, so a chip mixes campaigns only when it must).
    full = [i for i in items if i.get("bbox") and coverage(wgs, i["bbox"]) >= FULL]
    newest = max(_year(i["id"]) for i in items)
    first = (
        full[0]
        if full
        else max(
            (i for i in items if _year(i["id"]) == newest), key=lambda i: coverage(wgs, i.get("bbox") or (0, 0, 0, 0))
        )
    )
    img = await _crop(ctx, first["id"], merc, px)
    used = [first["id"]]
    alpha = img[..., 3] > 0
    if alpha.mean() < FULL:
        corners = [(wgs[0], wgs[1]), (wgs[0], wgs[3]), (wgs[2], wgs[1]), (wgs[2], wgs[3])]
        more = await asyncio.gather(*(_assets(ctx, sid, x, y) for x, y in corners))
        pool: dict[str, dict[str, Any]] = {}
        for i in [*items, *(i for lst in more for i in lst)]:
            if i["id"] not in used and i.get("bbox") and coverage(wgs, i["bbox"]) > 0:
                pool.setdefault(i["id"], i)
        # fill from the same campaign year first, then newest
        y0 = _year(first["id"])
        fill = sorted(pool.values(), key=lambda i: (_year(i["id"]) != y0, -_year(i["id"]), -coverage(wgs, i["bbox"])))
        fill = fill[:4]
        crops = await asyncio.gather(*(_crop(ctx, i["id"], merc, px) for i in fill))
        img = img.copy()
        for i, c in zip(fill, crops, strict=True):
            hole = (img[..., 3] == 0) & (c[..., 3] > 0)
            if hole.any():
                img[hole] = c[hole]
                used.append(i["id"])
            if (img[..., 3] > 0).mean() >= FULL:
                break
        alpha = img[..., 3] > 0

    rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
    captured, native = item_info(first["id"])
    chip = Chip(
        **base,
        png_bytes=encode_rgb(rgb),
        captured=captured,
        native_gsd_m=native,
        items=used,
        coverage=round(float(alpha.mean()), 4),
    )
    await _store(ctx, chip)
    return chip


async def _store(ctx: ToolContext, chip: Chip) -> None:
    if chip.png_bytes is not None:
        await ctx.cache.set("chip", chip.chip_id, chip.png_bytes)
    await ctx.cache.set("chipmeta", chip.chip_id, chip.model_dump_json(exclude={"png_bytes"}).encode())


async def get_chip(chip_id: str, ctx: ToolContext | None = None) -> Chip | None:
    """A chip made in the last 24 h (any worker, when Redis is shared), with its PNG; None if expired/unknown."""
    ctx = resolve(ctx)
    meta = await ctx.cache.get("chipmeta", chip_id)
    if meta is None:
        return None
    chip = Chip.model_validate_json(meta)
    if chip.reason is None:
        png = await ctx.cache.get("chip", chip_id)
        if png is None:
            return None
        chip.png_bytes = png
    return chip


async def get_chip_png(chip_id: str, ctx: ToolContext | None = None) -> bytes | None:
    """Just the PNG, for GET /api/v1/chips/{chip_id}."""
    return await resolve(ctx).cache.get("chip", chip_id)
