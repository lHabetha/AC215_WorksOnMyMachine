"""MassGIS (Massachusetts) aerial photos and property tax parcels, for the Massachusetts agent.

Phase 0 (26 Nov 2026): read from MassGIS's public services, one chip's tiles or one parcel per question, never bulk.
The full photo archive is copied to s3://<data>/massgis/raw/ (infra/aws/massgis/); a later version reads those files
on the search box instead of the tile services, with the same functions.

Checked live 26 Nov 2026 (no login): every flight is an ArcGIS tile cache in Web Mercator at
https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services/<service>/MapServer/tile/{z}/{y}/{x} (z/row/col);
the 2019 to 2025 caches answer to zoom 20 (~11 cm at 42 N) and 404 above it and outside Massachusetts. Parcels:
the "Massachusetts Property Tax Parcels" feature service (layer 0), queried at a point. Its OWNER1, OWN_* and LS_BOOK
fields are never returned (the agent must not see owner names). The 2019 to 2025 flight pages say "No restrictions
apply to these data."
"""

import asyncio
from dataclasses import dataclass
from typing import Any

import numpy as np

from earthgrep.runlog import get_logger
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import Chip, encode_rgb
from earthgrep_tools.ogc import decode, tiles_for, warp, zoom_for

log = get_logger("tools")
TILES = "https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services"
PARCELS = (
    "https://services1.arcgis.com/hGdibHYSPO59RG1h/arcgis/rest/services/Massachusetts_Property_Tax_Parcels/"
    "FeatureServer/0/query"
)
ATTRIBUTION = "Imagery and parcels: MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts"
TILE_PX = 256
MAX_TILES = 49
MIN_SIZE_M, MAX_SIZE_M = 20.0, 1500.0
MERC_RES_Z0 = 156_543.03392
# Massachusetts with a margin (WGS84): a point outside it gets no MassGIS request.
MA_BBOX = (-73.6, 41.15, -69.8, 42.95)


@dataclass(frozen=True)
class Flight:
    year: int  # the year asked for (a two-year flight: its first year)
    label: str  # "2013/14"
    service: str
    max_zoom: int
    native_m: float  # the flight's own ground resolution (Cape Cod 2025: 0.075)
    months: str  # when it was flown


FLIGHTS: tuple[Flight, ...] = (
    Flight(2025, "2025", "Massachusetts_Aerial_Imagery_2025", 20, 0.15, "Mar-Apr 2025"),
    Flight(2023, "2023", "orthos2023", 20, 0.15, "Feb-Apr 2023"),
    Flight(2021, "2021", "orthos2021", 20, 0.15, "Mar-Apr 2021"),
    Flight(2019, "2019", "USGS_Orthos_2019", 20, 0.15, "Mar-Apr 2019"),
    Flight(2013, "2013/14", "USGS_Orthos_2013_2014", 20, 0.30, "Apr 2013-14"),
    Flight(2008, "2008/09", "coq0809_from_sids_package", 19, 0.30, "Apr 2008-09"),
    Flight(2005, "2005", "orthos2005_tile_package", 19, 0.50, "Apr 2005"),
    Flight(2001, "2001/03", "orthos_2001_tile_package", 19, 0.50, "Apr 2001-03"),
    Flight(1990, "1990s", "BW_Orthos_Tile_Package", 19, 0.50, "1990s, black and white"),
)
YEARS = tuple(f.year for f in FLIGHTS)
# Fields of a parcel the agent may see (MassGIS Parcel Standard v3). Never owner names or addresses of owners.
PARCEL_FIELDS = (
    "LOC_ID", "PROP_ID", "SITE_ADDR", "CITY", "TOWN_ID", "USE_CODE", "USE_DESC", "STYLE", "YEAR_BUILT", "BLD_AREA",
    "RES_AREA", "STORIES", "NUM_ROOMS", "UNITS", "LOT_SIZE", "LOT_UNITS", "BLDG_VAL", "LAND_VAL", "OTHER_VAL",
    "TOTAL_VAL", "FY", "LS_DATE", "LS_PRICE", "ZONING",
)  # fmt: skip


