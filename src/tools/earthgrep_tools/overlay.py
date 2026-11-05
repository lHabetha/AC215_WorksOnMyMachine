"""Outlined chips for the v2 checker: the place drawn in yellow on its image chip, and how sharp the image really is.

    chip = await outlined_chip(lon, lat, geometry, size_m=600, px=512)   # the image the checker shows Haiku
    effective_gsd_m(chip)            # 0.6 for a 400 m NAIP chip, 10.0 for Sentinel-2, 3.9 for a 2 km chip at 512 px
    pixels_across(80, chip)          # how many sharp pixels an 80 m object spans: the checker caps sureness on this

The outline is the place's GeoJSON (Polygon or MultiPolygon: an OSM outline, or a result's bbox via bbox_polygon);
a Point gets a ring around it. Projection is the chip's own Web Mercator square (imagery.chip_square), so the
outline lands on the same pixels as the image. The outlined copy is cached like any chip (24 h, own chip_id), so the
app can show exactly the image that was checked (GET /api/v1/chips/{chip_id})."""

import io
import math
import time
from typing import Any

from earthgrep.runlog import get_logger
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, resolve
from earthgrep_tools.imagery import _store, chip_square, imagery_chip
from earthgrep_tools.models import Chip, encode_rgb

log = get_logger("tools")

OUTLINE_RGB = (255, 221, 0)  # yellow: visible on fields, forest, water and roofs
POINT_RING_FRAC = 0.06  # a point's ring: 6 % of the chip width as radius
# Native resolution by source when a chip does not say (sentinel2.RES, cbers.RES; NAIP's most common gsd).
SOURCE_GSD_M = {"naip": 0.6, "sentinel2": 10.0, "cbers4a": 2.0}


def bbox_polygon(bbox: list[float] | tuple[float, ...]) -> dict[str, Any]:
    """A [west, south, east, north] box as a GeoJSON Polygon (result sites have a bbox, not an outline)."""
    w, s, e, n = bbox
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def effective_gsd_m(chip: Chip) -> float:
    """Ground size of the smallest detail the image can show, in metres: the coarser of the source's own resolution
    (NAIP 0.3-1 m, CBERS 2 m, Sentinel-2 10 m) and the chip's pixel (size_m / px). A 2 km NAIP chip at 512 px shows
    3.9 m pixels, not 0.6 m. Unknown source resolution: the chip pixel, or the source's usual one if coarser."""
    native = chip.native_gsd_m or SOURCE_GSD_M.get(chip.source) or 0.0
    return round(max(float(native), chip.gsd_m), 3)


def pixels_across(extent_m: float, chip: Chip) -> float:
    """How many effective pixels an object of this extent spans on the chip (a 100 m pond on Sentinel-2: 10)."""
    return extent_m / effective_gsd_m(chip)


def _projector(chip: Chip) -> Any:
    merc, _ = chip_square(chip.lon, chip.lat, chip.size_m)
    r = 6378137.0
    sx = chip.px / (merc[2] - merc[0])
    sy = chip.px / (merc[3] - merc[1])

    def to_px(lon: float, lat: float) -> tuple[float, float]:
        lat = max(min(lat, 85.0), -85.0)
        mx = math.radians(lon) * r
        my = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * r
        return (mx - merc[0]) * sx, (merc[3] - my) * sy

    return to_px


def _rings(geometry: dict[str, Any]) -> list[list]:
    t = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if t == "Polygon":
        return list(coords)
    if t == "MultiPolygon":
        return [ring for poly in coords for ring in poly]
    if t == "LineString":
        return [coords]
    if t == "MultiLineString":
        return list(coords)
    return []


def draw_outline(image: bytes, chip: Chip, geometry: dict[str, Any] | None) -> bytes:
    """The chip image with the geometry drawn in yellow (JPEG). Polygon rings (holes too) and lines are traced; a
    Point (or no geometry) gets a ring around the point, or the chip centre. Parts off the chip are clipped."""
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(image)).convert("RGB")
    if img.size != (chip.px, chip.px):  # never expected; draw on the grid the image has
        chip = chip.model_copy(update={"px": img.size[0]})
    to_px = _projector(chip)
    draw = ImageDraw.Draw(img)
    width = max(2, round(chip.px / 170))  # 3 px at 512
    rings = _rings(geometry) if geometry else []
    for ring in rings:
        pts = [to_px(float(x), float(y)) for x, y, *_ in ring]
        if len(pts) >= 2:
            draw.line(pts, fill=OUTLINE_RGB, width=width, joint="curve")
    if not rings:
        if geometry and geometry.get("type") == "Point":
            x, y = to_px(*map(float, geometry["coordinates"][:2]))
        else:
            x, y = chip.px / 2, chip.px / 2
        rad = max(chip.px * POINT_RING_FRAC, 4 * width)
        draw.ellipse((x - rad, y - rad, x + rad, y + rad), outline=OUTLINE_RGB, width=width)
    import numpy as np

    return encode_rgb(np.asarray(img))


async def outlined_chip(
    lon: float,
    lat: float,
    geometry: dict[str, Any] | None,
    size_m: float = 400,
    px: int = 512,
    ctx: ToolContext | None = None,
    year: int | None = None,
) -> Chip:
    """imagery_chip around (lon, lat) with the place outlined in yellow. The result is a copy of the chip with its own
    chip_id (cached 24 h like the plain one); a chip without imagery comes back unchanged, with its reason. `year`:
    an image captured within a year of it (imagery_chip)."""
    ctx = resolve(ctx)
    chip = await imagery_chip(lon, lat, size_m=size_m, px=px, ctx=ctx, year=year)
    if not chip.ok or chip.png_bytes is None:
        return chip
    t = time.monotonic()
    cid = key_hash("outlined", chip.chip_id, geometry)
    data = draw_outline(chip.png_bytes, chip, geometry)
    out = chip.model_copy(update={"chip_id": cid, "png_bytes": data})
    await _store(ctx, out)
    log.info(
        "outlined chip",
        extra={
            "chip_id": cid,
            "base_chip_id": chip.chip_id,
            "source": chip.source,
            "effective_gsd_m": effective_gsd_m(chip),
            "geometry": (geometry or {}).get("type"),
            "ms": int((time.monotonic() - t) * 1000),
        },
    )
    return out