def flight(year: int) -> Flight:
    """The flight for a year: the one asked for, else the nearest flown year (ties: the newer)."""
    return min(FLIGHTS, key=lambda f: (abs(f.year - year), -f.year))


def in_massachusetts(lon: float, lat: float) -> bool:
    return MA_BBOX[0] <= lon <= MA_BBOX[2] and MA_BBOX[1] <= lat <= MA_BBOX[3]


def ground_res_m(z: int, lat: float) -> float:
    import math

    return MERC_RES_Z0 / 2**z * math.cos(math.radians(lat))


async def _tile(ctx: ToolContext, f: Flight, z: int, x: int, y: int) -> bytes | None:
    s = ctx.settings
    async with ctx.semaphore("massgis", s.esri_max_concurrency):
        try:
            r = await ctx.request("massgis", "GET", f"{TILES}/{f.service}/MapServer/tile/{z}/{y}/{x}",
                                  timeout_s=s.esri_timeout_s)  # fmt: skip
        except ToolError as e:
            if e.status in (400, 404):
                return None
            raise
    return r.content


async def _read(ctx: ToolContext, f: Flight, merc: Any, px: int, lat: float) -> tuple[np.ndarray, int] | None:
    """(RGBA chip, zoom) from the sharpest zoom with a picture on every tile, stepping down at most 4 zooms."""
    z = zoom_for((merc[2] - merc[0]) / px, TILE_PX, f.max_zoom)
    for _ in range(5):
        xy, bounds, (cols, rows) = tiles_for(merc, z, TILE_PX)
        if len(xy) > MAX_TILES:
            z -= 1
            continue
        got = await asyncio.gather(*(_tile(ctx, f, z, x, y) for x, y in xy))
        decoded = [decode(b) if b else None for b in got]
        images = [i for i in decoded if i is not None]
        if len(images) < len(xy):
            z -= 1
            continue
        block = np.zeros((rows * TILE_PX, cols * TILE_PX, 4), np.uint8)
        x0, y0 = xy[0]
        for (x, y), image in zip(xy, images, strict=True):
            r, c = (y - y0) * TILE_PX, (x - x0) * TILE_PX
            block[r : r + TILE_PX, c : c + TILE_PX] = image
        return warp(block, bounds, 3857, merc, px), z
    return None


async def massgis_chip(
    lon: float, lat: float, year: int, size_m: float = 120, px: int = 768, ctx: ToolContext | None = None
) -> Chip:
    """A north-up chip of size_m x size_m around (lon, lat) from the MassGIS flight of `year` (or the nearest flown
    year). Outside Massachusetts or without tiles: Chip with png_bytes None and a reason. `captured` is not set
    (MassGIS gives the flight's months, in `items`)."""
    from earthgrep_tools.imagery import _store, chip_square, get_chip

    ctx = resolve(ctx)
    if not (MIN_SIZE_M <= size_m <= MAX_SIZE_M):
        raise ToolError("massgis", f"size_m must be {MIN_SIZE_M:.0f}-{MAX_SIZE_M:.0f} m, got {size_m}")
    f = flight(year)
    cid = key_hash("massgis", f.year, round(lon, 6), round(lat, 6), round(float(size_m), 1), int(px))
    if (cached := await get_chip(cid, ctx)) is not None:
        return cached
    base: dict[str, Any] = {"chip_id": cid, "lon": lon, "lat": lat, "size_m": float(size_m), "px": px,
                            "gsd_m": size_m / px, "source": "massgis", "attribution": ATTRIBUTION}  # fmt: skip
    if not in_massachusetts(lon, lat):
        c = Chip(**base, reason="massgis: the point is outside Massachusetts")
        await _store(ctx, c)
        return c
    try:
        got = await _read(ctx, f, chip_square(lon, lat, size_m)[0], px, lat)
    except ToolError:
        raise
    except Exception as e:  # undecodable tile, reprojection errors
        raise ToolError("massgis", f"{type(e).__name__}: {e}"[:400]) from e
    if got is None:
        c = Chip(**base, reason=f"massgis: no {f.label} photo at this point")
    else:
        img, z = got
        alpha = img[..., 3] > 0
        rgb = np.where(alpha[..., None], img[..., :3], 0).astype(np.uint8)
        c = Chip(**base, png_bytes=encode_rgb(rgb), coverage=round(float(alpha.mean()), 4),
                 native_gsd_m=round(max(f.native_m, ground_res_m(z, lat)), 3),
                 items=[f"{f.service} z{z}", f.label, f.months])  # fmt: skip
    await _store(ctx, c)
    log.info("massgis chip", extra={"year": f.year, "ok": c.ok, "size_m": size_m})
    return c


async def parcel_at(lon: float, lat: float, ctx: ToolContext | None = None) -> list[dict[str, Any]]:
    """The property tax parcels under a point (usually one; condominiums can stack several), with PARCEL_FIELDS
    only, never owner names. [] outside Massachusetts or where no parcel is mapped."""
    ctx = resolve(ctx)
    if not in_massachusetts(lon, lat):
        return []
    params = {
        "geometry": f"{lon},{lat}", "geometryType": "esriGeometryPoint", "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects", "outFields": ",".join(PARCEL_FIELDS), "returnGeometry": "false",
        "resultRecordCount": "10", "f": "json",
    }  # fmt: skip
    r = await ctx.request("massgis", "GET", PARCELS, params=params, timeout_s=ctx.settings.massgis_parcel_timeout_s)
    data = r.json()
    if "error" in data:
        raise ToolError("massgis", f"parcels: {str(data['error'])[:300]}")
    return [
        {k: v for k, v in (f.get("attributes") or {}).items() if k in PARCEL_FIELDS} for f in data.get("features", [])
    ]


SUFFIXES = {
    "STREET": "ST", "ROAD": "RD", "AVENUE": "AVE", "LANE": "LN", "DRIVE": "DR", "COURT": "CT", "PLACE": "PL",
    "CIRCLE": "CIR", "BOULEVARD": "BLVD", "TERRACE": "TER", "HIGHWAY": "HWY", "PARKWAY": "PKWY", "SQUARE": "SQ",
}  # fmt: skip  # how the assessors write SITE_ADDR (e.g. "740 MAIN ST"), checked on the parcel layer 26 Nov 2026


def site_addr(street: str) -> str:
    """A street address the way SITE_ADDR stores it: upper case, no dots or commas, short suffixes."""
    words = street.upper().replace(".", " ").replace(",", " ").split()
    return " ".join(SUFFIXES.get(w, w) for w in words)


def _sql(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


async def parcel_by_address(street: str, town: str, ctx: ToolContext | None = None) -> list[dict[str, Any]]:
    """The parcels with this street address in this town (PARCEL_FIELDS plus `lon`/`lat`, the parcel's centroid),
    never owner names. Exact SITE_ADDR first, then addresses that start with it; at most 10."""
    ctx = resolve(ctx)
    addr, city = site_addr(street), " ".join(town.upper().split())  # CITY is stored upper case (UPPER() is slower)
    for where in (f"SITE_ADDR = {_sql(addr)}", f"SITE_ADDR LIKE {_sql(addr.replace('%', '') + '%')}"):
        params = {
            "where": f"{where} AND CITY = {_sql(city)}", "outFields": ",".join(PARCEL_FIELDS),
            "returnGeometry": "false", "returnCentroid": "true", "outSR": "4326", "resultRecordCount": "10",
            "f": "json",
        }  # fmt: skip
        r = await ctx.request("massgis", "GET", PARCELS, params=params, timeout_s=ctx.settings.massgis_parcel_timeout_s)
        data = r.json()
        if "error" in data:
            raise ToolError("massgis", f"parcels: {str(data['error'])[:300]}")
        found = []
        for f in data.get("features", []):
            row = {k: v for k, v in (f.get("attributes") or {}).items() if k in PARCEL_FIELDS}
            c = f.get("centroid") or {}
            if "x" in c and "y" in c:
                row |= {"lon": round(float(c["x"]), 6), "lat": round(float(c["y"]), 6)}
            found.append(row)
        if found:
            return found
    return []
